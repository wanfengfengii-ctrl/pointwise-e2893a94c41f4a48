from layout.revisions import read_revision
from shift.service import initialize_store, load_demo
from shift.store import Problem
from tests.fixtures import PrintroomCase, scenario


class SeedTests(PrintroomCase):
    def test_seed_rerun(self):
        seeded = load_demo(self.store)
        self.assertEqual(seeded, {'status': 'seeded', 'lot_id': 'DEMO-LOT'})
        change = self.call('/proof', proof_id='LOCAL-P2', revision_id='LOCAL-R2',
                           parent_id='DEMO-R1', paper_type='duplex', pages=['P2', 'Q7', 'A9'])
        self.call('/proof/confirm', proof_id='LOCAL-P2')
        original = self.print_page('Q7', 'LOCAL-I1', sheet_id='DEMO-S1')
        self.assertEqual(original['physical_cell'], 'L')
        self.store = initialize_store(self.path)
        again = load_demo(self.store)
        self.assertEqual(again, {'status': 'already_seeded', 'lot_id': 'DEMO-LOT'})
        self.store = initialize_store(self.path)
        self.assertEqual(self.call('/print/LOCAL-I1'), original)
        self.assertEqual(self.call('/proof/confirm', proof_id='LOCAL-P2')['cells'], change['cells'])
        with self.store.business() as db:
            revised = list(read_revision(db, 'LOCAL-R2').pages)
            counts = [db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                      for table in ('demo_seeds', 'lots', 'sheets', 'impressions')]
        self.assertEqual(revised, ['P2', 'Q7', 'A9'])
        self.assertEqual(counts, [1, 1, 2, 1])
        scenario('v1.seed_rerun', {'initial_lot': 'DEMO-LOT', 'user_revision': 'LOCAL-R2'},
                 [1, 1, 2, 1], counts, ['P2', 'Q7', 'A9'], revised, ['shift/service.py', 'layout/revisions.py'],
                 '样例只有一批两张纸及一个导入标记，唯一实印由用户入口产生。')

    def test_seed_conflict_does_not_leave_marker_or_partial_import(self):
        self.prepare(sheets=('DEMO-S2',))
        with self.assertRaises(Problem) as conflict:
            load_demo(self.store)
        self.assertEqual(conflict.exception.code, 'sheet_exists')
        with self.store.business() as db:
            for table, column, value in (('manuscripts', 'revision_id', 'DEMO-R1'), ('proofs', 'proof_id', 'DEMO-P1'),
                                         ('lots', 'lot_id', 'DEMO-LOT'), ('sheets', 'sheet_id', 'DEMO-S1')):
                query = f'SELECT 1 FROM {table} WHERE {column} = ?'
                self.assertIsNone(db.execute(query, (value,)).fetchone())
            self.assertEqual(db.execute('SELECT count(*) FROM demo_seeds').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT lot_id FROM sheets WHERE sheet_id = ?', ('DEMO-S2',)).fetchone()[0], 'B1')
