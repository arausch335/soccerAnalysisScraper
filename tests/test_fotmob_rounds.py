import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from fixtures.fotmob_review import collect_rounds, review_ids


class RoundTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.comp = SimpleNamespace(fotmob_id=47, country='England')
        self.steps = []
        self.pages = []
        self.season = '2026-2027'
        self.mutate = lambda page: None

    def get(self, endpoint, params):
        self.assertEqual(endpoint, 'fixtureRounds')
        self.steps.append(params['step'])
        if params['step'] == 'start':
            return {'moving': True}
        if params['step'] == 'prepare':
            return {'moving': True} if len(self.steps) < 5 else {'total': 38}
        n = params['round']
        page = dict(leagueId='47', season='2026/2027', round=n,
                    fixtures=[dict(matchId=str(n*10+i), label='Home v Away', round=n) for i in range(10)])
        self.mutate(page)
        return page

    def collect(self):
        return collect_rounds(self, self.root, self.comp, self.season,
                              lambda path, data: path.write_text(json.dumps(data)),
                              lambda *args: self.pages.append(args))

    def test_all_weeks(self):
        result = self.collect()
        self.assertEqual(self.steps.count('next'), 37)
        self.assertEqual(self.pages[-1], (38, 38, 380))
        self.assertTrue(json.loads(result.read_text())['partial'])
        ids, files, rejected = review_ids(self.root, 47, self.season)
        self.assertEqual((len(ids), files, rejected), (380, 1, 0))

    def test_repeat_retains_prior_file_and_checkpoint(self):
        path = self.collect()
        before = path.read_bytes()
        def repeat(page):
            if page['round'] == 3:
                page['fixtures'][0]['matchId'] = '10'
        self.mutate = repeat
        with self.assertRaisesRegex(ValueError, 'repeated'):
            self.collect()
        self.assertEqual(path.read_bytes(), before)
        checkpoint = next(self.root.glob('*-partial.json'))
        self.assertEqual(json.loads(checkpoint.read_text())['roundsRead'], 2)

    def test_wrong_scope_or_empty_stops(self):
        for change in [dict(leagueId='45'), dict(season='2025/2026'), dict(round=4), dict(fixtures=[])]:
            self.mutate = lambda page: page.update(change)
            with self.assertRaises(ValueError):
                self.collect()
        self.assertFalse(self.pages)
