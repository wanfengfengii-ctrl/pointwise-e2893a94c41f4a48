from dataclasses import dataclass
import json

from feed.sheets import register_sheets
from layout.proofs import read_confirmed_proof
from press.impressions import list_impressions
from shift.store import Problem, key, pack


@dataclass(frozen=True)
class ReworkOrder:
    original_sheet_id: str
    lot_id: str
    proof_id: str
    missing_pages: tuple[str, ...]
    replacement_sheet_id: str | None


def _from_row(row):
    if row is None:
        return None
    return ReworkOrder(row['original_sheet_id'], row['lot_id'], row['proof_id'],
                       tuple(json.loads(row['missing_pages'])), row['replacement_sheet_id'])


def read_rework(db, original_sheet_id):
    return _from_row(db.execute('SELECT * FROM rework WHERE original_sheet_id = ?', (original_sheet_id,)).fetchone())


def record_rework(db, lot, original_sheet_id, usable_sheet_ids):
    proof = read_confirmed_proof(db, lot.proof_id)
    present = {item.page_id for sheet_id in usable_sheet_ids for item in list_impressions(db, sheet_id)}
    missing = tuple(page_id for page_id in proof.pages if page_id not in present)
    if not missing:
        return None
    db.execute('INSERT INTO rework VALUES (?, ?, ?, ?, NULL)',
               (original_sheet_id, lot.lot_id, lot.proof_id, pack(missing)))
    return read_rework(db, original_sheet_id)


def assign_replacement(db, original_sheet_id, replacement_sheet_id):
    key(replacement_sheet_id, 'replacement_sheet_id')
    order = read_rework(db, original_sheet_id)
    if order is None:
        raise Problem('not_found', entity='rework', identifier=original_sheet_id)
    if order.replacement_sheet_id is not None:
        if order.replacement_sheet_id != replacement_sheet_id:
            raise Problem('replacement_already_assigned', original_sheet_id=original_sheet_id)
        return order
    register_sheets(db, order.lot_id, order.proof_id, (replacement_sheet_id,))
    db.execute('UPDATE rework SET replacement_sheet_id = ? WHERE original_sheet_id = ?',
               (replacement_sheet_id, original_sheet_id))
    return read_rework(db, original_sheet_id)


def list_open_rework(db, lot_id):
    rows = db.execute('''SELECT r.* FROM rework AS r
        LEFT JOIN spoilage AS s ON s.sheet_id = r.replacement_sheet_id
        WHERE r.lot_id = ? AND s.sheet_id IS NULL ORDER BY r.original_sheet_id''', (lot_id,))
    orders = []
    for row in rows:
        order = _from_row(row)
        if order.replacement_sheet_id is None:
            orders.append(order)
            continue
        printed = {item.page_id for item in list_impressions(db, order.replacement_sheet_id)}
        remaining = tuple(page for page in order.missing_pages if page not in printed)
        if remaining:
            orders.append(ReworkOrder(order.original_sheet_id, order.lot_id, order.proof_id,
                                      remaining, order.replacement_sheet_id))
    return tuple(orders)
