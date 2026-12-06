from dataclasses import asdict, dataclass
import json

from layout.imposition import PlanCell, impose_duplex
from layout.papertypes import get_paper_type
from layout.revisions import read_revision
from shift.store import Problem, key, pack, require_row


@dataclass(frozen=True)
class Proof:
    proof_id: str
    revision_id: str
    paper_type: str
    pages: tuple[str, ...]
    cells: tuple[PlanCell, ...]
    confirmed: bool


def create_proof(db, proof_id, revision_id):
    proof_id = key(proof_id, 'proof_id')
    revision = read_revision(db, revision_id)
    cells = impose_duplex(revision.pages, get_paper_type(revision.paper_type))
    if db.execute('SELECT 1 FROM proofs WHERE proof_id = ?', (proof_id,)).fetchone():
        raise Problem('proof_exists', proof_id=proof_id)
    db.execute('INSERT INTO proofs VALUES (?, ?, ?, 0)',
               (proof_id, revision_id, pack([asdict(cell) for cell in cells])))
    return Proof(proof_id, revision_id, revision.paper_type, revision.pages, cells, False)


def read_proof(db, proof_id):
    row = require_row(db.execute('SELECT * FROM proofs WHERE proof_id = ?', (proof_id,)), 'proof', proof_id)
    revision = read_revision(db, row['revision_id'])
    cells = tuple(PlanCell(**cell) for cell in json.loads(row['cells']))
    return Proof(proof_id, revision.revision_id, revision.paper_type, revision.pages, cells, bool(row['confirmed']))


def confirm_proof(db, proof_id):
    proof = read_proof(db, proof_id)
    if not proof.confirmed:
        db.execute('UPDATE proofs SET confirmed = 1 WHERE proof_id = ?', (proof_id,))
    return read_proof(db, proof_id)


def read_confirmed_proof(db, proof_id):
    proof = read_proof(db, proof_id)
    if not proof.confirmed:
        raise Problem('unconfirmed_proof', proof_id=proof_id)
    return proof
