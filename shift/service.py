import argparse
import os
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from feed.legacy import lookup as legacy_lookup, mount, print_on_clamp, receive, reconcile, release
from feed.legacy_rig import LegacyRig, serve as serve_rig
from feed.transport import apply_turn
from feed.turns import lookup_turn, request_turn, settle_turn
from finish.booklets import is_sheet_issued, issue_booklet
from finish.retrieval import retrieve_booklet
from layout.manuscripts import register_manuscript
from layout.proofs import confirm_proof, create_proof
from layout.revisions import revise_manuscript
from press.merges import lookup_print, print_page
from press.clamps import require_not_mounted
from shift.handover import freeze_handover, read_handover
from shift.rework import assign_replacement
from shift.spoilage import spoil_sheet
from shift.store import BUSINESS_SCHEMA, DEVICE_SCHEMA, Problem, Store, key, pack
from shift.worklots import list_lot_sheets, start_lot


_MAX_BODY = 64 * 1024


def initialize_store(path, *, legacy_db=None, legacy_wire=None):
    store = Store(path, legacy_db=legacy_db, legacy_wire=legacy_wire)
    for transaction, schema in ((store.business, BUSINESS_SCHEMA), (store.device, DEVICE_SCHEMA)):
        with transaction(write=True) as db:
            for statement in schema:
                db.execute(statement)
    return store


def load_demo(store):
    sample_dir = Path(__file__).resolve().parents[1] / 'samples'
    draft = json.loads((sample_dir / 'manuscript.json').read_text(encoding='utf-8'))
    batch = json.loads((sample_dir / 'worklot.json').read_text(encoding='utf-8'))
    with store.business(write=True) as db:
        if db.execute('SELECT 1 FROM demo_seeds WHERE seed_id = ?', (batch['seed_id'],)).fetchone():
            return {'status': 'already_seeded', 'lot_id': batch['lot_id']}
        register_manuscript(db, **draft)
        create_proof(db, batch['proof_id'], draft['revision_id'])
        confirm_proof(db, batch['proof_id'])
        start_lot(db, batch['lot_id'], batch['proof_id'], batch['sheet_ids'])
        db.execute('INSERT INTO demo_seeds VALUES (?)', (batch['seed_id'],))
    return {'status': 'seeded', 'lot_id': batch['lot_id']}


def _fields(data, required, optional=(), arrays=(), flags=()):
    if not isinstance(data, dict) or set(required) - data.keys() or data.keys() - set(required) - set(optional):
        raise Problem('invalid_input', field='request_fields', required=list(required))
    for name, value in data.items():
        if name not in arrays and name not in flags and name != 'reason':
            key(value, name)
    return data


def _turn_response(receipt):
    return {'status': 'pending' if receipt.pending else 'turned', **asdict(receipt)}


def _not_on_clamp(store, sheet_id, action):
    with store.business() as db:
        require_not_mounted(db, sheet_id, action)


def _snapshot(status, value):
    return {'status': status, **asdict(value)}


