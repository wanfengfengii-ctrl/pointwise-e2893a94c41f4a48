from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from feed.legacy_rig import LegacyRig, serve


class UncheckedReceiverRig(LegacyRig):
    def _forward(self, port, message):
        return self.dispatch('POST', '/engage', message['body'])


class LegacyRigTest(unittest.TestCase):
    def test_held_instruction_can_reach_a_different_sheet(self):
        with closing(UncheckedReceiverRig(':memory:')) as rig:
            def post(route, **data):
                return rig.dispatch('POST', route, data)

            self.assertEqual(post('/mount', sheet_id='S1')[1]['clamp_id'], '1')
            self.assertEqual(post('/fixture/hold', drop_reply=True)[0], 200)
            self.assertIsNone(post('/wire', path='/device/legacy/raw-test', body={'cell': 'L', 'page_id': 'Q7'}))
            _, reading = post('/scan', cell='L')
            self.assertEqual((reading['sheet_id'], reading['clamp_id'], reading['page_id']), ('S1', '1', None))
            self.assertEqual(post('/unmount')[0], 200)
            self.assertEqual(post('/mount', sheet_id='S2')[1]['clamp_id'], '2')
            self.assertEqual(post('/fixture/deliver')[0], 200)
            self.assertEqual(post('/unmount'), (409, {'error': 'busy'}))
            self.assertIsNone(post('/scan', cell='L')[1]['page_id'])
            self.assertEqual(post('/fixture/finish')[0], 200)
            stamped = post('/scan', cell='L')
            self.assertEqual(stamped[1], {'sheet_id': 'S2', 'clamp_id': '2', 'cell': 'L',
                                          'page_id': 'Q7', 'read_id': '3'})
            self.assertEqual(post('/fixture/reading', read_id='3'), stamped)
            self.assertEqual(post('/fixture/paper', sheet_id='S1')[1]['marks'], [])
            self.assertEqual(len(post('/fixture/paper', sheet_id='S2')[1]['marks']), 1)

    def test_engaged_stroke_survives_device_reopen(self):
        with TemporaryDirectory(prefix='legacy-rig-test-') as folder:
            path = Path(folder) / 'rig.sqlite'
            with closing(LegacyRig(path)) as rig:
                _, mount = rig.dispatch('POST', '/mount', {'sheet_id': 'S1'})
                self.assertEqual(rig.dispatch('POST', '/engage', {'cell': 'R', 'page_id': 'P2'}),
                                 (200, {'status': 'engaged'}))
            with closing(LegacyRig(path)) as reopened:
                self.assertEqual(reopened.dispatch('GET', '/state'), (200, {'mount': mount, 'busy': True}))
                self.assertEqual(reopened.dispatch('POST', '/unmount', {})[0], 409)
                self.assertEqual(reopened.dispatch('POST', '/fixture/finish', {})[0], 200)
                code, result = reopened.dispatch('POST', '/scan', {'cell': 'R'})
                self.assertEqual(code, 200)
                self.assertEqual(result, {**mount, 'cell': 'R', 'page_id': 'P2', 'read_id': '1'})

    def test_delivery_forwards_http_response(self):
        with closing(LegacyRig(':memory:')) as rig, serve(rig) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                self.assertEqual(rig.dispatch('POST', '/fixture/link', {'port': server.server_port})[0], 200)
                envelope = {'path': '/device/legacy/fixture-unknown-route', 'body': {'cell': 'R'}}
                self.assertEqual(rig.dispatch('POST', '/fixture/hold', {'drop_reply': False})[0], 200)
                self.assertEqual(rig.dispatch('POST', '/wire', envelope), (202, {'status': 'held'}))
                self.assertEqual(rig.dispatch('POST', '/fixture/deliver', {}), (404, {'error': 'unknown_route'}))
                self.assertEqual(rig.dispatch('POST', '/fixture/deliver', {}), (409, {'error': 'no_held_message'}))
            finally:
                server.shutdown()
                worker.join()
