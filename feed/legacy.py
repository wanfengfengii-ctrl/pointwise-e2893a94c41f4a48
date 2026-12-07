"""Old press: one clamp, unnumbered strokes, and proof-printing requests.

The device learns only what the paper itself can show: a sheet, its clamp, a
front cell and a page. It never answers a print-request number or a clamp
number, and a paper reading never names a request. This module is the only
place that remembers which request put a leg on the wire, and it credits ink
only when a reading agrees with the request's sheet, clamp and planned cell.
"""
from dataclasses import asdict

from feed.legacy_rig import LegacyRig
from feed.orientation import Orientation, resolve_paper_cell
from feed.sheets import read_sheet
from feed.transport import require_available_sheet
from feed.wire import Wire
from layout.papertypes import get_paper_type
from layout.proofs import read_confirmed_proof
from press.impressions import record_impression
from press.placement import Placement
from shift.store import Problem, key


LANDING = {'front:0': 'L', 'front:1': 'R'}

# Dispatch outcomes.  None: no leg ever went on the wire.
# held: the rig parks the instruction for a later delivery; it can still print.
# lost: the wire broke after the rig accepted it, or the answer vanished.
# engaged: the press has taken the stroke in.
# refused: the receiving service rejected the leg outright.
# discarded: the line was unlinked, so nothing was parked and nothing can print.
SAFE_TO_REDO = (None, 'refused', 'discarded')
MAY_STILL_PRINT = ('held', 'lost', 'engaged')


def build_rig(store):
    if store.legacy_wire is not None:
        return Wire(store.legacy_wire)
    if store.legacy_db is not None:
        return _DirectRig(store.legacy_db)
    return None


class _DirectRig:
    def __init__(self, path):
        self.rig = LegacyRig(path)

    def dispatch(self, method, path, data=None):
        return self.rig.dispatch(method, path, data)


def _safe(rig, method, path, data=None):
    try:
        return rig.dispatch(method, path, data)
    except (OSError, ValueError):
        return 503, {'error': 'unreachable'}


def _state(rig):
    code, body = _safe(rig, 'GET', '/state')
    if code == 200 and isinstance(body, dict) and 'mount' in body and 'busy' in body:
        return body
    return None


def _scan(rig, cell):
    code, body = _safe(rig, 'POST', '/scan', {'cell': cell})
    if code == 200 and isinstance(body, dict) and 'read_id' in body:
        return body
    return None


# --- stored requests ----------------------------------------------------

def _row(db, request_id):
    row = db.execute('SELECT * FROM legacy_press WHERE request_id = ?', (request_id,)).fetchone()
    if row is None:
        raise Problem('not_found', entity='print', identifier=request_id)
    return row


def _fresh(store, request_id):
    with store.business() as db:
        return _row(db, request_id)


def _impression(db, impression_id):
    from press.impressions import read_impression
    return read_impression(db, impression_id)


def _pending(row, reason):
    return {'status': 'pending', 'request_id': row['request_id'], 'sheet_id': row['sheet_id'],
            'page_id': row['page_id'], 'clamp_id': row['clamp_id'], 'reason': reason}


def _printed(db, row):
    if row['impression_id'] is None:
        raise RuntimeError('request has no confirmed impression')
    return {'status': 'printed', 'request_id': row['request_id'], 'sheet_id': row['sheet_id'],
            'page_id': row['page_id'], 'clamp_id': row['clamp_id'], 'read_id': row['read_id'],
            **asdict(_impression(db, row['impression_id']))}


def _released(row):
    return {'status': 'released', 'request_id': row['request_id'], 'sheet_id': row['sheet_id'],
            'clamp_id': row['clamp_id']}


def _mounted(db, sheet_id):
    row = db.execute('SELECT clamp_id FROM legacy_mounts WHERE sheet_id = ?', (sheet_id,)).fetchone()
    return None if row is None else row['clamp_id']


def _set(store, request_id, outcome):
    with store.business(write=True) as db:
        db.execute('UPDATE legacy_press SET dispatch_state = ? WHERE request_id = ?',
                   (outcome, request_id))


# --- mount --------------------------------------------------------------

