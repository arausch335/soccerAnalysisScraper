"""Duel source integrity and offline MSI regeneration of old checkpoints."""
import unittest
from unittest.mock import patch

import pandas as pd

from providers.statistics import fotmob_stats,sofa_stats,synthesize
from collection.seasonRunner import SeasonRunner
from storage import PandasStore
from tests.test_providers import Sofa,lineup
from tests import test_msi_incremental_builds as msi_fixtures


class DuelRecoveryTests(unittest.TestCase):
    def test_spotchecked_zero_wins_losses_and_ground_counts(self):
        # De Bruyne, Doku, Sanchez, Schlupp, and a zero-duel goalkeeper.
        for raw,total,ground in [
            ({'duelWon':0,'duelLost':3,'aerialWon':0,'aerialLost':0},(3,0),(3,0)),
            ({'duelWon':5,'duelLost':0,'aerialWon':0,'aerialLost':0},(5,5),(5,5)),
            ({'duelWon':2,'duelLost':0,'aerialWon':2,'aerialLost':0},(2,2),(0,0)),
            ({'duelWon':1,'duelLost':1,'aerialWon':1,'aerialLost':1},(2,1),(0,0)),
            ({'duelWon':0,'duelLost':0,'aerialWon':0,'aerialLost':0},(0,0),(0,0)),
        ]:
            with self.subTest(raw=raw):
                result=synthesize(raw,{},True)
                for name,expected in [('total_duels',total),('ground_duels',ground)]:
                    action=result['actions'][name]
                    self.assertEqual((action.attempts,action.completions),expected)
                self.assertEqual(result['metrics']['total_duels_lost'],raw['duelLost'])

    def test_absent_components_are_not_inferred_to_be_zero(self):
        result=sofa_stats({'duelWon':5,'aerialWon':0,'aerialLost':0})
        self.assertIsNone(result['total_duels_attempted'])
        self.assertIsNone(result['total_duels_lost'])
        self.assertIsNone(result['ground_duels_attempted'])
        self.assertIsNone(result['ground_duels_completed'])
        _,fot=fotmob_stats({'stats':[{'stats':{'won':{'key':'duel_won','stat':{'value':5}}}}]})
        self.assertIsNone(fot['total_duels_attempted'])
        self.assertIsNone(fot['total_duels_lost'])

    def test_invalid_aerial_partition_does_not_create_negative_ground_counts(self):
        result=sofa_stats({'duelWon':1,'duelLost':1,'aerialWon':2,'aerialLost':0})
        self.assertIsNone(result['ground_duels_attempted'])
        self.assertIsNone(result['ground_duels_completed'])

    def test_explicit_fotmob_total_recovers_zero_losses_without_assuming_missing_is_zero(self):
        _,metrics=fotmob_stats({'stats':[{'stats':{
            'won':{'key':'duel_won','stat':{'value':5,'total':5}}}}]})
        self.assertEqual(metrics['total_duels_attempted'],5)
        self.assertEqual(metrics['total_duels_lost'],0)

    def test_complete_duel_family_has_one_provider_and_records_disagreements(self):
        _,fot=fotmob_stats({'stats':[{'stats':{
            'won':{'key':'duel_won','stat':{'value':3}},
            'lost':{'key':'duel_lost','stat':{'value':2}},
            'air':{'key':'aerials_won','stat':{'value':1,'total':2}}}}]})
        result=synthesize({'duelWon':1,'duelLost':0},{'fotmob':{'metrics':fot}},True)
        keys=['total_duels_lost']+[stem+'_'+suffix for stem in
              ('total_duels','aerial_duels','ground_duels') for suffix in ('attempted','completed')]
        self.assertEqual({result['sources'][key] for key in keys},{'fotmob'})
        self.assertEqual(result['metrics']['ground_duels_attempted'],3)
        self.assertTrue(any(row['metric']=='total_duels_completed' for row in result['differences']))

    def test_cached_total_determines_losses_without_borrowing_another_providers_count(self):
        result=synthesize({'duelLost':4},{'fotmob':{'metrics':{
            'total_duels_attempted':2,'total_duels_completed':1}}},True)
        self.assertEqual(result['metrics']['total_duels_lost'],1)
        self.assertEqual(result['sources']['total_duels_lost'],'fotmob')

    def test_unused_substitute_remains_missing(self):
        result=synthesize({'duelWon':0,'duelLost':0,'aerialWon':0,'aerialLost':0},{},False)
        self.assertTrue(all(value is None for value in result['metrics'].values()))


