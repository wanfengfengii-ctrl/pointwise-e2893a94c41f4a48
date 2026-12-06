from finish.booklets import list_issued_booklets
from shift.service import initialize_store
from tests.fixtures import PrintroomCase, scenario


class FinishTests(PrintroomCase):
    def test_incomplete_booklet(self):
        self.prepare()
        self.print_page('Q7', 'I1')
        self.print_page('P2', 'I2')
        result = self.call('/booklet', 409, lot_id='B1', sheet_ids=['S'])
        self.assertEqual((result['code'], result['pages']), ('missing_pages', ['A9']))
        with self.store.business() as db:
            count = len(list_issued_booklets(db, 'B1'))
        self.assertEqual(count, 0)
        scenario('v7', {'sheet_ids': ['S'], 'printed': ['Q7', 'P2']}, ['A9'], result['pages'],
                 0, count, ['finish/inspection.py', 'finish/collation.py', 'finish/booklets.py'],
                 '三页校样减去两次真实首面实印只缺 A9，未签发任何册件。')

    def test_pending_not_printed(self):
        self.prepare('swing', ('Q', 'P'))
        self.print_page('Q', 'I1')
        self.begin_turn()
        self.apply_turn()
        self.assertEqual(self.print_page('P', 'I2', code=202)['status'], 'pending')
        self.assertEqual([item.page_id for item in self.impressions()], ['Q'])
        self.assertEqual(self.call('/booklet', 409, lot_id='B1', sheet_ids=['S'])['pages'], ['P'])
        self.assertEqual(self.call('/booklet/1', 404)['code'], 'not_found')
        self.report_turn()
        printed = self.print_page('P', 'I2')
        booklet = self.call('/booklet', lot_id='B1', sheet_ids=['S'])
        self.assertEqual([page['page_id'] for page in booklet['pages']], ['Q', 'P'])
        self.assertEqual(booklet['pages'][1]['impression_id'], printed['impression_id'])

    def test_duplicate_page(self):
        self.prepare(sheets=('S', 'S2'))
        self.print_duplex()
        self.print_page('Q7', 'I4', sheet_id='S2')
        result = self.call('/booklet', 409, lot_id='B1', sheet_ids=['S2', 'S'])
        self.assertEqual((result['code'], result['page_id']), ('duplicate_page', 'Q7'))
        self.assertEqual(self.call('/booklet/1', 404)['status'], 'rejected')

    def test_spoiled_paper(self):
        self.prepare()
        self.print_duplex()
        self.call('/spoil', lot_id='B1', sheet_id='S', reason='漏墨')
        result = self.call('/booklet', 409, lot_id='B1', sheet_ids=['S'])
        self.assertEqual(result['code'], 'sheet_spoiled')
        self.assertEqual(len(self.impressions()), 3)
        self.assertEqual(self.call('/booklet/1', 404)['code'], 'not_found')

    def test_original_booklet_and_handover(self):
        self.prepare(sheets=('S', 'S2', 'S3'))
        self.print_page('P2', 'I2')
        self.print_page('Q7', 'I1')
        self.begin_turn()
        self.apply_turn()
        self.report_turn()
        self.print_page('A9', 'I3')
        old = self.call('/booklet', lot_id='B1', sheet_ids=['S'])
        self.assertEqual([page['page_id'] for page in old['pages']], ['Q7', 'P2', 'A9'])
        self.assertEqual([page['impression_id'] for page in old['pages']], [2, 1, 3])
        self.assertEqual(self.call('/spoil', 409, lot_id='B1', sheet_id='S', reason='已交付')['code'],
                         'sheet_already_issued')
        self.assertEqual(self.call('/booklet', 409, lot_id='B1', sheet_ids=['S'])['code'], 'sheet_already_issued')
        self.print_page('Q7', 'I4', sheet_id='S2')
        self.print_page('P2', 'I5', sheet_id='S3')
        self.call('/spoil', lot_id='B1', sheet_id='S3', reason='纸面划伤')
        frozen = self.call('/handover', shift_id='N1', lot_ids=['B1'])
        actuals = frozen['lots'][0]
        self.assertEqual(actuals, {
            'lot_id': 'B1', 'proof_id': 'P1', 'booklet_ids': [old['booklet_id']],
            'unfinished_sheets': [{'sheet_id': 'S2', 'missing_pages': ['P2', 'A9']}],
            'rework': [{'original_sheet_id': 'S3', 'lot_id': 'B1', 'proof_id': 'P1',
                        'missing_pages': ['P2', 'A9'], 'replacement_sheet_id': None}],
        })
        newer = self.prepare('duplex', ('A9', 'Q7', 'N1'), ('S4',), 'R2', 'P2', 'B2', 'R1')
        self.assertEqual(newer['pages'], ['A9', 'Q7', 'N1'])
        self.print_page('P2', 'I6', sheet_id='S2')
        self.store = initialize_store(self.path)
        restored = self.call('/booklet/' + old['booklet_id'])
        self.assertEqual(restored, old)
        self.assertEqual(self.call('/handover/N1'), frozen)
        self.assertEqual(self.call('/handover', shift_id='N1', lot_ids=['B1']), frozen)
        self.assertEqual(self.call('/handover', 409, shift_id='N1', lot_ids=['B2'])['code'], 'handover_conflict')
        self.assertEqual(self.call('/handover', 404, shift_id='N2', lot_ids=['B1', 'unknown'])['entity'], 'lot')
        self.assertEqual(self.call('/handover/N2', 404)['code'], 'not_found')
        page_ids = [page['page_id'] for page in restored['pages']]
        missing = self.call('/handover/N1')['lots'][0]['unfinished_sheets'][0]['missing_pages']
        self.assertEqual(missing, ['P2', 'A9'])
        scenario('v8', {'original_proof': 'P1', 'later_proof': 'P2', 'shift_id': 'N1'},
                 ['Q7', 'P2', 'A9'], page_ids, ['P2', 'A9'], missing,
                 ['finish/booklets.py', 'finish/retrieval.py', 'shift/handover.py'],
                 '旧册沿 R1 的有序页列，交班冻结时 S2 只有 Q7，后来的 P2 不改原交班件。')
