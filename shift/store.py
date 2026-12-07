from contextlib import contextmanager
from pathlib import Path
import json
import sqlite3


class Problem(Exception):
    def __init__(self, code, **details):
        super().__init__(code)
        self.code = code
        self.details = details

    def response(self):
        return {'status': 'rejected', 'code': self.code, **self.details}


def key(value, field):
    if (not isinstance(value, str) or not value.strip() or '/' in value
            or any(ord(char) < 32 for char in value)):
        raise Problem('invalid_input', field=field)
    return value


def keys(values, field):
    if not isinstance(values, (list, tuple)) or not values:
        raise Problem('invalid_input', field=field)
    result = tuple(key(value, field) for value in values)
    if len(set(result)) != len(result):
        raise Problem('invalid_input', field=field, reason='duplicate')
    return result


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def require_row(cursor, entity, identifier):
    row = cursor.fetchone()
    if row is None:
        raise Problem('not_found', entity=entity, identifier=identifier)
    return row


class Store:
    def __init__(self, path, *, legacy_db=None, legacy_wire=None):
        self.path = Path(path)
        self.device_path = self.path.with_name(self.path.name + '.feed')
        self.legacy_db = legacy_db
        self.legacy_wire = legacy_wire

    @contextmanager
    def _transaction(self, path, write):
        db = sqlite3.connect(path, timeout=10, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys = ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def business(self, write=False):
        return self._transaction(self.path, write)

    def device(self, write=False):
        return self._transaction(self.device_path, write)


BUSINESS_SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS manuscripts (
        revision_id TEXT PRIMARY KEY, parent_id TEXT REFERENCES manuscripts,
        paper_type TEXT NOT NULL, pages TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS proofs (
        proof_id TEXT PRIMARY KEY, revision_id TEXT NOT NULL REFERENCES manuscripts,
        cells TEXT NOT NULL, confirmed INTEGER NOT NULL CHECK(confirmed IN (0,1)))''',
    '''CREATE TABLE IF NOT EXISTS lots (
        lot_id TEXT PRIMARY KEY, proof_id TEXT NOT NULL REFERENCES proofs)''',
    '''CREATE TABLE IF NOT EXISTS sheets (
        sheet_id TEXT PRIMARY KEY, lot_id TEXT NOT NULL REFERENCES lots,
        proof_id TEXT NOT NULL REFERENCES proofs, orientation TEXT NOT NULL,
        generation INTEGER NOT NULL DEFAULT 0)''',
    'CREATE INDEX IF NOT EXISTS sheets_by_lot ON sheets(lot_id, sheet_id)',
    '''CREATE TABLE IF NOT EXISTS turns (
        request_id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL REFERENCES sheets,
        before_orientation TEXT NOT NULL, generation INTEGER NOT NULL,
        orientation TEXT, event_id INTEGER,
        UNIQUE(sheet_id, generation),
        CHECK((orientation IS NULL) = (event_id IS NULL)))''',
    '''CREATE UNIQUE INDEX IF NOT EXISTS one_pending_turn ON turns(sheet_id)
        WHERE event_id IS NULL''',
    '''CREATE TABLE IF NOT EXISTS impressions (
        impression_id INTEGER PRIMARY KEY, sheet_id TEXT NOT NULL REFERENCES sheets,
        proof_id TEXT NOT NULL REFERENCES proofs, page_id TEXT NOT NULL,
        paper_cell TEXT NOT NULL, physical_cell TEXT NOT NULL,
        orientation TEXT NOT NULL, turn_event_id INTEGER,
        UNIQUE(sheet_id, paper_cell))''',
    '''CREATE TABLE IF NOT EXISTS print_requests (
        request_id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL REFERENCES sheets,
        page_id TEXT NOT NULL, impression_id INTEGER UNIQUE REFERENCES impressions,
        last_decision TEXT NOT NULL DEFAULT 'pending')''',
    '''CREATE TABLE IF NOT EXISTS spoilage (
        sheet_id TEXT PRIMARY KEY REFERENCES sheets, lot_id TEXT NOT NULL REFERENCES lots,
        reason TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS rework (
        original_sheet_id TEXT PRIMARY KEY REFERENCES spoilage(sheet_id),
        lot_id TEXT NOT NULL REFERENCES lots, proof_id TEXT NOT NULL REFERENCES proofs,
        missing_pages TEXT NOT NULL, replacement_sheet_id TEXT UNIQUE REFERENCES sheets)''',
    '''CREATE TABLE IF NOT EXISTS booklets (
        booklet_id INTEGER PRIMARY KEY, lot_id TEXT NOT NULL REFERENCES lots,
        proof_id TEXT NOT NULL REFERENCES proofs, sheet_ids TEXT NOT NULL, pages TEXT NOT NULL)''',
    'CREATE INDEX IF NOT EXISTS booklets_by_lot ON booklets(lot_id, booklet_id)',
    '''CREATE TABLE IF NOT EXISTS issued_sheets (
        sheet_id TEXT PRIMARY KEY REFERENCES sheets, booklet_id INTEGER NOT NULL REFERENCES booklets)''',
    '''CREATE TABLE IF NOT EXISTS handovers (
        shift_id TEXT PRIMARY KEY, lot_ids TEXT NOT NULL, lots TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS legacy_mounts (
        clamp_id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL UNIQUE)''',
    '''CREATE TABLE IF NOT EXISTS legacy_press (
        request_id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL, page_id TEXT NOT NULL,
        clamp_id TEXT NOT NULL, dispatch_id TEXT UNIQUE,
        dispatch_state TEXT, cell TEXT NOT NULL,
        read_id TEXT, impression_id INTEGER UNIQUE,
        status TEXT NOT NULL, decision TEXT NOT NULL, released INTEGER NOT NULL DEFAULT 0)''',
    'CREATE INDEX IF NOT EXISTS legacy_press_by_clamp ON legacy_press(clamp_id, request_id)',
    'CREATE TABLE IF NOT EXISTS demo_seeds (seed_id TEXT PRIMARY KEY)',
)

DEVICE_SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS turn_events (
        event_id INTEGER PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
        sheet_id TEXT NOT NULL, generation INTEGER NOT NULL,
        before_orientation TEXT NOT NULL, orientation TEXT NOT NULL,
        UNIQUE(sheet_id, generation))''',
)
