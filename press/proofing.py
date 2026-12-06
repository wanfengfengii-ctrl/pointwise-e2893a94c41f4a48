from press.impressions import record_impression
from press.requests import save_print_result


def apply_impression(db, sheet, request, placement, orientation, turn_event_id):
    if sheet.sheet_id != request.sheet_id or request.impression_id is not None:
        raise RuntimeError('impression does not belong to an open request for this sheet')
    impression = record_impression(db, sheet, request.page_id, placement, orientation, turn_event_id)
    save_print_result(db, request, impression)
    return impression
