from enum import StrEnum

from layout.papertypes import PaperType


class Orientation(StrEnum):
    FRONT = 'front'
    BACK = 'back'

    def flipped(self):
        return Orientation.BACK if self == Orientation.FRONT else Orientation.FRONT


def project_cell(paper_type: PaperType, orientation: Orientation, side, index):
    for route_side, route_index, landing in paper_type.routes(orientation):
        if (route_side, route_index) == (side, index):
            return landing
    return None


def resolve_paper_cell(paper_type: PaperType, orientation: Orientation, landing):
    for side, index, position in paper_type.routes(orientation):
        if position == landing:
            return f'{side}:{index}'
    return None
