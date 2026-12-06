from dataclasses import dataclass

from feed.orientation import project_cell
from layout.papertypes import get_paper_type


@dataclass(frozen=True, order=True)
class Placement:
    physical_cell: str
    paper_cell: str


def find_legal_cells(proof, orientation, impressions, page_id):
    paper_type = get_paper_type(proof.paper_type)
    occupied = {impression.paper_cell for impression in impressions}
    legal = []
    for cell in proof.cells:
        if cell.page_id is None or cell.page_id != page_id or cell.paper_cell in occupied:
            continue
        landing = project_cell(paper_type, orientation, cell.side, cell.index)
        if landing is not None:
            legal.append(Placement(landing, cell.paper_cell))
    return tuple(legal)


def common_placement(proof, orientations, impressions, page_id):
    legal_by_orientation = [set(find_legal_cells(proof, orientation, impressions, page_id))
                            for orientation in orientations]
    common = set.intersection(*legal_by_orientation)
    return min(common) if common else None
