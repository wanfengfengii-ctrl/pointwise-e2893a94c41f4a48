from dataclasses import asdict, dataclass
import json

from finish.booklets import is_sheet_issued, list_issued_booklets
from layout.proofs import read_confirmed_proof
from press.impressions import list_impressions
from shift.rework import list_open_rework
from shift.spoilage import is_sheet_spoiled
from shift.store import Problem, keys, pack
from shift.worklots import list_lot_sheets, read_lot


@dataclass(frozen=True)
class Handover:
    shift_id: str
    lot_ids: tuple[str, ...]
    lots: tuple[dict, ...]


def _read_optional(db, shift_id):
    row = db.execute('SELECT * FROM handovers WHERE shift_id = ?', (shift_id,)).fetchone()
    if row is None:
        return None
    return Handover(shift_id, tuple(json.loads(row['lot_ids'])), tuple(json.loads(row['lots'])))


def read_handover(db, shift_id):
    result = _read_optional(db, shift_id)
    if result is None:
        raise Problem('not_found', entity='handover', identifier=shift_id)
    return result


def _lot_actuals(db, lot_id):
    lot = read_lot(db, lot_id)
    proof = read_confirmed_proof(db, lot.proof_id)
    unfinished = []
    for sheet in list_lot_sheets(db, lot_id):
        if is_sheet_issued(db, sheet.sheet_id) or is_sheet_spoiled(db, sheet.sheet_id):
            continue
        printed = {item.page_id for item in list_impressions(db, sheet.sheet_id)}
        missing = [page for page in proof.pages if page not in printed]
        if missing:
            unfinished.append({'sheet_id': sheet.sheet_id, 'missing_pages': missing})
    return {'lot_id': lot_id, 'proof_id': proof.proof_id,
            'booklet_ids': [booklet.booklet_id for booklet in list_issued_booklets(db, lot_id)],
            'unfinished_sheets': unfinished,
            'rework': [asdict(order) for order in list_open_rework(db, lot_id)]}


def freeze_handover(db, shift_id, lot_ids):
    lot_ids = keys(lot_ids, 'lot_ids')
    existing = _read_optional(db, shift_id)
    if existing is not None:
        if existing.lot_ids != lot_ids:
            raise Problem('handover_conflict', shift_id=shift_id)
        return existing
    actuals = tuple(_lot_actuals(db, lot_id) for lot_id in lot_ids)
    db.execute('INSERT INTO handovers VALUES (?, ?, ?)', (shift_id, pack(lot_ids), pack(actuals)))
    return read_handover(db, shift_id)
