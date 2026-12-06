import socket
from threading import Event

from feed.turns import read_confirmed_orientation
from shift.service import initialize_store
from tests.fixtures import PrintroomCase, http_call, open_print_request, running_http, scenario


class PressTests(PrintroomCase):
    def test_flip_then_fill(self):
        self.prepare()
        impressions = self.print_duplex()
        actual = [(item['page_id'], item['physical_cell'], item['paper_cell']) for item in impressions]
        self.assertEqual(actual, [('Q7', 'L', 'front:0'), ('P2', 'R', 'front:1'), ('A9', 'R', 'back:0')])
        self.assertEqual([item['orientation'] for item in impressions], ['front', 'front', 'back'])
        self.assertEqual([item.impression_id for item in self.impressions()], [1, 2, 3])
        self.assertEqual(self.call('/print/I1'), impressions[0])

    def test_no_legal_cell(self):
        self.prepare()
        for page, request_id in (('A9', 'I1'), ('other', 'I2')):
            result = self.print_page(page, request_id, code=409)
            self.assertEqual(result['code'], 'no_legal_cell')
            self.assertEqual(self.call('/print/' + request_id, 409), result)
        self.assertEqual(self.impressions(), ())
        first = self.print_page('Q7', 'I3')
        self.assertEqual(first['physical_cell'], 'L')
        self.assertEqual(self.print_page('Q7', 'I4', code=409)['code'], 'no_legal_cell')
        self.assertEqual(len(self.impressions()), 1)

    def test_unknown_different_cells(self):
        self.prepare('swing', ('Q', 'P'))
        original = self.print_page('Q', 'I1')
        self.assertEqual((original['physical_cell'], original['paper_cell']), ('R', 'front:0'))
        waiting = self.begin_turn()
        self.assertEqual(self.report_turn(code=202), waiting)
        action = self.apply_turn()
        self.assertEqual(self.apply_turn(), action)
        self.assertEqual(action['orientation'], 'back')
        self.assertEqual(self.call('/turn/T1', 202), waiting)
        with self.store.business() as db:
            self.assertIsNone(read_confirmed_orientation(db, 'S'))
        pending = self.print_page('P', 'I2', code=202)
        actual_pending = [pending['status'], len(self.impressions())]
        self.assertEqual(actual_pending, ['pending', 1])
        self.assertEqual(self.call('/print/I2', 202), pending)
        self.assertEqual(self.print_page('Q', 'I2', code=409)['code'], 'print_request_mismatch')
        self.store = initialize_store(self.path)
        completed_turn = self.report_turn()
        self.assertEqual(completed_turn['event_id'], action['event_id'])
        done = self.print_page('P', 'I2')
        actual_final = [done['physical_cell'], done['paper_cell'], len(self.impressions())]
        self.assertEqual(actual_final, ['R', 'back:0', 2])
        self.assertEqual(self.call('/print/I1'), original)
        self.assertEqual(self.call('/print/I2'), done)
        scenario('v4', {'stock': 'swing', 'pending_turn': 'T1', 'page': 'P'}, ['pending', 1], actual_pending,
                 ['R', 'back:0', 2], actual_final, ['feed/turns.py', 'press/placement.py', 'press/merges.py'],
                 '正放缺页在 L，翻后在 R；只有已有 Q 的一次印次能在待核阶段查到。')

    def test_unknown_common_cell(self):
        for already_flipped in (False, True):
            suffix = str(int(already_flipped))
            sheet = 'S' + suffix
            with self.subTest(already_flipped=already_flipped):
                self.prepare('window', ('Q', 'P'), (sheet,), 'R' + suffix, 'P' + suffix, 'B' + suffix)
                first = self.print_page('Q', 'Q' + suffix, sheet_id=sheet)
                turn_id = 'T' + suffix
                self.begin_turn(turn_id, sheet)
                if already_flipped:
                    self.apply_turn(turn_id)
                result = self.print_page('P', 'I' + suffix, sheet_id=sheet)
                actual = [result['physical_cell'], result['paper_cell'], len(self.impressions(sheet))]
                self.assertEqual(actual, ['C', 'back:0', 2])
                self.assertEqual(result['orientation'], 'back' if already_flipped else 'front')
                self.assertEqual(self.call('/turn/' + turn_id, 202)['status'], 'pending')
                self.apply_turn(turn_id)
                self.report_turn(turn_id)
                replay = self.print_page('P', 'I' + suffix, sheet_id=sheet)
                self.assertEqual(replay, result)
                self.assertEqual(self.call('/print/Q' + suffix), first)
                self.assertEqual([item.page_id for item in self.impressions(sheet)], ['Q', 'P'])
                downstream = [replay['impression_id'] == result['impression_id'], len(self.impressions(sheet))]
                self.assertEqual(downstream, [True, 2])
                scenario('v5', {'stock': 'window', 'action_already_applied': already_flipped, 'page': 'P'},
                         ['C', 'back:0', 2], actual, [True, 2], downstream,
                         ['feed/transport.py', 'press/placement.py', 'press/merges.py'],
                         '双侧窗口均指向 C；回报后同号和印次数仍保持。')

    def test_late_flip_and_receipt(self):
        self.prepare('swing', ('Q', 'P'), sheets=('S', 'S2'))
        first = self.print_page('Q', 'I1')
        preview_ready = Event()
        release_preview = Event()
        reply_ready = Event()
        release_reply = Event()
        previews = []
        replies = []

        def at_preview(request, placement):
            if request.request_id == 'I2':
                previews.append(placement.physical_cell)
                preview_ready.set()
                if not release_preview.wait(10):
                    raise RuntimeError('test did not release the press preview')

        def at_reply(method, path, result):
            if method == 'POST' and path == '/print' and result.get('request_id') == 'I2':
                replies.append(result)
                reply_ready.set()
                if not release_reply.wait(10):
                    raise RuntimeError('test did not release the HTTP reply')

        with running_http(self.store, before_impression=at_preview, before_reply=at_reply) as port:
            try:
                with open_print_request(port, sheet_id='S', page_id='P', request_id='I2') as client:
                    self.assertTrue(preview_ready.wait(8))
                    self.assertEqual(previews, ['L'])
                    self.assertEqual(len(self.impressions()), 1)
                    self.assertEqual(http_call(port, '/turn', sheet_id='S', request_id='T1')[0], 202)
                    self.assertEqual(http_call(port, '/turn', sheet_id='S2', request_id='T1')[1]['code'],
                                     'turn_request_mismatch')
                    code, event = http_call(port, '/device/turn/apply', request_id='T1')
                    self.assertEqual((code, event['orientation']), (200, 'back'))
                    code, turn = http_call(port, '/device/turn/report', request_id='T1')
                    self.assertEqual((code, turn['event_id']), (200, event['event_id']))
                    release_preview.set()
                    self.assertTrue(reply_ready.wait(8))
                    self.assertEqual(replies[0]['status'], 'printed')
                    self.assertEqual(replies[0]['physical_cell'], 'R')
                    self.assertEqual(replies[0]['turn_event_id'], event['event_id'])
                    client.shutdown(socket.SHUT_RDWR)
                release_reply.set()
            finally:
                release_preview.set()
                release_reply.set()

        self.store = initialize_store(self.path)
        with running_http(self.store) as port:
            code, replay = http_call(port, '/print', sheet_id='S', page_id='P', request_id='I2')
            self.assertEqual((code, replay), (200, replies[0]))
            self.assertEqual(http_call(port, '/print/I2'), (200, replay))
            self.assertEqual(http_call(port, '/turn/T1'), (200, turn))
            self.assertEqual(http_call(port, '/turn', sheet_id='S', request_id='T1'), (200, turn))
            code, mismatch = http_call(port, '/print', sheet_id='S', page_id='Q', request_id='I2')
            self.assertEqual((code, mismatch['code']), (409, 'print_request_mismatch'))
            code, booklet = http_call(port, '/booklet', lot_id='B1', sheet_ids=['S'])
            self.assertEqual(code, 200)
        actual = [[item.page_id, item.physical_cell, item.paper_cell] for item in self.impressions()]
        expected = [['Q', 'R', 'front:0'], ['P', 'R', 'back:0']]
        self.assertEqual(actual, expected)
        self.assertEqual(self.call('/print/I1'), first)
        sources = [page['impression_id'] for page in booklet['pages']]
        self.assertEqual(sources, [first['impression_id'], replay['impression_id']])
        self.assertEqual(sources, [1, 2])
        scenario('v6', {'preview_cell': previews[0], 'turn': turn['request_id'], 'replayed': 'I2'},
                 expected, actual, [1, 2], sources, ['feed/transport.py', 'press/merges.py', 'finish/booklets.py'],
                 '翻面完成后 P 应落 R，Q 的原纸格保持 front:0。签册引用原印次一和唯一新增印次二。')

    def test_spoiled_replacement(self):
        self.prepare('swing', ('Q', 'P'))
        old = self.print_page('Q', 'I1')
        spoiled = self.call('/spoil', lot_id='B1', sheet_id='S', reason='错印')
        self.assertEqual(spoiled['rework']['missing_pages'], ['Q', 'P'])
        self.assertEqual(self.call('/spoil/replacement', 409, original_sheet_id='S', replacement_sheet_id='S')['code'],
                         'sheet_exists')
        replacement = self.call('/spoil/replacement', original_sheet_id='S', replacement_sheet_id='S2')
        self.assertEqual((replacement['lot_id'], replacement['proof_id'], replacement['replacement_sheet_id']),
                         ('B1', 'P1', 'S2'))
        self.assertEqual(self.print_page('P', 'I2', code=409)['code'], 'sheet_unavailable')
        self.assertEqual(self.call('/turn', 409, sheet_id='S', request_id='T1')['code'], 'sheet_unavailable')
        fresh = self.print_page('Q', 'I3', sheet_id='S2')
        self.assertNotEqual(fresh['impression_id'], old['impression_id'])
        self.assertEqual(self.call('/print/I1'), old)
        self.assertEqual([item.sheet_id for item in self.impressions('S2')], ['S2'])
        handover = self.call('/handover', shift_id='N1', lot_ids=['B1'])
        self.assertEqual(handover['lots'][0]['rework'][0]['missing_pages'], ['P'])
        self.assertEqual(handover['lots'][0]['unfinished_sheets'], [{'sheet_id': 'S2', 'missing_pages': ['P']}])
