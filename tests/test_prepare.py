from feed.sheets import read_sheet
from layout.proofs import read_confirmed_proof
from layout.revisions import read_revision
from shift.service import initialize_store
from shift.store import Problem
from shift.worklots import read_lot
from tests.fixtures import PrintroomCase, scenario


class ProofTests(PrintroomCase):
    def test_duplex_layout(self):
        proof = self.prepare(sheets=('S1', 'S2'))
        expected = [['front', 0, 'Q7'], ['front', 1, 'P2'], ['back', 0, 'A9'], ['back', 1, None]]
        actual = [[cell['side'], cell['index'], cell['page_id']] for cell in proof['cells']]
        self.assertEqual(proof['pages'], ['Q7', 'P2', 'A9'])
        self.assertEqual(actual, expected)
        with self.store.business() as db:
            self.assertEqual(read_revision(db, 'R1').pages, ('Q7', 'P2', 'A9'))
            self.assertEqual(read_confirmed_proof(db, 'P1').revision_id, 'R1')
            downstream = [[sheet.sheet_id, sheet.proof_id, sheet.orientation]
                          for sheet in (read_sheet(db, 'S1'), read_sheet(db, 'S2'))]
        expected_sheets = [['S1', 'P1', 'front'], ['S2', 'P1', 'front']]
        self.assertEqual(downstream, expected_sheets)
        scenario('v1', {'pages': ['Q7', 'P2', 'A9'], 'paper_type': 'duplex'}, expected, actual,
                 expected_sheets, downstream, ['layout/imposition.py', 'layout/proofs.py', 'shift/worklots.py'],
                 '按教师提供的顺序填四个预置整数格，第四格显式空白。')

    def test_unapproved_proof(self):
        self.call('/proof', revision_id='R1', proof_id='P1', paper_type='duplex', pages=['P'])
        result = self.call('/start', 409, lot_id='B1', proof_id='P1', sheet_ids=['S1', 'S2'])
        self.assertEqual(result['code'], 'unconfirmed_proof')
        with self.store.business() as db:
            counts = [db.execute('SELECT count(*) FROM lots').fetchone()[0],
                      db.execute('SELECT count(*) FROM sheets').fetchone()[0]]
        self.assertEqual(counts, [0, 0])
        scenario('v2', {'proof_id': 'P1', 'confirmed': False}, 'unconfirmed_proof', result['code'],
                 [0, 0], counts, ['layout/proofs.py', 'shift/worklots.py'], '未确认版不能产生批头或纸记录。')

    def test_invalid_manuscript(self):
        for pages, reason in (([], None), (['P', 'P'], 'duplicate'), (list('ABCDE'), 'capacity')):
            with self.subTest(pages=pages):
                result = self.call('/proof', 400, revision_id='R1', proof_id='P1',
                                   paper_type='duplex', pages=pages)
                self.assertEqual(result['field'], 'pages')
                self.assertEqual(result.get('reason'), reason)
                self.assertEqual(self.call('/proof/confirm', 404, proof_id='P1')['entity'], 'proof')
        with self.store.business() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM manuscripts').fetchone()[0], 0)

    def test_paper_collision(self):
        self.prepare(sheets=('S2',))
        result = self.call('/start', 409, lot_id='B2', proof_id='P1', sheet_ids=['S1', 'S2'])
        self.assertEqual((result['code'], result['sheet_id']), ('sheet_exists', 'S2'))
        reopened = initialize_store(self.path)
        with reopened.business() as db:
            with self.assertRaises(Problem) as missing_lot:
                read_lot(db, 'B2')
            with self.assertRaises(Problem) as missing_paper:
                read_sheet(db, 'S1')
            self.assertEqual(missing_lot.exception.code, 'not_found')
            self.assertEqual(missing_paper.exception.code, 'not_found')
            self.assertEqual(read_sheet(db, 'S2').lot_id, 'B1')
        self.assertEqual(self.call('/start', 409, lot_id='B1', proof_id='P1', sheet_ids=['S3'])['code'], 'lot_exists')
