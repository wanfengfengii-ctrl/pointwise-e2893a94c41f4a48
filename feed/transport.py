from contextlib import contextmanager
from dataclasses import dataclass

from feed.orientation import Orientation
from feed.receipts import read_turn_receipt
from feed.sheets import read_sheet
from finish.booklets import is_sheet_issued
from shift.spoilage import is_sheet_spoiled
from shift.store import Problem


@dataclass(frozen=True)
class TurnEvent:
    event_id: int
    request_id: str
    sheet_id: str
    generation: int
    before_orientation: Orientation
    orientation: Orientation


def _as_event(row):
    if row is None:
        return None
    return TurnEvent(row['event_id'], row['request_id'], row['sheet_id'], row['generation'],
                     Orientation(row['before_orientation']), Orientation(row['orientation']))


def read_turn_event(device, request_id):
    return _as_event(device.execute('SELECT * FROM turn_events WHERE request_id = ?', (request_id,)).fetchone())


def last_turn_event(device, sheet_id):
    return _as_event(device.execute('''SELECT * FROM turn_events WHERE sheet_id = ?
                                       ORDER BY generation DESC LIMIT 1''', (sheet_id,)).fetchone())


def require_available_sheet(db, sheet_id):
    sheet = read_sheet(db, sheet_id)
    if is_sheet_spoiled(db, sheet_id) or is_sheet_issued(db, sheet_id):
        raise Problem('sheet_unavailable', sheet_id=sheet_id)
    return sheet


@contextmanager
def hold_for_impression(store, sheet_id):
    with store.device(write=True) as device:
        yield last_turn_event(device, sheet_id)


def apply_turn(store, request_id):
    with store.device(write=True) as device:
        existing = read_turn_event(device, request_id)
        if existing is not None:
            return existing
        with store.business(write=True) as db:
            receipt = read_turn_receipt(db, request_id)
            if receipt is None:
                raise Problem('not_found', entity='turn', identifier=request_id)
            sheet = require_available_sheet(db, receipt.sheet_id)
            previous = last_turn_event(device, sheet.sheet_id)
            actual = Orientation.FRONT if previous is None else previous.orientation
            generation = 0 if previous is None else previous.generation
            if (not receipt.pending or receipt.before_orientation != actual
                    or receipt.generation != generation + 1):
                raise Problem('turn_evidence_conflict', request_id=request_id)
            orientation = actual.flipped()
            cursor = device.execute('''INSERT INTO turn_events
                (request_id, sheet_id, generation, before_orientation, orientation)
                VALUES (?, ?, ?, ?, ?)''', (request_id, sheet.sheet_id, receipt.generation, actual, orientation))
            event = TurnEvent(cursor.lastrowid, request_id, sheet.sheet_id, receipt.generation, actual, orientation)
            # Commit the action while paper availability is still protected by the business transaction.
            device.commit()
            return event