def _post(store, path, data, before_impression):
    if path == '/print':
        args = _fields(data, ('sheet_id', 'page_id', 'request_id'), ('clamp_id',))
        if 'clamp_id' in args:
            return print_on_clamp(store, **args)
        _not_on_clamp(store, args['sheet_id'], 'print')
        return print_page(store, **args, before_impression=before_impression)
    if path == '/legacy/mount':
        return mount(store, **_fields(data, ('sheet_id',)))
    if path == '/legacy/reconcile':
        args = _fields(data, ('request_id',), ('settle_empty',), flags=('settle_empty',))
        if 'settle_empty' in args and not isinstance(args['settle_empty'], bool):
            raise Problem('invalid_input', field='settle_empty')
        return reconcile(store, args['request_id'], args.get('settle_empty', False))
    if path == '/legacy/release':
        return release(store, **_fields(data, ('request_id',)))
    if path.startswith('/device/legacy/'):
        return receive(store, path[len('/device/legacy/'):], data)
    if path == '/device/turn/apply':
        args = _fields(data, ('request_id',))
        return _snapshot('applied', apply_turn(store, **args))
    if path == '/device/turn/report':
        args = _fields(data, ('request_id',))
        return _turn_response(settle_turn(store, **args))

    with store.business(write=True) as db:
        if path == '/proof':
            args = _fields(data, ('proof_id', 'revision_id'), ('paper_type', 'pages', 'parent_id'), ('pages',))
            revision = args['revision_id']
            draft_fields = set(args) - {'proof_id', 'revision_id'}
            if draft_fields:
                if not {'paper_type', 'pages'}.issubset(draft_fields):
                    raise Problem('invalid_input', field='draft_fields')
                if 'parent_id' in args:
                    revise_manuscript(db, revision, args['parent_id'], args['paper_type'], args['pages'])
                else:
                    register_manuscript(db, revision, args['paper_type'], args['pages'])
            return _snapshot('draft', create_proof(db, args['proof_id'], revision))
        if path == '/proof/confirm':
            return _snapshot('confirmed', confirm_proof(db, **_fields(data, ('proof_id',))))
        if path == '/start':
            args = _fields(data, ('lot_id', 'proof_id', 'sheet_ids'), arrays=('sheet_ids',))
            lot = start_lot(db, **args)
            return {**_snapshot('started', lot),
                    'sheets': [asdict(sheet) for sheet in list_lot_sheets(db, lot.lot_id)]}
        if path == '/turn':
            args = _fields(data, ('sheet_id', 'request_id'))
            require_not_mounted(db, args['sheet_id'], 'turn')
            return _turn_response(request_turn(db, **args))
        if path == '/spoil':
            args = _fields(data, ('lot_id', 'sheet_id', 'reason'))
            require_not_mounted(db, args['sheet_id'], 'spoil')
            return _snapshot('spoiled', spoil_sheet(db, **args, is_issued=lambda sheet: is_sheet_issued(db, sheet)))
        if path == '/spoil/replacement':
            args = _fields(data, ('original_sheet_id', 'replacement_sheet_id'))
            return _snapshot('assigned', assign_replacement(db, **args))
        if path == '/booklet':
            args = _fields(data, ('lot_id', 'sheet_ids'), arrays=('sheet_ids',))
            return _snapshot('issued', issue_booklet(db, **args))
        if path == '/handover':
            args = _fields(data, ('shift_id', 'lot_ids'), arrays=('lot_ids',))
            return _snapshot('frozen', freeze_handover(db, **args))
    raise Problem('route_not_found')


def _get(store, path):
    parts = path.split('/')
    if len(parts) != 3:
        raise Problem('route_not_found')
    _, resource, identifier = parts
    key(identifier, 'identifier')
    with store.business() as db:
        if resource == 'turn':
            return _turn_response(lookup_turn(db, identifier))
        if resource == 'print':
            if db.execute('SELECT 1 FROM legacy_press WHERE request_id = ?', (identifier,)).fetchone():
                return legacy_lookup(db, identifier)
            return lookup_print(db, identifier)
        if resource == 'booklet':
            return _snapshot('issued', retrieve_booklet(db, identifier))
        if resource == 'handover':
            return _snapshot('frozen', read_handover(db, identifier))
    raise Problem('route_not_found')


def dispatch(store, method, path, data=None, *, before_impression=None):
    try:
        path = unquote(urlsplit(path).path)
        if method == 'POST':
            result = _post(store, path, data, before_impression)
        elif method == 'GET':
            result = _get(store, path)
        else:
            raise Problem('route_not_found')
    except Problem as problem:
        result = problem.response()
    if path.startswith('/device/legacy/') and isinstance(result, tuple):
        return result
    if result['status'] == 'pending':
        return 202, result
    if result['status'] != 'rejected':
        return 200, result
    return {'invalid_input': 400, 'not_found': 404, 'route_not_found': 404}.get(result['code'], 409), result


