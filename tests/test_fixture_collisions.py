"""Offline checks for collisions between old links and refreshed schedules."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fixtures.incremental import DuplicateProviderLinks, export_uncontested, merge_rows


class CollisionTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'fixtures.csv'
        self.prior = dict(sofascore_match_id='1', whoscored_match_id='1994351',
                          whoscored_fixture_check='validated', competition='Test cup')
        with self.path.open('w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=self.prior)
            writer.writeheader()
            writer.writerow(self.prior)
        self.conflicts = []
        self.feeds = dict(sofascore=[{'id':1},{'id':2},{'id':3}],
                          whoscored=[{'id':1994351},{'id':88}])

    def publish(self, batch):
        feeds = batch[0][2]
        fresh = [dict(sofascore_match_id=e['id'], whoscored_match_id={1:'',2:1994351,3:88}[e['id']])
                 for e in feeds['sofascore']]
        rows, _ = merge_rows(self.path, fresh)
        return rows, feeds

    def run_update(self):
        return export_uncontested([('Test cup',2026,self.feeds)],self.publish,self.conflicts.extend)

    def test_carry_forward_collision(self):
        rows, feeds = self.run_update()
        self.assertEqual(rows, [self.prior, dict(sofascore_match_id=3,whoscored_match_id=88)])
        self.assertEqual(feeds['whoscored'], [{'id':88}])
        self.assertEqual(len(self.feeds['sofascore']),3)
        self.assertEqual(len(self.feeds['whoscored']),2)
        self.assertEqual(self.conflicts[0]['match_id'],'1994351')
        self.assertEqual([r['sofascore_match_id'] for r in self.conflicts[0]['fixtures']], ['1','2'])

    def test_history_outside_refresh(self):
        self.feeds['sofascore'].pop(0)
        rows, _ = self.run_update()
        self.assertEqual(rows[0],self.prior)
        self.assertFalse(self.conflicts[0]['fixtures'][0]['refreshed'])

    def test_no_uncontested_fixture(self):
        self.feeds['sofascore'].pop()
        with self.assertRaisesRegex(ValueError,'All refreshed fixtures'):
            self.run_update()
        self.assertEqual(len(self.conflicts),1)

    def test_direct_merge_stays_strict(self):
        with self.assertRaises(DuplicateProviderLinks):
            self.publish([(None,None,self.feeds)])

    def test_other_errors_propagate(self):
        def fail(batch):
            raise ValueError('Unrelated failure')
        with self.assertRaisesRegex(ValueError,'Unrelated failure'):
            export_uncontested([],fail,self.conflicts.extend)
        self.assertFalse(self.conflicts)
