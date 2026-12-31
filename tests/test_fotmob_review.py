import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from fixtures.fotmob_review import supplement


class FotmobReviewTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.comp = SimpleNamespace(fotmob_id=47, kind='league')
        self.event = dict(id=123, startTimestamp=1800000000, homeScore=dict(current=1),
                          awayScore=dict(current=2), homeTeam=dict(name='Leeds'),
                          awayTeam=dict(name='Everton'), status=dict(type='finished'))
        self.feeds = dict(sofascore=[self.event], fotmob=[])
        self.records = [dict(provider='fotmob', status='missing', source='cache', fixtures=0)]
        self.write()

    def write(self, suffix='', ids=('5795600',), **extra):
        data = dict(schema='fotmob-visible-v1', kind='fixtures', partial=True, leagueId='47',
                    season='2026/2027', fixtures=[dict(matchId=i, label='Leeds 3:00 PM Everton', time=None)
                                                 for i in ids])
        data.update(extra)
        (self.folder / f'fotmob-review-fixtures-47{suffix}.json').write_text(json.dumps(data))

    def check(self, reader=None):
        return supplement(self.folder, self.comp, '2026-2027', self.feeds, self.records, reader)

    def test_partial_is_not_a_schedule(self):
        self.write(' (1)')
        result = self.check()
        self.assertEqual(result['pending_ids'], [5795600])
        self.assertEqual(result['files'], 2)
        self.assertEqual(self.feeds['fotmob'], [])
        self.assertEqual(self.records[0]['status'], 'missing')

    def test_scope_and_duplicate_guards(self):
        self.write(season='2025/2026')
        self.write(' (1)', leagueId='48')
        self.write(' (2)', ids=('1', '1'))
        self.write(' (3)', ids=(None,))
        self.assertEqual(self.check()['rejected'], 4)

    def test_verified_addition_is_idempotent_and_partial(self):
        def reader(mid, league, start):
            self.assertEqual((league, start), (47, 2026))
            return dict(self.event, id=mid)
        self.assertEqual(self.check(reader)['added'], 1)
        self.assertEqual(self.check(reader)['already_known'], 1)
        self.assertEqual(self.records[0]['status'], 'partial')
        self.assertEqual(len(self.feeds['fotmob']), 1)

    def test_different_teams_score_or_time_stay_pending(self):
        for change in [dict(homeTeam=dict(name='Ipswich')), dict(homeScore=dict(current=0)),
                       dict(startTimestamp=1799999999)]:
            self.assertEqual(self.check(lambda mid,*_: dict(self.event, id=mid, **change))['added'], 0)

    def test_complete_and_ambiguous_feeds_are_preserved(self):
        self.records[0]['status'] = 'complete'
        self.check(lambda *_: self.fail('complete schedule already available'))
        self.records[0]['status'] = 'missing'
        self.feeds['sofascore'].append(dict(self.event, id=99))
        self.assertEqual(self.check(lambda mid,*_: dict(self.event, id=mid))['added'], 0)
