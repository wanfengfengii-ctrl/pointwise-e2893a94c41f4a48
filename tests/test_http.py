from tests.fixtures import PrintroomCase, http_call, running_http


class HTTPTests(PrintroomCase):
    def test_public_entrypoints(self):
        with running_http(self.store) as port:
            def call(path, code=200, **data):
                actual, result = http_call(port, path, **data)
                self.assertEqual(actual, code, result)
                return result

            proof = call('/proof', proof_id='P1', revision_id='R1', paper_type='duplex', pages=['Q7', 'P2', 'A9'])
            self.assertIsNone(proof['cells'][3]['page_id'])
            self.assertEqual(call('/start', 409, lot_id='B1', proof_id='P1', sheet_ids=['S', 'BAD'])['code'],
                             'unconfirmed_proof')
            call('/proof/confirm', proof_id='P1')
            start = call('/start', lot_id='B1', proof_id='P1', sheet_ids=['S', 'BAD'])
            self.assertEqual({sheet['sheet_id'] for sheet in start['sheets']}, {'S', 'BAD'})
            call('/spoil', lot_id='B1', sheet_id='BAD', reason='折角')
            call('/spoil/replacement', original_sheet_id='BAD', replacement_sheet_id='NEW')
            first = call('/print', sheet_id='S', page_id='Q7', request_id='I1')
            second = call('/print', sheet_id='S', page_id='P2', request_id='I2')
            call('/turn', 202, sheet_id='S', request_id='T1')
            call('/device/turn/apply', request_id='T1')
            call('/turn/T1', 202)
            reported = call('/device/turn/report', request_id='T1')
            self.assertEqual(call('/turn/T1'), reported)
            last = call('/print', sheet_id='S', page_id='A9', request_id='I3')
            self.assertEqual(call('/print/I3'), last)
            self.assertEqual([item['physical_cell'] for item in (first, second, last)], ['L', 'R', 'R'])
            booklet = call('/booklet', lot_id='B1', sheet_ids=['S'])
            self.assertEqual([page['page_id'] for page in booklet['pages']], ['Q7', 'P2', 'A9'])
            self.assertEqual(call('/booklet/' + booklet['booklet_id']), booklet)
            frozen = call('/handover', shift_id='N1', lot_ids=['B1'])
            self.assertEqual(call('/handover/N1'), frozen)
            self.assertEqual(frozen['lots'][0]['booklet_ids'], [booklet['booklet_id']])
            self.assertEqual(frozen['lots'][0]['unfinished_sheets'], [
                {'sheet_id': 'NEW', 'missing_pages': ['Q7', 'P2', 'A9']},
            ])
            self.assertEqual(call('/print/unknown', 404)['entity'], 'print')
            self.assertEqual(call('/print', 400, sheet_id='S', page_id='A9')['code'], 'invalid_input')
