from dataclasses import dataclass

from feed.orientation import Orientation
from shift.store import Problem


@dataclass(frozen=True)
class TurnReceipt:
    request_id: str
    sheet_id: str
    before_orientation: Orientation
    generation: int
    orientation: Orientation | None
    event_id: int | None

    @property
    def pending(self):
        return self.event_id is None


def _as_receipt(row):
    if row is None:
        return None
    orientation = None if row['orientation'] is None else Orientation(row['orientation'])
    return TurnReceipt(row['request_id'], row['sheet_id'], Orientation(row['before_orientation']),
                       row['generation'], orientation, row['event_id'])


def read_turn_receipt(db, request_id):
    return _as_receipt(db.execute('SELECT * FROM turns WHERE request_id = ?', (request_id,)).fetchone())


def active_turn(db, sheet_id):
    return _as_receipt(db.execute('SELECT * FROM turns WHERE sheet_id = ? AND event_id IS NULL',
                                  (sheet_id,)).fetchone())


def bind_turn_request(db, sheet, request_id):
    existing = read_turn_receipt(db, request_id)
    if existing is not None:
        if existing.sheet_id != sheet.sheet_id:
            raise Problem('turn_request_mismatch', request_id=request_id)
        return existing
    pending = active_turn(db, sheet.sheet_id)
    if pending is not None:
        raise Problem('turn_in_progress', request_id=pending.request_id)
    generation = sheet.generation + 1
    db.execute('INSERT INTO turns VALUES (?, ?, ?, ?, NULL, NULL)',
               (request_id, sheet.sheet_id, sheet.orientation, generation))
    return TurnReceipt(request_id, sheet.sheet_id, sheet.orientation, generation, None, None)


def save_turn_result(db, receipt, event):
    if (event.request_id, event.sheet_id, event.before_orientation, event.generation) != (
            receipt.request_id, receipt.sheet_id, receipt.before_orientation, receipt.generation):
        raise Problem('turn_evidence_conflict', request_id=receipt.request_id)
    db.execute('UPDATE turns SET orientation = ?, event_id = ? WHERE request_id = ?',
               (event.orientation, event.event_id, receipt.request_id))
    return read_turn_receipt(db, receipt.request_id)
