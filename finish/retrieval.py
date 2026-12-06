from finish.booklets import read_issued_snapshot


def retrieve_booklet(db, booklet_id):
    return read_issued_snapshot(db, booklet_id)
