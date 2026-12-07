from tests.fixtures import RelayCase, scenario


class LegacyPressTests(RelayCase):
    def mount_s1_s2(self):
        mount = self.http('/legacy/mount', sheet_id='S1')
        self.assertEqual((mount['status'], mount['sheet_id']), ('mounted', 'S1'))
        return mount

    def print_q7(self, clamp_id, request_id='Q7'):
        return self.http('/print', 202, sheet_id='S1', page_id='Q7', request_id=request_id, clamp_id=clamp_id)

    def test_clean_print_and_receipt(self):
        self.prepare(sheets=('S1', 'S2'))
        clamp = self.mount_s1_s2()['clamp_id']
        waiting = self.print_q7(clamp)
        self.assertEqual(waiting['status'], 'pending')
        self.assertEqual(self.rig_state()['busy'], True)
        self.finish()
        done = self.http('/legacy/reconcile', request_id='Q7')
        self.assertEqual(done['status'], 'printed')
        self.assertEqual((done['sheet_id'], done['clamp_id'], done['physical_cell'], done['paper_cell']),
                         ('S1', clamp, 'L', 'front:0'))
        self.assertEqual(self.reading(done['read_id']), {
            'sheet_id': 'S1', 'clamp_id': clamp, 'cell': 'L', 'page_id': 'Q7', 'read_id': done['read_id']})
        self.assertEqual(self.http('/print/Q7'), done)
        self.assertEqual(len(self.paper('S1')), 1)
        self.assertEqual(self.http('/print', 409, sheet_id='S1', page_id='Q7', request_id='Q7b',
                                   clamp_id=clamp)['code'], 'no_legal_cell')

    def test_lost_reply_held_instruction_prints_original_sheet_only(self):
        self.prepare(sheets=('S1', 'S2'))
        clamp = self.mount_s1_s2()['clamp_id']
        self.arm(True)
        waiting = self.print_q7(clamp)
        self.assertEqual(waiting['status'], 'pending')
        self.assertEqual(self.rig_state()['busy'], False)
        self.assertIsNone(self.rig.dispatch('POST', '/scan', {'cell': 'L'})[1]['page_id'])
        # Repeating the print with the held instruction pending is still pending.
        # A second mount cannot swap S1 out, and the original sheet stays in place.
        self.assertEqual(self.http('/legacy/mount', 409, sheet_id='S2')['code'], 'clamp_busy')
        # A late reconcile sees an empty cell: 202 and no new impression.
        first = self.http('/legacy/reconcile', 202, request_id='Q7')
        self.assertEqual(first['status'], 'pending')
        self.assertEqual(len(self.impressions('S1')), 0)
        # A repeat print must not add a stroke while the old leg can still print.
        again = self.print_q7(clamp)
        self.assertEqual(again['status'], 'pending')
        self.assertEqual(self.rig_state()['busy'], False)
        self.assertEqual(self.execute_held(), (200, {'status': 'engaged'}))
        self.assertEqual(self.rig_state(), {'mount': {'sheet_id': 'S1', 'clamp_id': clamp}, 'busy': True})
        # A release while the stroke is in flight is 202, not a new paper.
        self.assertEqual(self.http('/legacy/release', 202, request_id='Q7')['status'], 'pending')
        self.finish()
        done = self.http('/legacy/reconcile', request_id='Q7')
        self.assertEqual(self.http('/print/Q7'), done)
        self.restart_room()
        self.assertEqual(self.http('/legacy/reconcile', request_id='Q7'), done)
        self.assertEqual(done['status'], 'printed')
        self.assertEqual(done['sheet_id'], 'S1')
        self.assertEqual(self.reading(done['read_id'])['page_id'], 'Q7')
        self.assertEqual([(mark['cell'], mark['page_id']) for mark in self.paper('S1')], [('L', 'Q7')])
        self.assertEqual(len(self.paper('S2')), 0)
        self.assertEqual(self.impressions('S1')[0].impression_id, done['impression_id'])
        scenario('legacy-v1', {'sheet': 'S1', 'clamp': clamp, 'held_page': 'Q7'},
                 ['printed', 'L', 'front:0'], [done['status'], done['physical_cell'], done['paper_cell']],
                 [1, 0], [len(self.paper('S1')), len(self.paper('S2'))],
                 ['feed/legacy.py', 'feed/legacy_rig.py', 'press/impressions.py'],
                 '暂扣的旧指令只会落到原夹原纸；重开后按原号仍核回同一次实印。')

    def test_safe_release_then_swap_and_settle_empty(self):
        self.prepare(sheets=('S1', 'S2'))
        clamp = self.mount_s1_s2()['clamp_id']
        self.assertEqual(self.print_q7(clamp)['status'], 'pending')
        self.finish()
        self.assertEqual(self.http('/legacy/reconcile', request_id='Q7')['status'], 'printed')
        released = self.http('/legacy/release', request_id='Q7')
        self.assertEqual((released['status'], released['sheet_id'], released['clamp_id']),
                         ('printed', 'S1', clamp))
        self.assertEqual(self.http('/legacy/release', request_id='Q7'), released)
        self.assertEqual(self.rig_state()['mount'], None)
        second = self.http('/legacy/mount', sheet_id='S2')
        self.assertEqual(second['status'], 'mounted')
        self.assertEqual(self.deliver()[0], 409)
        self.assertEqual(self.rig_state()['busy'], False)
        self.assertEqual(self.paper('S2'), [])
        self.assertEqual(self.http('/print/Q7')['status'], 'printed')
        # The original number still replays the same confirmed impression.
        carried = self.http('/print', sheet_id='S1', page_id='Q7', request_id='Q7', clamp_id=clamp)
        self.assertEqual(carried['impression_id'], released['impression_id'])

    def test_safe_release_while_instruction_is_parked(self):
        self.prepare(sheets=('S1',))
        clamp = self.mount_s1_s2()['clamp_id']
        self.arm(False)
        self.print_q7(clamp)
        # Empty paper and no stroke in the press, but a parked leg can still print:
        # settling empty must stay pending.
        self.assertEqual(self.http('/legacy/reconcile', 202, settle_empty=True, request_id='Q7')['reason'],
                         'instruction_may_still_print')
        # A safe release may take the paper; the parked leg then finds no clamp.
        self.assertEqual(self.http('/legacy/release', request_id='Q7')['status'], 'released')
        self.assertEqual(self.rig_state()['mount'], None)
        self.assertEqual(self.paper('S1'), [])
        self.assertEqual(self.http('/print/Q7')['status'], 'released')
        self.assertEqual(self.http('/print', 409, sheet_id='S1', page_id='Q7', request_id='Q7',
                                   clamp_id=clamp)['code'], 'request_released')

    def test_settle_empty_withholds_while_instruction_is_parked(self):
        self.prepare(sheets=('S1',))
        clamp = self.mount_s1_s2()['clamp_id']
        self.arm(False)
        self.print_q7(clamp)
        self.assertEqual(self.http('/legacy/reconcile', 202, settle_empty=True, request_id='Q7')['reason'],
                         'instruction_may_still_print')
        self.assertEqual(self.http('/legacy/release', request_id='Q7')['status'], 'released')
        self.assertEqual(self.rig_state()['mount'], None)
        # The parked leg is still on the line; delivering it cannot reach any paper.
        self.assertEqual(self.deliver()[0], 409)
        self.assertEqual(self.rig_state()['busy'], False)

    def test_clear_then_carry_on_same_number(self):
        self.prepare(sheets=('S1',))
        clamp = self.mount_s1_s2()['clamp_id']
        # Send the first leg nowhere: the line reports it unlinked, so it can never print.
        self.unlink()
        self.assertEqual(self.print_q7(clamp)['reason'], 'line_unlinked')
        self.rig.dispatch('POST', '/fixture/link', {'port': self.room.server_port})
        self.assertEqual(self.http('/legacy/reconcile', 202, request_id='Q7')['reason'], 'no_ink')
        cleared = self.http('/legacy/reconcile', settle_empty=True, request_id='Q7')
        self.assertEqual((cleared['status'], cleared['clamp_id']), ('clear', clamp))
        # The same number now runs again, leaving exactly one stroke on the paper.
        self.assertEqual(self.print_q7(clamp)['status'], 'pending')
        self.finish()
        done = self.http('/legacy/reconcile', request_id='Q7')
        self.assertEqual(done['status'], 'printed')
        self.assertEqual(len(self.paper('S1')), 1)
        self.assertEqual(self.http('/legacy/reconcile', request_id='Q7'), done)

    def test_device_unreachable_keeps_the_request_open(self):
        self.prepare(sheets=('S1', 'S2'))
        self.store.legacy_wire = 'http://127.0.0.1:1'
        self.assertEqual(self.http('/legacy/mount', 202, sheet_id='S1')['reason'], 'device_unavailable')
        self.assertEqual(self.http('/legacy/mount', 202, sheet_id='S2')['status'], 'pending')
        self.assertEqual(self.http('/print', 409, sheet_id='S1', page_id='Q7', request_id='Q7',
                                   clamp_id='1')['code'], 'clamp_mismatch')
        self.store.legacy_wire = self.rig_url
        self.assertEqual(self.http('/legacy/mount', sheet_id='S1')['status'], 'mounted')
        self.assertEqual(self.print_q7(self.http('/legacy/mount', sheet_id='S1')['clamp_id'])['status'],
                         'pending')

    def test_released_request_replays_or_continues(self):
        self.prepare(sheets=('S1',))
        clamp = self.mount_s1_s2()['clamp_id']
        # A reply that never arrives, with the sheet still blank, leaves no stroke.
        self.arm(True)
        self.assertEqual(self.print_q7(clamp)['status'], 'pending')
        self.assertEqual(self.http('/legacy/release', request_id='Q7')['status'], 'released')
        self.assertEqual(self.rig_state()['mount'], None)
        # After pickup the original request is closed; the same parameters replay it.
        self.assertEqual(self.http('/legacy/release', request_id='Q7')['status'], 'released')
        self.assertEqual(self.http('/print/Q7')['status'], 'released')

    def test_engaged_instruction_blocks_release(self):
        self.prepare(sheets=('S1',))
        clamp = self.mount_s1_s2()['clamp_id']
        self.print_q7(clamp)
        self.assertEqual(self.rig_state()['busy'], True)
        self.assertEqual(self.http('/legacy/release', 202, request_id='Q7')['status'], 'pending')
        self.assertEqual(self.rig_state()['busy'], True)

    def test_unknowns_mismatch_and_read_only(self):
        # A print on a sheet that was never mounted is a clamp conflict.
        self.prepare(sheets=('S1', 'S2'))
        self.assertEqual(self.http('/legacy/mount', 404, sheet_id='NOPE')['code'], 'not_found')
        self.assertEqual(self.http('/print', 409, sheet_id='S1', page_id='Q7', request_id='X1',
                                   clamp_id='9')['code'], 'clamp_mismatch')
        self.assertEqual(self.http('/legacy/reconcile', 404, request_id='X1')['entity'], 'print')
        self.assertEqual(self.http('/legacy/release', 404, request_id='X1')['code'], 'not_found')
        clamp = self.http('/legacy/mount', sheet_id='S1')['clamp_id']
        waiting = self.print_q7(clamp)
        self.assertEqual(self.http('/print', 409, sheet_id='S1', page_id='P2', request_id='Q7',
                                   clamp_id=clamp)['code'], 'print_request_mismatch')
        self.assertEqual(self.http('/print', 409, sheet_id='S2', page_id='Q7', request_id='Q7',
                                   clamp_id=clamp)['code'], 'print_request_mismatch')
        self.assertEqual(self.http('/print/Q7', 202)['status'], 'pending')
        self.assertEqual(len(self.impressions('S1')), 0)
        self.assertEqual(self.http('/print', 409, sheet_id='S1', page_id='Q7', request_id='Q7')['code'],
                         'sheet_on_legacy_clamp')
        self.assertEqual(self.http('/print', 400, sheet_id='S1', page_id='Q7', request_id='Q7', clamp_id='')['code'],
                         'invalid_input')
        self.assertEqual(self.http('/legacy/mount', 409, sheet_id='S2')['code'], 'clamp_busy')
        self.assertEqual(self.http('/turn', 409, sheet_id='S1', request_id='T1')['code'],
                         'sheet_on_legacy_clamp')
        self.assertEqual(self.http('/spoil', 409, lot_id='B1', sheet_id='S1', reason='x')['code'],
                         'sheet_on_legacy_clamp')
        self.assertEqual(self.print_page('Q7', 'ORD', sheet_id='S1', code=409)['code'],
                         'sheet_on_legacy_clamp')
        # The original instruction still holds the only stroke on the clamp.
        self.finish()
        self.assertEqual(self.http('/legacy/reconcile', request_id='Q7')['status'], 'printed')
        self.assertEqual(self.http('/legacy/release', request_id='Q7')['status'], 'printed')
        self.assertEqual(self.rig_state()['mount'], None)

    def test_mount_requires_duplex_front(self):
        self.prepare('swing', ('Q', 'P'), ('S1',), 'R1', 'P1', 'B1')
        self.assertEqual(self.http('/legacy/mount', 409, sheet_id='S1')['code'], 'legacy_duplex_only')
        self.prepare(sheets=('S2',), revision_id='R2', proof_id='P2', lot_id='B2')
        self.begin_turn(sheet_id='S2', request_id='T1')
        self.assertEqual(self.http('/legacy/mount', 409, sheet_id='S2')['code'], 'sheet_turn_pending')

    def test_booklet_uses_confirmed_impressions_only(self):
        self.prepare(sheets=('S1', 'S2'))
        clamp = self.mount_s1_s2()['clamp_id']
        self.print_q7(clamp, 'Q7')
        self.assertEqual(self.http('/booklet', 409, lot_id='B1', sheet_ids=['S1'])['pages'],
                         ['Q7', 'P2', 'A9'])
        self.finish()
        q7 = self.http('/legacy/reconcile', request_id='Q7')
        p2 = self.http('/print', 202, sheet_id='S1', page_id='P2', request_id='P2', clamp_id=clamp)
        self.finish()
        p2 = self.http('/legacy/reconcile', request_id='P2')
        self.assertEqual((p2['physical_cell'], p2['paper_cell']), ('R', 'front:1'))
        self.assertEqual(self.http('/booklet', 409, lot_id='B1', sheet_ids=['S1'])['pages'], ['A9'])
        self.assertEqual(self.http('/legacy/release', request_id='Q7')['status'], 'printed')
        self.assertEqual(self.rig_state()['mount'], None)
        self.begin_turn(sheet_id='S1', request_id='T1')
        self.apply_turn('T1')
        self.report_turn('T1')
        a9 = self.print_page('A9', 'A9', sheet_id='S1')
        booklet = self.http('/booklet', lot_id='B1', sheet_ids=['S1'])
        self.assertEqual([page['page_id'] for page in booklet['pages']], ['Q7', 'P2', 'A9'])
        self.assertEqual([page['impression_id'] for page in booklet['pages']],
                         [q7['impression_id'], p2['impression_id'], a9['impression_id']])
        self.assertEqual(self.http('/print/Q7'), q7)
