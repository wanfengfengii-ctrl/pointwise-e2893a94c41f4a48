from dataclasses import dataclass

from feed.orientation import Orientation
from shift.store import Problem, keys, require_row


@dataclass(frozen=True)
class Sheet:
    sheet_id: str
    lot_id: str
    proof_id: str
    orientation: Orientation
    generation: int


def sheet_from_row(row):
    return Sheet(row['sheet_id'], row['lot_id'], row['proof_id'],
                 Orientation(row['orientation']), row['generation'])


def register_sheets(db, lot_id, proof_id, sheet_ids):
    result = []
    for sheet_id in keys(sheet_ids, 'sheet_ids'):
        if db.execute('SELECT 1 FROM sheets WHERE sheet_id = ?', (sheet_id,)).fetchone():
            raise Problem('sheet_exists', sheet_id=sheet_id)
        db.execute('INSERT INTO sheets VALUES (?, ?, ?, ?, 0)',
                   (sheet_id, lot_id, proof_id, Orientation.FRONT))
        result.append(Sheet(sheet_id, lot_id, proof_id, Orientation.FRONT, 0))
    return tuple(result)


def read_sheet(db, sheet_id):
    row = require_row(db.execute('SELECT * FROM sheets WHERE sheet_id = ?', (sheet_id,)), 'sheet', sheet_id)
    return sheet_from_row(row)
