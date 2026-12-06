from dataclasses import dataclass

from feed.sheets import read_sheet
from shift.rework import ReworkOrder, read_rework, record_rework
from shift.store import Problem
from shift.worklots import list_lot_sheets, read_lot


@dataclass(frozen=True)
class Spoilage:
    lot_id: str
    sheet_id: str
    reason: str
    rework: ReworkOrder | None


def is_sheet_spoiled(db, sheet_id):
    return db.execute('SELECT 1 FROM spoilage WHERE sheet_id = ?', (sheet_id,)).fetchone() is not None


def spoil_sheet(db, lot_id, sheet_id, reason, *, is_issued):
    if not isinstance(reason, str) or not reason.strip():
        raise Problem('invalid_input', field='reason')
    lot = read_lot(db, lot_id)
    sheet = read_sheet(db, sheet_id)
    if sheet.lot_id != lot_id:
        raise Problem('sheet_lot_mismatch', sheet_id=sheet_id, lot_id=lot_id)
    if is_issued(sheet_id):
        raise Problem('sheet_already_issued', sheet_id=sheet_id)
    existing = db.execute('SELECT reason FROM spoilage WHERE sheet_id = ?', (sheet_id,)).fetchone()
    if existing is not None:
        if existing['reason'] != reason:
            raise Problem('spoilage_conflict', sheet_id=sheet_id)
        return Spoilage(lot_id, sheet_id, reason, read_rework(db, sheet_id))
    db.execute('INSERT INTO spoilage VALUES (?, ?, ?)', (sheet_id, lot_id, reason))
    usable = tuple(item.sheet_id for item in list_lot_sheets(db, lot_id)
                   if not is_sheet_spoiled(db, item.sheet_id) and not is_issued(item.sheet_id))
    order = record_rework(db, lot, sheet_id, usable)
    return Spoilage(lot_id, sheet_id, reason, order)
