from dataclasses import asdict, dataclass
import json

from feed.orientation import Orientation
from finish.collation import CollatedPage, collate_pages
from finish.inspection import inspect_sheets
from shift.store import Problem, pack, require_row


@dataclass(frozen=True)
class IssuedBooklet:
    booklet_id: str
    lot_id: str
    proof_id: str
    sheet_ids: tuple[str, ...]
    pages: tuple[CollatedPage, ...]


def is_sheet_issued(db, sheet_id):
    return db.execute('SELECT 1 FROM issued_sheets WHERE sheet_id = ?', (sheet_id,)).fetchone() is not None


def issue_booklet(db, lot_id, sheet_ids):
    inspection = inspect_sheets(db, lot_id, sheet_ids)
    for sheet_id in inspection.sheet_ids:
        if is_sheet_issued(db, sheet_id):
            raise Problem('sheet_already_issued', sheet_id=sheet_id)
    pages = collate_pages(inspection.proof, inspection.impressions)
    cursor = db.execute('INSERT INTO booklets (lot_id, proof_id, sheet_ids, pages) VALUES (?, ?, ?, ?)',
                        (lot_id, inspection.proof.proof_id, pack(inspection.sheet_ids),
                         pack([asdict(page) for page in pages])))
    booklet_id = cursor.lastrowid
    db.executemany('INSERT INTO issued_sheets VALUES (?, ?)',
                   ((sheet_id, booklet_id) for sheet_id in inspection.sheet_ids))
    return IssuedBooklet(str(booklet_id), lot_id, inspection.proof.proof_id, inspection.sheet_ids, pages)


def _from_row(row):
    pages = tuple(CollatedPage(**{**page, 'orientation': Orientation(page['orientation'])})
                  for page in json.loads(row['pages']))
    return IssuedBooklet(str(row['booklet_id']), row['lot_id'], row['proof_id'],
                         tuple(json.loads(row['sheet_ids'])), pages)


def read_issued_snapshot(db, booklet_id):
    if not isinstance(booklet_id, str) or len(booklet_id) > 19 or not booklet_id.isascii() or not booklet_id.isdigit():
        raise Problem('not_found', entity='booklet', identifier=booklet_id)
    row = require_row(db.execute('SELECT * FROM booklets WHERE CAST(booklet_id AS TEXT) = ?', (booklet_id,)),
                      'booklet', booklet_id)
    return _from_row(row)


def list_issued_booklets(db, lot_id):
    rows = db.execute('SELECT * FROM booklets WHERE lot_id = ? ORDER BY booklet_id', (lot_id,))
    return tuple(_from_row(row) for row in rows)