def mount(store, sheet_id):
    key(sheet_id, 'sheet_id')
    with store.business(write=True) as db:
        sheet = require_available_sheet(db, sheet_id)
        proof = read_confirmed_proof(db, sheet.proof_id)
        if proof.paper_type != 'duplex':
            raise Problem('legacy_duplex_only', proof_id=proof.proof_id)
        _require_front(db, sheet)
        held = _mounted(db, sheet_id)
        if held is not None:
            return {'status': 'mounted', 'sheet_id': sheet_id, 'clamp_id': held}
        other = db.execute('SELECT sheet_id FROM legacy_mounts LIMIT 1').fetchone()
        if other is not None:
            raise Problem('clamp_busy', sheet_id=other['sheet_id'])
    rig = build_rig(store)
    if rig is None:
        return _pending_mount(sheet_id, 'device_unavailable')
    device = _state(rig)
    if device is None:
        return _pending_mount(sheet_id, 'device_unavailable')
    held = device['mount']
    if held is not None and held['sheet_id'] == sheet_id:
        with store.business(write=True) as db:
            db.execute('INSERT OR IGNORE INTO legacy_mounts VALUES (?, ?)', (held['clamp_id'], sheet_id))
        return {'status': 'mounted', 'sheet_id': sheet_id, 'clamp_id': held['clamp_id']}
    if held is not None:
        raise Problem('clamp_busy', sheet_id=held['sheet_id'])
    code, body = _safe(rig, 'POST', '/mount', {'sheet_id': sheet_id})
    if code != 200 or not isinstance(body, dict) or 'clamp_id' not in body:
        if code >= 500 or code == 0:
            return _pending_mount(sheet_id, 'device_unavailable')
        raise Problem('clamp_busy', code=code)
    with store.business(write=True) as db:
        db.execute('INSERT OR IGNORE INTO legacy_mounts VALUES (?, ?)', (body['clamp_id'], sheet_id))
    return {'status': 'mounted', 'sheet_id': sheet_id, 'clamp_id': body['clamp_id']}


def _pending_mount(sheet_id, reason):
    return {'status': 'pending', 'sheet_id': sheet_id, 'reason': reason}


def _require_front(db, sheet):
    if sheet.orientation is not Orientation.FRONT:
        raise Problem('sheet_not_front', sheet_id=sheet.sheet_id)
    if db.execute('SELECT 1 FROM turns WHERE sheet_id = ? AND event_id IS NULL', (sheet.sheet_id,)).fetchone():
        raise Problem('sheet_turn_pending', sheet_id=sheet.sheet_id)


# --- print --------------------------------------------------------------

def _planned_cell(proof, page_id):
    if proof.paper_type != 'duplex':
        raise Problem('legacy_duplex_only', proof_id=proof.proof_id)
    for cell in proof.cells:
        if cell.page_id == page_id and cell.side == 'front':
            return cell.paper_cell
    raise Problem('no_legal_cell', page_id=page_id)


def print_on_clamp(store, sheet_id, page_id, request_id, clamp_id):
    key(request_id, 'request_id')
    key(page_id, 'page_id')
    key(clamp_id, 'clamp_id')
    with store.business(write=True) as db:
        if db.execute('SELECT 1 FROM print_requests WHERE request_id = ?', (request_id,)).fetchone():
            raise Problem('print_request_mismatch', request_id=request_id)
        existing = db.execute('SELECT * FROM legacy_press WHERE request_id = ?', (request_id,)).fetchone()
        if existing is not None:
            if (existing['sheet_id'], existing['page_id'], existing['clamp_id']) != (sheet_id, page_id, clamp_id):
                raise Problem('print_request_mismatch', request_id=request_id)
            if existing['impression_id'] is not None:
                return _printed(db, existing)
            if existing['released'] and existing['status'] != 'clear':
                raise Problem('request_released', request_id=request_id)
        sheet = require_available_sheet(db, sheet_id)
        _require_front(db, sheet)
        proof = read_confirmed_proof(db, sheet.proof_id)
        cell = _planned_cell(proof, page_id)
        if _mounted(db, sheet_id) != clamp_id:
            raise Problem('clamp_mismatch', sheet_id=sheet_id, clamp_id=clamp_id)
        if db.execute('SELECT 1 FROM impressions WHERE sheet_id = ? AND paper_cell = ?',
                      (sheet_id, cell)).fetchone():
            raise Problem('no_legal_cell', page_id=page_id, reason='occupied')
        if existing is None:
            blocked = db.execute('''SELECT request_id FROM legacy_press WHERE clamp_id = ?
                AND request_id != ? AND status = 'pending' LIMIT 1''', (clamp_id, request_id)).fetchone()
            db.execute('''INSERT INTO legacy_press
                (request_id, sheet_id, page_id, clamp_id, cell, status, decision)
                VALUES (?, ?, ?, ?, ?, 'pending', 'pending')''',
                       (request_id, sheet_id, page_id, clamp_id, cell))
            existing = _row(db, request_id)
            if blocked:
                return _pending(existing, 'clamp_pending')
    return _dispatch(store, existing)


