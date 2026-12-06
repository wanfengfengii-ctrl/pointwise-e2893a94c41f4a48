from dataclasses import dataclass
import json

from layout.imposition import impose_duplex
from layout.papertypes import get_paper_type
from shift.store import Problem, key, keys, pack, require_row


@dataclass(frozen=True)
class ManuscriptRevision:
    revision_id: str
    parent_id: str | None
    paper_type: str
    pages: tuple[str, ...]


def register_manuscript(db, revision_id, paper_type, pages, parent_id=None):
    revision_id = key(revision_id, 'revision_id')
    page_ids = keys(pages, 'pages')
    impose_duplex(page_ids, get_paper_type(paper_type))
    if db.execute('SELECT 1 FROM manuscripts WHERE revision_id = ?', (revision_id,)).fetchone():
        raise Problem('revision_exists', revision_id=revision_id)
    db.execute('INSERT INTO manuscripts VALUES (?, ?, ?, ?)',
               (revision_id, parent_id, paper_type, pack(page_ids)))
    return ManuscriptRevision(revision_id, parent_id, paper_type, page_ids)


def read_manuscript(db, revision_id):
    row = require_row(db.execute('SELECT * FROM manuscripts WHERE revision_id = ?', (revision_id,)),
                      'revision', revision_id)
    return ManuscriptRevision(row['revision_id'], row['parent_id'], row['paper_type'],
                              tuple(json.loads(row['pages'])))
