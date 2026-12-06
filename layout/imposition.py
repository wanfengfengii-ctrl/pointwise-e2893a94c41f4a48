from dataclasses import dataclass
from itertools import zip_longest

from layout.papertypes import PaperType
from shift.store import Problem, keys


@dataclass(frozen=True)
class PlanCell:
    side: str
    index: int
    page_id: str | None

    @property
    def paper_cell(self):
        return f'{self.side}:{self.index}'


def impose_duplex(pages, paper_type: PaperType):
    page_ids = keys(pages, 'pages')
    if len(page_ids) > len(paper_type.travel):
        raise Problem('invalid_input', field='pages', reason='capacity', capacity=len(paper_type.travel))
    return tuple(PlanCell(side, index, page)
                 for (side, index), page in zip_longest(paper_type.travel, page_ids))
