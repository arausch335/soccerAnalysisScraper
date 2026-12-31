"""Regression checks for reviewed Sofascore profile changes during active updates."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fixtures.incremental import merge_rows
from providers.teamProfiles import canonical_team_id


class ProfileMergeTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'fixtures.csv'
        self.old = dict(competition='DFB-Pokal', season='2026-2027', status='finished',
                        sofascore_match_id='16287065', sofascore_home_team_id='75853',
                        sofascore_away_team_id='5885', sofascore_home_team='SSV Jeddeloh II',
                        whoscored_match_id='123', whoscored_fixture_check='validated')
        self.write(self.old)
        self.fresh = dict(self.old, sofascore_home_team_id=1248178,
                          sofascore_home_team='SSV Jeddeloh', whoscored_match_id='')

    def write(self, row):
        with self.path.open('w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=row)
            writer.writeheader()
            writer.writerow(row)

    def test_reviewed_change_retains_native_id_and_validated_links(self):
        rows, changed = merge_rows(self.path, [self.fresh])
        self.assertEqual(changed, ['16287065'])
        self.assertEqual(rows[0]['sofascore_home_team_id'], 1248178)
        self.assertEqual(rows[0]['whoscored_match_id'], '123')
        self.assertEqual(canonical_team_id('sofascore', '75853'), '1248178')
        self.write(rows[0])
        self.assertEqual(merge_rows(self.path, [self.fresh])[1], [])

    def test_other_conflicts_still_stop_the_merge(self):
        for field, value in [('sofascore_home_team_id', '999'), ('sofascore_away_team_id', '888'),
                             ('season', '2025-2026'), ('status', 'notstarted'), ('whoscored_match_id', '456')]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                merge_rows(self.path, [dict(self.fresh, **{field: value})])
