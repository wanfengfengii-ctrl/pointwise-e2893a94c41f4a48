from dataclasses import asdict

from feed.orientation import Orientation
from feed.sheets import read_sheet
from feed.transport import hold_for_impression, require_available_sheet
from feed.turns import possible_orientations, read_confirmed_orientation
from layout.proofs import read_confirmed_proof
from press.impressions import list_impressions, read_impression
from press.placement import common_placement
from press.proofing import apply_impression
from press.requests import bind_print_request, read_print_request, save_waiting_decision
from shift.store import Problem, key


def _candidate(db, sheet, page_id):
    proof = read_confirmed_proof(db, sheet.proof_id)
    confirmed = read_confirmed_orientation(db, sheet.sheet_id)
    orientations = (confirmed,) if confirmed is not None else possible_orientations(db, sheet.sheet_id)
    return orientations, common_placement(proof, orientations, list_impressions(db, sheet.sheet_id), page_id)


def _response(request, impression=None):
    identity = {'request_id': request.request_id, 'sheet_id': request.sheet_id, 'page_id': request.page_id}
    if impression is not None:
        return {'status': 'printed', **identity, **asdict(impression)}
    if request.last_decision == 'no_legal_cell':
        return {'status': 'rejected', 'code': 'no_legal_cell', **identity}
    return {'status': 'pending', **identity}


def lookup_print(db, request_id):
    request = read_print_request(db, request_id)
    if request is None:
        raise Problem('not_found', entity='print', identifier=request_id)
    impression = None if request.impression_id is None else read_impression(db, request.impression_id)
    return _response(request, impression)


def print_page(store, sheet_id, page_id, request_id, before_impression=None):
    key(request_id, 'request_id')
    key(page_id, 'page_id')
    with store.business(write=True) as db:
        if read_print_request(db, request_id) is None:
            read_sheet(db, sheet_id)
        request = bind_print_request(db, request_id, sheet_id, page_id)
        if request.impression_id is not None:
            return lookup_print(db, request_id)
        sheet = require_available_sheet(db, sheet_id)
        _, preview = _candidate(db, sheet, page_id)
    if preview is not None and before_impression is not None:
        before_impression(request, preview)

    with hold_for_impression(store, sheet_id) as last_event:
        with store.business(write=True) as db:
            request = bind_print_request(db, request_id, sheet_id, page_id)
            if request.impression_id is not None:
                return lookup_print(db, request_id)
            sheet = require_available_sheet(db, sheet_id)
            orientations, placement = _candidate(db, sheet, page_id)
            actual = Orientation.FRONT if last_event is None else last_event.orientation
            if actual not in orientations:
                raise Problem('orientation_evidence_conflict', sheet_id=sheet_id)
            if placement is None:
                decision = 'pending' if len(orientations) > 1 else 'no_legal_cell'
                save_waiting_decision(db, request_id, decision)
                return lookup_print(db, request_id)
            event_id = None if last_event is None else last_event.event_id
            impression = apply_impression(db, sheet, request, placement, actual, event_id)
            return _response(request, impression)
