from dataclasses import dataclass

from feed.orientation import Orientation
from shift.store import require_row


@dataclass(frozen=True)
class Impression:
    impression_id: int
    sheet_id: str
    proof_id: str
    page_id: str
    paper_cell: str
    physical_cell: str
    orientation: Orientation
    turn_event_id: int | None


def _from_row(row):
    return Impression(row['impression_id'], row['sheet_id'], row['proof_id'], row['page_id'],
                      row['paper_cell'], row['physical_cell'], Orientation(row['orientation']), row['turn_event_id'])


def read_impression(db, impression_id):
    row = require_row(db.execute('SELECT * FROM impressions WHERE impression_id = ?', (impression_id,)),
                      'impression', impression_id)
    return _from_row(row)


def record_impression(db, sheet, page_id, placement, orientation, turn_event_id):
    cursor = db.execute('''INSERT INTO impressions
        (sheet_id, proof_id, page_id, paper_cell, physical_cell, orientation, turn_event_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)''', (sheet.sheet_id, sheet.proof_id, page_id, placement.paper_cell,
                                       placement.physical_cell, orientation, turn_event_id))
    return read_impression(db, cursor.lastrowid)


def list_impressions(db, sheet_id):
    rows = db.execute('SELECT * FROM impressions WHERE sheet_id = ? ORDER BY impression_id', (sheet_id,))
    return tuple(_from_row(row) for row in rows)
