from contextlib import contextmanager
from pathlib import Path
import json
import socket
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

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
