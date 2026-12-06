from dataclasses import dataclass

from shift.store import Problem


Slot = tuple[str, int]
Route = tuple[str, int, str]


@dataclass(frozen=True)
class PaperType:
    name: str
    travel: tuple[Slot, ...]
    front_routes: tuple[Route, ...]
    back_routes: tuple[Route, ...]

    def routes(self, orientation):
        return self.front_routes if orientation == 'front' else self.back_routes


_PAPER_TYPES = {
    'duplex': PaperType('duplex', (('front', 0), ('front', 1), ('back', 0), ('back', 1)),
                        (('front', 0, 'L'), ('front', 1, 'R')),
                        (('back', 0, 'R'), ('back', 1, 'L'))),
    'swing': PaperType('swing', (('front', 0), ('back', 0)),
                       (('front', 0, 'R'), ('back', 0, 'L')),
                       (('front', 0, 'L'), ('back', 0, 'R'))),
    'window': PaperType('window', (('front', 0), ('back', 0)),
                        (('front', 0, 'R'), ('back', 0, 'C')),
                        (('front', 0, 'L'), ('back', 0, 'C'))),
}


def get_paper_type(name):
    if not isinstance(name, str) or name not in _PAPER_TYPES:
        raise Problem('invalid_input', field='paper_type')
    return _PAPER_TYPES[name]
