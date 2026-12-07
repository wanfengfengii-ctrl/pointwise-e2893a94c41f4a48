from contextlib import contextmanager
from pathlib import Path
import json
import socket
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from feed.legacy_rig import LegacyRig, serve as serve_rig
from press.impressions import list_impressions
from shift.service import dispatch, initialize_store, serve
from shift.store import pack


class PrintroomCase(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix='printroom-test-')
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'room.sqlite'
        self.store = initialize_store(self.path)

    def call(self, path, code=200, **data):
        status, result = dispatch(self.store, 'POST' if data else 'GET', path, data or None)
        self.assertEqual(status, code, result)
        return normalize(result)

    def prepare(self, paper_type='duplex', pages=('Q7', 'P2', 'A9'), sheets=('S',),
                revision_id='R1', proof_id='P1', lot_id='B1', parent_id=None):
        draft = {'revision_id': revision_id, 'proof_id': proof_id,
                 'paper_type': paper_type, 'pages': list(pages)}
        if parent_id is not None:
            draft['parent_id'] = parent_id
        self.call('/proof', **draft)
        proof = self.call('/proof/confirm', proof_id=proof_id)
        self.call('/start', proof_id=proof_id, lot_id=lot_id, sheet_ids=list(sheets))
        return proof

    def print_page(self, page_id, request_id, *, sheet_id='S', code=200):
        return self.call('/print', code, sheet_id=sheet_id, page_id=page_id, request_id=request_id)

    def begin_turn(self, request_id='T1', sheet_id='S'):
        return self.call('/turn', 202, request_id=request_id, sheet_id=sheet_id)

    def apply_turn(self, request_id='T1'):
        return self.call('/device/turn/apply', request_id=request_id)

    def report_turn(self, request_id='T1', code=200):
        return self.call('/device/turn/report', code, request_id=request_id)

    def print_duplex(self, sheet_id='S', prefix=''):
        first = self.print_page('Q7', prefix + 'I1', sheet_id=sheet_id)
        second = self.print_page('P2', prefix + 'I2', sheet_id=sheet_id)
        self.begin_turn(prefix + 'T1', sheet_id)
        self.apply_turn(prefix + 'T1')
        self.report_turn(prefix + 'T1')
        third = self.print_page('A9', prefix + 'I3', sheet_id=sheet_id)
        return [first, second, third]

    def impressions(self, sheet_id='S'):
        with self.store.business() as db:
            return list_impressions(db, sheet_id)


def normalize(value):
    return json.loads(pack(value))


@contextmanager
def running_http(store, **observers):
    with serve(store, **observers) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


def http_call(port, path, **data):
    body = pack(data).encode('utf-8') if data else None
    request = Request(f'http://127.0.0.1:{port}' + path, body, headers={'Content-Type': 'application/json'})
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        return response.status, json.load(response)


@contextmanager
def open_print_request(port, **data):
    body = pack(data).encode('utf-8')
    head = ('POST /print HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n'
            f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n').encode('ascii')
    with socket.create_connection(('127.0.0.1', port), timeout=10) as client:
        client.sendall(head + body)
        yield client


def scenario(case_id, supplied, expected, actual, downstream_expected, downstream_actual, code_paths, oracle):
    print('POINTWISE_SCENARIO ' + pack({
        'case_id': case_id, 'input': supplied, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': code_paths, 'oracle': oracle,
    }))

class RelayCase(PrintroomCase):
    """A printroom wired to the press fixture over a linked delivery line."""

    def setUp(self):
        super().setUp()
        self.rig = LegacyRig(':memory:')
        self.addCleanup(self.rig.close)
        self.server = serve_rig(self.rig)
        self.worker = Thread(target=self.server.serve_forever)
        self.worker.start()
        self.addCleanup(self._stop_worker)
        self.store = initialize_store(self.path, legacy_wire=self.rig_url)
        self.room = serve(self.store)
        self.room_worker = Thread(target=self.room.serve_forever)
        self.room_worker.start()
        self.addCleanup(self._stop_room)
        self.rig.dispatch('POST', '/fixture/link', {'port': self.room.server_port})

    @property
    def rig_url(self):
        return f'http://127.0.0.1:{self.server.server_port}'

    @property
    def rig_port(self):
        return self.server.server_port

    def _stop_worker(self):
        self.server.shutdown()
        self.worker.join()

    def _stop_room(self):
        self.room.shutdown()
        self.room_worker.join()

    def restart_room(self):
        self.room.shutdown()
        self.room_worker.join()
        self.store = initialize_store(self.path, legacy_wire=self.rig_url)
        self.room = serve(self.store)
        self.room_worker = Thread(target=self.room.serve_forever)
        self.room_worker.start()

    def http(self, path, code=200, **data):
        status, result = http_call(self.room.server_port, path, **data)
        self.assertEqual(status, code, result)
        return normalize(result)

    def rig_call(self, path, code=200, **data):
        status, result = self.rig.dispatch('POST', path, data or {})
        self.assertEqual(status, code, result)
        return normalize(result)

    def rig_state(self):
        return self.rig.dispatch('GET', '/state')[1]

    def arm(self, drop):
        self.rig.dispatch('POST', '/fixture/hold', {'drop_reply': drop})

    def unlink(self):
        """Cut the delivery line itself, leaving the clamp and paper intact."""
        with self.rig.lock, self.rig.db:
            state = json.loads(self.rig.db.execute('SELECT data FROM rig WHERE id=1').fetchone()[0])
            state['port'] = None
            self.rig.db.execute('UPDATE rig SET data=? WHERE id=1', (json.dumps(state),))

    def execute_held(self):
        """The rig delivers a parked instruction itself and records the answer."""
        return self.relay_held()

    def finish(self):
        self.rig_call('/fixture/finish')

    def deliver(self):
        code, result = self.rig.dispatch('POST', '/fixture/deliver', {})
        return code, result

    def relay_held(self):
        """Deliver a parked message through the rig's own forward."""
        status, answer = self.rig.dispatch('POST', '/fixture/deliver', {})
        return status, normalize(answer)

    def paper(self, sheet_id):
        return normalize(self.rig.dispatch('POST', '/fixture/paper', {'sheet_id': sheet_id})[1]['marks'])

    def reading(self, read_id):
        return normalize(self.rig.dispatch('POST', '/fixture/reading', {'read_id': read_id})[1])