def _dispatch(store, row):
    rig = build_rig(store)
    device = _state(rig) if rig is not None else None
    if device is None:
        return _pending(row, 'device_unavailable')
    if device['busy']:
        return _pending(row, 'press_busy')
    if device['mount'] is None or (device['mount']['sheet_id'], device['mount']['clamp_id']) != (
            row['sheet_id'], row['clamp_id']):
        raise Problem('clamp_mismatch', sheet_id=row['sheet_id'], clamp_id=row['clamp_id'])
    with store.business() as db:
        blocked = db.execute('''SELECT request_id FROM legacy_press WHERE clamp_id = ?
            AND request_id != ? AND status = 'pending'
            AND dispatch_state IN ('held', 'lost', 'engaged') LIMIT 1''',
                             (row['clamp_id'], row['request_id'])).fetchone()
    if blocked:
        return _pending(row, 'clamp_pending')
    if row['dispatch_state'] not in SAFE_TO_REDO:
        return _verify(store, row)
    # Never double a stroke: a clear reading at the planned cell is the precondition.
    scan = _scan(rig, LANDING[row['cell']])
    if scan is None:
        return _pending(row, 'device_unavailable')
    if scan['page_id'] is not None:
        return _verify(store, row)
    with store.business(write=True) as db:
        db.execute("UPDATE legacy_press SET status = 'pending', dispatch_id = ? WHERE request_id = ?",
                   (f"{row['request_id']}:press", row['request_id']))
        row = _row(db, row['request_id'])
    body = {'request_id': row['request_id'], 'sheet_id': row['sheet_id'], 'page_id': row['page_id'],
            'clamp_id': row['clamp_id'], 'cell': row['cell']}
    code, answer = _safe(rig, 'POST', '/wire', {'path': '/device/legacy/print', 'body': body})
    if code == 200 and isinstance(answer, dict) and answer.get('status') == 'engaged':
        _set(store, row['request_id'], 'engaged')
        return _pending(_fresh(store, row['request_id']), 'awaiting_ink')
    if code == 200 and isinstance(answer, dict) and answer.get('status') == 'ignored':
        return _verify(store, _fresh(store, row['request_id']))
    if code == 202:
        _set(store, row['request_id'], 'held')
        return _pending(_fresh(store, row['request_id']), 'delivery_held')
    if code == 503 and isinstance(answer, dict) and answer.get('error') == 'line_unlinked':
        _set(store, row['request_id'], 'discarded')
        return _pending(_fresh(store, row['request_id']), 'line_unlinked')
    if code == 409:
        _set(store, row['request_id'], 'refused')
        return _pending(_fresh(store, row['request_id']), 'delivery_refused')
    # No usable answer: the instruction may already sit in the device.
    _set(store, row['request_id'], 'lost')
    return _pending(_fresh(store, row['request_id']), 'delivery_unsettled')


# --- verification -------------------------------------------------------

def _verify(store, row):
    """Read the clamp; settle only ink that provably belongs to this request."""
    rig = build_rig(store)
    device = _state(rig) if rig is not None else None
    if device is None:
        return _pending(row, 'device_unavailable')
    if device['busy']:
        return _pending(row, 'press_busy')
    mount = device['mount']
    if mount is None or (mount['sheet_id'], mount['clamp_id']) != (row['sheet_id'], row['clamp_id']):
        raise Problem('clamp_mismatch', sheet_id=row['sheet_id'], clamp_id=row['clamp_id'],
                      reason='reading_would_be_foreign')
    reading = _scan(rig, LANDING[row['cell']])
    if reading is None:
        return _pending(row, 'device_unavailable')
    if (reading['sheet_id'], reading['clamp_id']) != (row['sheet_id'], row['clamp_id']):
        raise Problem('ink_mismatch', request_id=row['request_id'], reason='clamp')
    if reading['page_id'] is None:
        return _pending(row, 'no_ink')
    if reading['page_id'] != row['page_id']:
        raise Problem('ink_mismatch', request_id=row['request_id'], reason='page')
    return _settle(store, row, reading)