def serve(store, port=0, *, before_impression=None, before_reply=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _body(self):
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= _MAX_BODY:
                    raise ValueError
                return json.loads(self.rfile.read(length).decode('utf-8'))
            except (ValueError, RecursionError):
                raise Problem('invalid_input', field='json') from None

        def _handle(self):
            try:
                body = self._body() if self.command == 'POST' else None
            except Problem as problem:
                code, result = 400, problem.response()
            else:
                code, result = dispatch(store, self.command, self.path, body, before_impression=before_impression)
            if before_reply is not None:
                before_reply(self.command, self.path, result)
            payload = pack(result).encode('utf-8')
            try:
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                return

        do_GET = _handle
        do_POST = _handle

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def _run_legacy_demo(folder, note):
    rig = LegacyRig(str(Path(folder) / 'rig.sqlite'))
    rig_server = serve_rig(rig)
    rig_worker = Thread(target=rig_server.serve_forever)
    rig_worker.start()
    try:
        rig_url = f'http://127.0.0.1:{rig_server.server_port}'
        store = initialize_store(Path(folder) / 'legacy.sqlite', legacy_wire=rig_url)
        load_demo(store)
        with serve(store) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                rig.dispatch('POST', '/fixture/link', {'port': server.server_port})
                note(f'http://127.0.0.1:{server.server_port}', store, rig)
            finally:
                server.shutdown()
                worker.join()
    finally:
        rig_server.shutdown()
        rig_worker.join()
        rig.close()


def _run_legacy_demo_standalone():
    with TemporaryDirectory(prefix='printroom-legacy-demo-') as folder:
        _run_legacy_demo(folder, _legacy_scenario)


def _legacy_scenario(base, store, rig):
    def call(path, code=200, **data):
        body = pack(data).encode('utf-8') if data else None
        request = Request(base + path, body, headers={'Content-Type': 'application/json'})
        try:
            with urlopen(request, timeout=10) as response:
                return json.load(response)
        except HTTPError as error:
            answer = json.load(error)
            if answer.get('status') == 'pending':
                return answer
            raise

    def rig_call(path, **data):
        status, answer = rig.dispatch('POST', path, data)
        if status != 200:
            raise RuntimeError(f'fixture rejected {path}: {answer}')
        return answer

    sheet = 'DEMO-S1'
    mount = call('/legacy/mount', sheet_id=sheet)
    clamp = mount['clamp_id']
    rig_call('/fixture/hold', drop_reply=False)
    waiting = call('/print', sheet_id=sheet, page_id='P2', request_id='DEMO-L2', clamp_id=clamp)
    if waiting['status'] != 'pending':
        raise RuntimeError('a parked instruction must not report printed')
    rejected = call('/legacy/reconcile', settle_empty=True, request_id='DEMO-L2')
    if rejected['status'] != 'pending':
        raise RuntimeError('an instruction that can still print must not settle empty')
    rig.dispatch('POST', '/fixture/deliver', {})
    rig.dispatch('POST', '/fixture/finish', {})
    done = call('/legacy/reconcile', request_id='DEMO-L2')
    if done['status'] != 'printed' or done['physical_cell'] != 'R':
        raise RuntimeError('the settled instruction must report the R landing')
    reading = rig.dispatch('POST', '/fixture/reading', {'read_id': done['read_id']})[1]
    if (reading['sheet_id'], reading['clamp_id'], reading['page_id']) != (sheet, clamp, 'P2'):
        raise RuntimeError('the reading does not match the settled request')
    left = call('/print', sheet_id=sheet, page_id='Q7', request_id='DEMO-L1', clamp_id=clamp)
    rig.dispatch('POST', '/fixture/finish', {})
    left = call('/legacy/reconcile', request_id='DEMO-L1')
    if left['physical_cell'] != 'L':
        raise RuntimeError('the left front slot must land at L')
    released = call('/legacy/release', request_id='DEMO-L2')
    if released['status'] != 'printed':
        raise RuntimeError('a settled request must still read as printed after pickup')
    call('/legacy/release', request_id='DEMO-L1')
    turn = call('/turn', sheet_id=sheet, request_id='DEMO-T1')
    call('/device/turn/apply', request_id='DEMO-T1')
    call('/device/turn/report', request_id='DEMO-T1')
    back = call('/print', sheet_id=sheet, page_id='A9', request_id='DEMO-L3')
    booklet = call('/booklet', lot_id='DEMO-LOT', sheet_ids=[sheet])
    sources = [page['impression_id'] for page in booklet['pages']]
    expected_sources = [left['impression_id'], done['impression_id'], back['impression_id']]
    paper = rig.dispatch('POST', '/fixture/paper', {'sheet_id': sheet})[1]['marks']
    actual = [['Q7', 'L', 'front:0'], ['P2', 'R', 'front:1'], ['A9', 'R', 'back:0']]
    got = [[page['page_id'], page['physical_cell'], page['paper_cell']] for page in booklet['pages']]
    if (got != actual or sources != expected_sources
            or sorted(mark['page_id'] for mark in paper) != ['P2', 'Q7']):
        raise RuntimeError('legacy demo business assertions failed')
    print('POINTWISE_SCENARIO ' + pack({
        'case_id': 'legacy-demo', 'input': {'sheet_id': sheet, 'clamp_id': clamp},
        'expected': actual, 'actual': got,
        'downstream_expected': expected_sources, 'downstream_actual': sources,
        'code_paths': ['feed/legacy.py', 'feed/legacy_rig.py', 'finish/booklets.py'],
        'oracle': '旧压机只印正面两格 L/R；册页按 Q7、P2、A9 引用各自实印号，纸面只留两次旧机压印。',
    }))
    print(pack({'paper': paper, 'receipts': [left, done],
                'booklet_pages': [{'page_id': page['page_id'], 'impression_id': page['impression_id']}
                                  for page in booklet['pages']]}))


def _run_demo():
    with TemporaryDirectory(prefix='printroom-demo-') as folder:
        store = initialize_store(Path(folder) / 'demo.sqlite')
        load_demo(store)
        with serve(store) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            base = f'http://127.0.0.1:{server.server_port}'

            def call(path, **data):
                body = pack(data).encode('utf-8') if data else None
                request = Request(base + path, body, headers={'Content-Type': 'application/json'})
                with urlopen(request, timeout=10) as response:
                    return json.load(response)

            try:
                sheet = 'DEMO-S1'
                impressions = [call('/print', sheet_id=sheet, page_id=page, request_id=f'DEMO-I{index}')
                               for index, page in enumerate(('Q7', 'P2'), 1)]
                waiting = call('/turn', sheet_id=sheet, request_id='DEMO-T1')
                call('/device/turn/apply', request_id='DEMO-T1')
                turned = call('/device/turn/report', request_id='DEMO-T1')
                impressions.append(call('/print', sheet_id=sheet, page_id='A9', request_id='DEMO-I3'))
                booklet = call('/booklet', lot_id='DEMO-LOT', sheet_ids=[sheet])
                original = call('/booklet/' + booklet['booklet_id'])
                handover = call('/handover', shift_id='DEMO-SHIFT', lot_ids=['DEMO-LOT'])
                actual = [[item['page_id'], item['physical_cell']] for item in impressions]
                expected = [['Q7', 'L'], ['P2', 'R'], ['A9', 'R']]
                expected_pages = ['Q7', 'P2', 'A9']
                actual_pages = [item['page_id'] for item in original['pages']]
                if (actual != expected or waiting['status'] != 'pending' or turned['orientation'] != 'back'
                        or actual_pages != expected_pages or original != booklet
                        or handover['lots'][0]['booklet_ids'] != [booklet['booklet_id']]
                        or handover['lots'][0]['unfinished_sheets'] != [
                            {'sheet_id': 'DEMO-S2', 'missing_pages': expected_pages}]):
                    raise RuntimeError('demo business assertions failed')
                print('POINTWISE_SCENARIO ' + pack({
                    'case_id': 'v3', 'input': {'sheet_id': sheet, 'paper_type': 'duplex', 'pages': expected_pages},
                    'expected': expected, 'actual': actual,
                    'downstream_expected': expected_pages, 'downstream_actual': actual_pages,
                    'code_paths': ['feed/transport.py', 'press/merges.py', 'finish/booklets.py'],
                    'oracle': '按纸型手算：首面依次 L/R，翻面后反面第 0 格为 R。册序沿教师页序。',
                }))
                print(pack({'turn': turned, 'booklet': booklet, 'handover': handover}))
            finally:
                server.shutdown()
                worker.join()


def main():
    parser = argparse.ArgumentParser(description='社区易读讲义印房')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('demo')
    seed = commands.add_parser('seed')
    seed.add_argument('--db', required=True)
    http = commands.add_parser('serve')
    http.add_argument('--db', required=True)
    http.add_argument('--port', type=int, default=8765)
    http.add_argument('--rig-db', default=os.environ.get('PRINTROOM_LEGACY_RIG_DB'))
    http.add_argument('--rig-url', default=os.environ.get('PRINTROOM_LEGACY_WIRE_URL'))
    args = parser.parse_args()
    if args.command == 'demo':
        _run_demo()
        _run_legacy_demo_standalone()
    elif args.command == 'seed':
        print(pack(load_demo(initialize_store(args.db))))
    else:
        store = initialize_store(args.db, legacy_db=args.rig_db, legacy_wire=args.rig_url)
        with serve(store, args.port) as server:
            print(f'http://127.0.0.1:{server.server_port}', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                return


if __name__ == '__main__':
    main()
