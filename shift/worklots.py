from dataclasses import dataclass

from feed.sheets import register_sheets, sheet_from_row
from layout.proofs import read_confirmed_proof
from shift.store import Problem, key, keys, require_row


@dataclass(frozen=True)
class WorkLot:
    lot_id: str
    proof_id: str


def start_lot(db, lot_id, proof_id, sheet_ids):
    key(lot_id, 'lot_id')
    sheet_ids = keys(sheet_ids, 'sheet_ids')
    read_confirmed_proof(db, proof_id)
    if db.execute('SELECT 1 FROM lots WHERE lot_id = ?', (lot_id,)).fetchone():
        raise Problem('lot_exists', lot_id=lot_id)
    db.execute('INSERT INTO lots VALUES (?, ?)', (lot_id, proof_id))
    register_sheets(db, lot_id, proof_id, sheet_ids)
    return WorkLot(lot_id, proof_id)


def read_lot(db, lot_id):
    row = require_row(db.execute('SELECT * FROM lots WHERE lot_id = ?', (lot_id,)), 'lot', lot_id)
    return WorkLot(row['lot_id'], row['proof_id'])


def list_lot_sheets(db, lot_id):
    read_lot(db, lot_id)
    rows = db.execute('SELECT * FROM sheets WHERE lot_id = ? ORDER BY sheet_id', (lot_id,))
    return tuple(sheet_from_row(row) for row in rows)
