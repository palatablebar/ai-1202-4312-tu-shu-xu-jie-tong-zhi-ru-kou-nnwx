from dataclasses import dataclass, field
from typing import Mapping

from ..primitives import Problem, integer, real, text, words


@dataclass(frozen=True)
class Decision:
    hit: object
    eligible: bool
    reason: str
    value: float = 0.0
    details: Mapping = field(default_factory=dict)

    def alternatives(self):
        return self.hit.row['key'], self.reason


def allow(hit, reason, value, **evidence):
    return Decision(hit, True, reason, value, evidence)


def refuse(hit, reason, **evidence):
    return Decision(hit, False, reason, 0.0, evidence)


@dataclass(frozen=True)
class ReaderRequest:
    reader: str
    branch: str
    renewals_left: int
    mode: str
    exclude_group: str

    @classmethod
    def read(cls, values):
        supported = {'branch', 'exclude_group', 'locale', 'mode', 'reader', 'renewals_left'}
        unknown = sorted(values.keys() - supported)
        if unknown:
            raise Problem('UNKNOWN_QUERY_FACT', unknown[0])
        parsed = cls(
            reader=text(values.get('reader'), 'reader'),
            branch=text(values.get('branch'), 'branch'),
            renewals_left=integer(values.get('renewals_left'), 'renewals_left', 0, 30),
            mode=text(values.get('mode'), 'mode'),
            exclude_group=text(values.get('exclude_group'), 'exclude_group'),
        )
        return parsed
