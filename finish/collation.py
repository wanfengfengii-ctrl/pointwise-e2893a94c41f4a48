from dataclasses import dataclass

from feed.orientation import Orientation
from shift.store import Problem


@dataclass(frozen=True)
class CollatedPage:
    page_id: str
    sheet_id: str
    impression_id: int
    physical_cell: str
    paper_cell: str
    orientation: Orientation


def collate_pages(proof, impressions):
    by_page = {}
    for item in impressions:
        if item.page_id in by_page:
            raise Problem('duplicate_page', page_id=item.page_id)
        by_page[item.page_id] = item
    missing = [page_id for page_id in proof.pages if page_id not in by_page]
    if missing:
        raise Problem('missing_pages', pages=missing)
    return tuple(CollatedPage(item.page_id, item.sheet_id, item.impression_id,
                              item.physical_cell, item.paper_cell, item.orientation)
                 for item in (by_page[page_id] for page_id in proof.pages))
