from collections import defaultdict
from math import ceil
from itertools import groupby
from operator import itemgetter

from ..primitives import Problem


def apply_changes(previous, incoming):
    rows, removed, rights = {}, previous.tombstones.copy(), previous.scoped.copy()
    pending = [(ref,0,row) for ref,row in previous.rows.items()]
    pending.extend((row['key'],1,row) for row in incoming)
    edits, duplicates = [], []
    for ref, events in groupby(sorted(pending,key=lambda item:item[:2]),key=itemgetter(0)):
        chain = list(events)
        live = chain[0][2] if chain[0][1] == 0 else None
        kind, next_row = chain[-1][1:]
        if kind == 0:
            rows[ref] = live
            continue
        barrier = removed.get(ref,0)
        highest = max(barrier,live['revision'] if live else 0)
        if next_row['revision'] <= highest:
            if next_row == live or (next_row['withdraw'] and barrier == next_row['revision']):
                duplicates.append(ref)
                if live:
                    rows[ref] = live
                continue
            error = 'STALE_SOURCE_REVISION' if highest > next_row['revision'] else 'EDITION_RECORD_CONFLICT'
            raise Problem(error,ref,409)
        edits.append(ref)
        if next_row['withdraw']:
            removed[ref] = next_row['revision']
            rights.pop(ref,None)
        else:
            rows[ref] = next_row
            rights[ref] = next_row['audience']
    return rows,removed,rights,edits,duplicates


def recover_rows(active, archive):
    reopened = {}
    restrictions = {ref: frozenset(roles) for ref,roles in active.scoped.items()}
    for ref, previous in sorted(archive.rows.items()):
        if active.tombstones.get(ref,0) >= previous['revision']:
            continue
        prior = frozenset(previous['audience'])
        enforced = restrictions.get(ref,prior)
        if 'all' in prior:
            audience = enforced
        elif 'all' in enforced:
            audience = prior
        else:
            audience = prior.intersection(enforced)
        reopened[ref] = dict(previous,audience=sorted(audience))
    return reopened,dict(active.tombstones),dict(active.scoped)


def strata(rows):
    schedule = defaultdict(dict)
    for identity, message in sorted(rows.items()):
        settings = message['fields']
        segment = (settings['campaign'], settings['age_band'])
        schedule[segment].setdefault(settings['arm'], []).append((identity, settings))
    return schedule


def summarize_change(before, after):
    previous = strata(before)
    plans = []
    for (campaign, age_band), arms in sorted(strata(after).items()):
        weights, lookbacks, needed, conflicts = {}, set(), 0, []
        for kind, routes in sorted(arms.items()):
            parameters = {(row['basis_points'], row['horizon'], row['min_events'], row['srm_threshold']) for _,row in routes}
            if len(parameters) > 1:
                conflicts.append({'arm': kind, 'routes': [key for key,_ in routes]})
                continue
            basis_points, horizon, min_events, _ = parameters.pop()
            weights[kind] = basis_points
            lookbacks.add(horizon)
            if basis_points:
                needed = max(needed, min_events, ceil(50_000 / basis_points))
        plan_ready = not conflicts and sum(weights.values()) == 10_000 and len(lookbacks) == 1 and len(weights) == 2
        plans.append({'campaign': campaign, 'age_band': age_band, 'weights': weights, 'observation_windows': sorted(lookbacks),
                      'min_exposures_for_chi_square': needed if plan_ready else None, 'ambiguous_arms': conflicts,
                      'arms_removed': sorted(previous.get((campaign,age_band), {}).keys()-arms.keys())})
    return {'renewal_strata': plans}
