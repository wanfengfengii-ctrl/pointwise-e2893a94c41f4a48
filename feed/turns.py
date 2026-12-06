from feed.receipts import active_turn, bind_turn_request, read_turn_receipt, save_turn_result
from feed.sheets import read_sheet
from feed.transport import read_turn_event, require_available_sheet
from shift.store import Problem, key


def lookup_turn(db, request_id):
    receipt = read_turn_receipt(db, request_id)
    if receipt is None:
        raise Problem('not_found', entity='turn', identifier=request_id)
    return receipt


def request_turn(db, sheet_id, request_id):
    key(request_id, 'request_id')
    existing = read_turn_receipt(db, request_id)
    if existing is not None:
        if existing.sheet_id != sheet_id:
            raise Problem('turn_request_mismatch', request_id=request_id)
        return existing
    return bind_turn_request(db, require_available_sheet(db, sheet_id), request_id)


def settle_turn(store, request_id):
    with store.device() as device:
        event = read_turn_event(device, request_id)
    with store.business(write=True) as db:
        receipt = lookup_turn(db, request_id)
        if not receipt.pending or event is None:
            return receipt
        sheet = read_sheet(db, receipt.sheet_id)
        if sheet.generation + 1 != receipt.generation or sheet.orientation != receipt.before_orientation:
            raise Problem('turn_evidence_conflict', request_id=request_id)
        result = save_turn_result(db, receipt, event)
        db.execute('UPDATE sheets SET orientation = ?, generation = ? WHERE sheet_id = ?',
                   (result.orientation, result.generation, sheet.sheet_id))
        return result


def possible_orientations(db, sheet_id):
    sheet = read_sheet(db, sheet_id)
    pending = active_turn(db, sheet_id)
    if pending is None:
        return (sheet.orientation,)
    return (pending.before_orientation, pending.before_orientation.flipped())


def read_confirmed_orientation(db, sheet_id):
    candidates = possible_orientations(db, sheet_id)
    return candidates[0] if len(candidates) == 1 else None
