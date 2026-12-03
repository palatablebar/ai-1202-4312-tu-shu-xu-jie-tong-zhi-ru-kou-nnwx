from dataclasses import dataclass, replace
from math import isfinite

from .contracts import Decision, ReaderRequest
from .strata_rules import complete_plan, evaluate, renewal_allocation, verify_need, renewal_disposition
from ..primitives import Problem


@dataclass(frozen=True)
class ServiceResult:
    edition: int
    signal_head: int
    allowed: tuple[Decision, ...]
    withheld: tuple[Decision, ...]
    review: dict


def decide(retrieval, live, frame, intent, edition):
    if retrieval.edition != live.edition or intent.stamp != retrieval.stamp:
        raise Problem('POLICY_VERSION_CHANGED', status=409)
    requirements = ReaderRequest.read(intent.facts)
    verify_need(requirements)
    planned, backfilled_keys = complete_plan(retrieval.hits, edition, frame, live, requirements, intent)
    evaluated = tuple(evaluate(planned, requirements, frame, live.states, intent, backfilled_keys))
    expected = {id(hit) for hit in planned}
    seen = [id(entry.hit) for entry in evaluated]
    if set(seen) != expected or len(seen) != len(expected):
        raise RuntimeError('business decisions must account for each candidate exactly once')
    for entry in evaluated:
        if entry.hit.edition != retrieval.edition or not isfinite(entry.value):
            raise RuntimeError('decision issued with inconsistent search evidence')
    allowed = tuple(replace(entry,details={**entry.details,**renewal_allocation(entry.hit,requirements,frame)})
                    for entry in evaluated if entry.eligible)
    withheld = tuple(entry for entry in evaluated if not entry.eligible)
    return ServiceResult(retrieval.edition, live.sequence, allowed, withheld, renewal_disposition(requirements,allowed,withheld))