class DuelMSIBuildTests(unittest.TestCase):
    def setUp(self):
        self.fixture=msi_fixtures.MSIIncrementalBuildTests();self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_recipe_change_reexports_duels_from_cached_lineups_without_collection(self):
        class DuelSofa(Sofa):
            def lineups(self,mid):
                data=lineup()
                for side,won,lost in [('home',0,3),('away',5,0)]:
                    data[side]['players'][0]['statistics'].update(
                        duelWon=won,duelLost=lost,aerialWon=0,aerialLost=0)
                return data
        from collection.paths import collection_directory
        from storage.pandasStore import atomic_json
        fixture=self.fixture
        source=collection_directory(fixture.root,'premier-league-2024-25');source.mkdir(parents=True)
        atomic_json(source/'job.json',{'competition':'Premier League','season':'2024/25',
            'providers':['sofascore'],'spatial':[]})
        SeasonRunner({'sofascore':DuelSofa()},source,providers=['sofascore'],spatial=(),
            report=lambda _:None).run('EPL','2024',limit=1,build_csvs=False)
        # Simulate an old checkpoint missing explicit zeros still present in the raw response.
        store=PandasStore(source/'match_checkpoints/1');dataset=store.from_csv()
        for lineup_ in dataset.matches[1].lineups:
            for appearance in lineup_.players:
                for key in ('duelWon','duelLost','aerialWon','aerialLost'):
                    appearance.stats.raw.pop(key,None)
                for key in list(appearance.stats.raw.get('_combined',{})):
                    if 'duels' in key:appearance.stats.raw['_combined'][key]=None
        store.to_csv(dataset)
        originals={p:p.read_bytes() for p in source.rglob('*') if p.is_file()}
        fixture.archive.schedule_build('premier-league/2024-2025')
        with patch('concordance.package_state.recipe',return_value='before-duel-recovery'), \
                patch.object(SeasonRunner,'_refresh_match_metrics',return_value=None):
            self.assertTrue(fixture.agent.maintenance_once(package=True))
        output=fixture.output/'raw_data/premier-league/2024-2025/player_match_stats.csv'
        self.assertTrue(pd.read_csv(output)['total_duels_attempted'].isna().all())
        fixture.archive.schedule_build('premier-league/2024-2025')
        with patch('collection.cli.main',wraps=__import__('collection.cli',fromlist=['main']).main) as export, \
                patch('collection.seasonRunner.SeasonRunner._fetch',side_effect=AssertionError('network collection')):
            self.assertTrue(fixture.agent.maintenance_once(package=True))
        self.assertEqual(export.call_count,1)
        rows=pd.read_csv(output).set_index('player_id')
        self.assertEqual(rows.loc[7,'total_duels_completed'],0)
        self.assertEqual(rows.loc[7,'total_duels_attempted'],3)
        self.assertEqual(rows.loc[7,'ground_duels_attempted'],3)
        self.assertEqual(rows.loc[8,'total_duels_completed'],5)
        self.assertEqual(rows.loc[8,'total_duels_lost'],0)
        self.assertEqual(rows.loc[8,'total_duels_attempted'],5)
        self.assertEqual(originals,{p:p.read_bytes() for p in originals})
        fixture.archive.schedule_build('premier-league/2024-2025')
        with patch('collection.cli.main',side_effect=AssertionError('unchanged season exported again')):
            self.assertTrue(fixture.agent.maintenance_once(package=True))