def _settle(store, row, reading):
    with store.business(write=True) as db:
        request = _row(db, row['request_id'])
        if request['impression_id'] is not None:
            return _printed(db, request)
        if request['dispatch_state'] not in MAY_STILL_PRINT:
            # Ink can be credited only when this service did put a leg out for it.
            raise Problem('ink_mismatch', request_id=request['request_id'], reason='not_dispatched')
        sheet = read_sheet(db, request['sheet_id'])
        proof = read_confirmed_proof(db, sheet.proof_id)
        planned = next((cell for cell in proof.cells if cell.paper_cell == request['cell']), None)
        if planned is None or planned.page_id != request['page_id']:
            raise Problem('ink_mismatch', request_id=request['request_id'], reason='proof_cell')
        material = resolve_paper_cell(get_paper_type(proof.paper_type), Orientation.FRONT, reading['cell'])
        if (material, reading['page_id']) != (request['cell'], request['page_id']):
            raise Problem('ink_mismatch', request_id=request['request_id'], reason='landing')
        if db.execute('SELECT 1 FROM impressions WHERE sheet_id = ? AND paper_cell = ?',
                      (request['sheet_id'], request['cell'])).fetchone():
            raise Problem('ink_mismatch', request_id=request['request_id'], reason='occupied')
        impression = record_impression(db, sheet, request['page_id'],
                                       Placement(reading['cell'], request['cell']), Orientation.FRONT, None)
        cursor = db.execute('''UPDATE legacy_press SET impression_id = ?, read_id = ?,
            status = 'printed', decision = 'printed'
            WHERE request_id = ? AND impression_id IS NULL''',
                            (impression.impression_id, reading['read_id'], request['request_id']))
        if cursor.rowcount != 1:
            raise RuntimeError('legacy print was already settled')
        return _printed(db, _row(db, request['request_id']))


def reconcile(store, request_id, settle_empty=False):
    key(request_id, 'request_id')
    with store.business() as db:
        row = _row(db, request_id)
        if row['impression_id'] is not None:
            return _printed(db, row)
        if row['released']:
            return _released(row)
    rig = build_rig(store)
    if rig is None:
        return _pending(row, 'device_unavailable')
    result = _verify(store, row)
    if result['status'] == 'printed' or not settle_empty:
        return result
    row = _fresh(store, request_id)
    if row['dispatch_state'] in MAY_STILL_PRINT:
        return _pending(row, 'instruction_may_still_print')
    device = _state(rig)
    if device is None:
        return _pending(row, 'device_unavailable')
    if device['busy']:
        return _pending(row, 'press_busy')
    mount = device['mount']
    if mount is not None and (mount['sheet_id'], mount['clamp_id']) != (row['sheet_id'], row['clamp_id']):
        raise Problem('clamp_mismatch', sheet_id=row['sheet_id'], clamp_id=row['clamp_id'])
    reading = _scan(rig, LANDING[row['cell']])
    if reading is None:
        return _pending(row, 'device_unavailable')
    if reading['page_id'] is not None:
        return _verify(store, row)
    with store.business(write=True) as db:
        db.execute('''UPDATE legacy_press SET status = 'clear', decision = 'clear',
                      dispatch_id = NULL, dispatch_state = NULL, released = 0
                      WHERE request_id = ? AND impression_id IS NULL''', (request_id,))
        row = _row(db, request_id)
    return {'status': 'clear', 'request_id': row['request_id'], 'sheet_id': row['sheet_id'],
            'page_id': row['page_id'], 'clamp_id': row['clamp_id']}


# --- release ------------------------------------------------------------

