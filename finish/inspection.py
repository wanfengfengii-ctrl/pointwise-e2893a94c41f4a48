from dataclasses import dataclass

from feed.orientation import resolve_paper_cell
from feed.sheets import read_sheet
from layout.papertypes import get_paper_type
from layout.proofs import Proof, read_confirmed_proof
from press.impressions import Impression, list_impressions
from shift.spoilage import is_sheet_spoiled
from shift.store import Problem, keys
from shift.worklots import read_lot


@dataclass(frozen=True)
class Inspection:
    lot_id: str
    proof: Proof
    sheet_ids: tuple[str, ...]
    impressions: tuple[Impression, ...]


def inspect_sheets(db, lot_id, sheet_ids):
    lot = read_lot(db, lot_id)
    proof = read_confirmed_proof(db, lot.proof_id)
    sheet_ids = keys(sheet_ids, 'sheet_ids')
    stock = get_paper_type(proof.paper_type)
    planned = {cell.paper_cell: cell.page_id for cell in proof.cells}
    actual = []
    for sheet_id in sheet_ids:
        sheet = read_sheet(db, sheet_id)
        if (sheet.lot_id, sheet.proof_id) != (lot_id, proof.proof_id):
            raise Problem('sheet_lot_mismatch', sheet_id=sheet_id, lot_id=lot_id)
        if is_sheet_spoiled(db, sheet_id):
            raise Problem('sheet_spoiled', sheet_id=sheet_id)
        for item in list_impressions(db, sheet_id):
            material = resolve_paper_cell(stock, item.orientation, item.physical_cell)
            if (item.proof_id != proof.proof_id or material != item.paper_cell
                    or planned.get(item.paper_cell) != item.page_id):
                raise Problem('inconsistent_impression', impression_id=item.impression_id)
            actual.append(item)
    return Inspection(lot_id, proof, sheet_ids, tuple(actual))
