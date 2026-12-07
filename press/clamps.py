from shift.store import Problem


def mounted_clamp(db, sheet_id):
    row = db.execute('SELECT clamp_id FROM legacy_mounts WHERE sheet_id = ?', (sheet_id,)).fetchone()
    return None if row is None else row['clamp_id']


def require_not_mounted(db, sheet_id, action):
    if mounted_clamp(db, sheet_id) is not None:
        raise Problem('sheet_on_legacy_clamp', sheet_id=sheet_id, action=action)