def release(store, request_id):
    key(request_id, 'request_id')
    with store.business() as db:
        row = _row(db, request_id)
        if row['released']:
            # A repeated release replays the original result, whatever paper is on now.
            return _printed(db, row) if row['impression_id'] is not None else _released(row)
        mounted = _mounted(db, row['sheet_id'])
        if mounted != row['clamp_id']:
            if mounted is None and row['impression_id'] is not None:
                # The clamp was emptied after this request's ink was confirmed;
                # pickup is already done for it.
                return _printed(db, row)
            raise Problem('clamp_mismatch', sheet_id=row['sheet_id'], clamp_id=row['clamp_id'])
    rig = build_rig(store)
    if rig is None:
        return _pending(row, 'device_unavailable')
    device = _state(rig)
    if device is None:
        return _pending(row, 'device_unavailable')
    if device['busy']:
        return _pending(row, 'press_busy')
    mount = device['mount']
    if mount is not None and (mount['sheet_id'], mount['clamp_id']) != (row['sheet_id'], row['clamp_id']):
        raise Problem('clamp_mismatch', sheet_id=row['sheet_id'], clamp_id=row['clamp_id'])
    if row['dispatch_state'] in MAY_STILL_PRINT:
        # A stroke already in the press cannot be released, but ink that has
        # landed is settled first.  A leg merely parked on the line can never
        # reach this paper once the clamp is emptied: the receiver refuses it.
        check = _verify(store, row)
        if check['status'] == 'printed':
            row = _fresh(store, request_id)
        elif row['dispatch_state'] == 'engaged':
            return check if check['reason'] != 'no_ink' else _pending(row, 'press_busy')
    if mount is not None:
        code, body = _safe(rig, 'POST', '/unmount', {})
        if code != 200:
            return _pending(row, 'release_unsettled')
    with store.business(write=True) as db:
        db.execute('DELETE FROM legacy_mounts WHERE sheet_id = ? AND clamp_id = ?',
                   (row['sheet_id'], row['clamp_id']))
        db.execute('''UPDATE legacy_press SET released = 1,
                      status = CASE WHEN impression_id IS NOT NULL THEN 'printed' ELSE 'released' END,
                      decision = CASE WHEN impression_id IS NOT NULL THEN 'printed' ELSE 'released' END
                      WHERE request_id = ?''', (request_id,))
        row = _row(db, request_id)
        if row['impression_id'] is not None:
            return _printed(db, row)
        return _released(row)


# --- device delivery ----------------------------------------------------

_DELIVERY = ('request_id', 'sheet_id', 'page_id', 'clamp_id', 'cell')


def receive(store, leg, body):
    """A leg arriving at the room. The body carries the sheet, clamp and cell
    it claims to belong to; the device itself never names a request."""
    if leg != 'print':
        raise Problem('route_not_found')
    if not isinstance(body, dict) or set(body) != set(_DELIVERY):
        raise Problem('invalid_input', field='body')
    for field in _DELIVERY:
        key(body[field], field)
    if body['cell'] not in LANDING:
        raise Problem('invalid_input', field='cell')
    with store.business(write=True) as db:
        row = db.execute('SELECT * FROM legacy_press WHERE request_id = ?', (body['request_id'],)).fetchone()
        if row is None:
            raise Problem('not_found', entity='print', identifier=body['request_id'])
        if (row['sheet_id'], row['page_id'], row['clamp_id'], row['cell']) != (
                body['sheet_id'], body['page_id'], body['clamp_id'], body['cell']):
            return 409, {'status': 'refused', 'reason': 'request_mismatch'}
        if row['released'] or row['status'] in ('released', 'clear', 'printed'):
            return 409, {'status': 'refused', 'reason': 'request_closed'}
        if row['dispatch_state'] == 'engaged':
            return 200, {'status': 'ignored'}
        if _mounted(db, row['sheet_id']) != row['clamp_id']:
            return 409, {'status': 'refused', 'reason': 'clamp_changed'}
        db.execute("UPDATE legacy_press SET dispatch_state = 'engaged' WHERE request_id = ?",
                   (row['request_id'],))
    rig = build_rig(store)
    if rig is None:
        return 503, {'status': 'refused', 'reason': 'device_unavailable'}
    device = _state(rig)
    if device is None:
        return 503, {'status': 'refused', 'reason': 'device_unavailable'}
    mount = device['mount']
    if mount is None or (mount['sheet_id'], mount['clamp_id']) != (row['sheet_id'], row['clamp_id']):
        return 409, {'status': 'refused', 'reason': 'clamp_changed'}
    if device['busy']:
        return 200, {'status': 'ignored'}
    code, answer = _safe(rig, 'POST', '/engage', {'cell': LANDING[row['cell']], 'page_id': row['page_id']})
    if code != 200:
        return 503, {'status': 'refused', 'reason': 'engage_unsettled'}
    return 200, {'status': 'engaged'}


def lookup(db, request_id):
    """Read a proof-printing status. Reading never drives the press."""
    row = _row(db, request_id)
    if row['impression_id'] is not None:
        return _printed(db, row)
    if row['released']:
        return _released(row)
    return _pending(row, 'unsettled')
