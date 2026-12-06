from dataclasses import dataclass

from shift.store import Problem


@dataclass(frozen=True)
class PrintRequest:
    request_id: str
    sheet_id: str
    page_id: str
    impression_id: int | None
    last_decision: str


def read_print_request(db, request_id):
    row = db.execute('SELECT * FROM print_requests WHERE request_id = ?', (request_id,)).fetchone()
    return None if row is None else PrintRequest(**dict(row))


def bind_print_request(db, request_id, sheet_id, page_id):
    existing = read_print_request(db, request_id)
    if existing is not None:
        if (existing.sheet_id, existing.page_id) != (sheet_id, page_id):
            raise Problem('print_request_mismatch', request_id=request_id)
        return existing
    db.execute('INSERT INTO print_requests (request_id, sheet_id, page_id) VALUES (?, ?, ?)',
               (request_id, sheet_id, page_id))
    return PrintRequest(request_id, sheet_id, page_id, None, 'pending')


def save_print_result(db, request, impression):
    cursor = db.execute('''UPDATE print_requests SET impression_id = ?, last_decision = 'printed'
                           WHERE request_id = ? AND impression_id IS NULL''',
                        (impression.impression_id, request.request_id))
    if cursor.rowcount != 1:
        raise RuntimeError('impression request was already settled')


def save_waiting_decision(db, request_id, decision):
    db.execute('UPDATE print_requests SET last_decision = ? WHERE request_id = ? AND impression_id IS NULL',
               (decision, request_id))
