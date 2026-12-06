from layout.manuscripts import read_manuscript, register_manuscript
from shift.store import Problem


def revise_manuscript(db, revision_id, parent_id, paper_type, pages):
    parent = read_manuscript(db, parent_id)
    if parent.paper_type != paper_type:
        raise Problem('revision_paper_type_changed', parent_id=parent_id)
    return register_manuscript(db, revision_id, paper_type, pages, parent_id)


def read_revision(db, revision_id):
    return read_manuscript(db, revision_id)
