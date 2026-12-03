from ..primitives import Problem
from collections import Counter
from hashlib import sha256

from .contracts import allow, refuse


def mismatch(tally, fractions):
    total = sum(tally.values())
    if total == 0 or any(value <= 0 for value in fractions.values()):
        return None
    return sum((tally[arm] - total * split)**2 / (total * split) for arm, split in fractions.items())


def evaluate(hits, notice, frame, states, intent):
    arms, skipped = {}, []
    for hit in hits:
        entry = hit.row['fields']
        name = entry['arm']
        if notice.renewals_left == 0 or entry['age_band'] not in ('all', notice.branch):
            skipped.append(refuse(hit, 'NOT_ELIGIBLE_TO_RENEW'))
        elif name in arms:
            skipped.append(refuse(hit, 'REPEATED_RENEWAL_VARIANT'))
        else:
            arms[name] = hit
    baseline = arms.get('standard')
    other = arms.get('assist')
    if not baseline or not other:
        return skipped + [refuse(hit, 'STRATUM_SUPPORT_MISSING') for hit in arms.values()]
    policy = other.row['fields']
    split = {arm: candidate.row['fields']['basis_points']/10_000 for arm,candidate in arms.items()}
    samples = {}
    for candidate in arms.values():
        live = states.get(candidate.row['key'])
        for seen in live.exposure if live else ():
            if frame.at-seen['at'] < policy['horizon'] and seen['arm'] in arms:
                samples.setdefault(seen['receipt'], seen['arm'])
    chi_square = mismatch(Counter(samples.values()), split)
    gate = 'RENEWAL_ASSIGNED'
    if notice.exclude_group not in ('none', 'reminder'):
        gate = 'CHANNEL_MUTUAL_EXCLUSION'
    elif abs(sum(split.values())-1) > 1e-8 or any(not 0 < share < 1 for share in split.values()):
        gate = 'INVALID_TRAFFIC_SPLIT'
    elif chi_square is not None and len(samples) >= policy['min_events'] and chi_square >= policy['srm_threshold']:
        gate = 'SRM_BREAKER_OPEN'
    identity = f'{notice.branch}:{notice.reader}:{policy["campaign"]}'
    bucket = int(sha256(identity.encode()).hexdigest()[:8],16)%10_000
    chosen = other if gate == 'RENEWAL_ASSIGNED' and bucket < policy['basis_points'] else baseline
    skipped.extend(refuse(candidate, 'ALTERNATE_NOTICE_SUPPRESSED') for candidate in arms.values() if candidate != chosen)
    return [allow(chosen, gate, 1.0, variant=chosen.row['fields']['arm'], bucket=bucket, channel=notice.mode,
                  exposure_count=len(samples), sample_ratio_chi_square=chi_square), *skipped]



def renewal_allocation(hit, requirements, frame):
    """Observed exposure is compared to this planned share."""
    listing = hit.row
    row = listing['fields']
    value = row['basis_points']/100
    return {
        'planned_percent': round(value, 6),
        'published_basis_points': row['basis_points'],
        'listing_revision': listing['revision'],
        'record_opens': listing['opens'],
        'record_closes': listing['closes'],
    }


def verify_need(self):
    if self.mode not in ('email','sms','app'):
        raise Problem('RENEWAL_CHANNEL_UNAVAILABLE')



def renewal_disposition(requirements, confirmed, excluded):
    review = {
        'assigned_branch': requirements.branch,
        'channel_selected': requirements.mode,
        'remaining_renewals': requirements.renewals_left,
    }
    effects = {reason:0 for reason in ('STRATUM_SUPPORT_MISSING', 'NOT_ELIGIBLE_TO_RENEW')}
    measurements = {}
    for decision in confirmed:
        part = decision.details.get('exposure_count')
        if part is not None:
            measurements[decision.hit.row['key']] = part
    for deferred in excluded:
        restriction = deferred.reason
        if restriction in effects:
            effects[restriction] += 1
    review['dispositions'] = effects
    review['observed_exposure_count'] = measurements
    review['material_checks_complete'] = all(item.hit.row['revision']>0 for item in confirmed)
    return {'notice_cohort':review}
