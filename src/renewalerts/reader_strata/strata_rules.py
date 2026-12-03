from ..primitives import Problem
from collections import Counter
from hashlib import sha256

from .contracts import allow, refuse
from ..notice_candidates.contracts import Hit, visible_listing
from ..notice_candidates.postings import searchable

PLAN_ARMS = ('standard', 'assist')


def mismatch(tally, fractions):
    total = sum(tally.values())
    if total == 0 or any(value <= 0 for value in fractions.values()):
        return None
    return sum((tally[arm] - total * split)**2 / (total * split) for arm, split in fractions.items())


def _plan_key(fields):
    return fields['campaign'], fields['age_band']


def _topic_signature(row):
    # 同一通知计划的业务标签（归一化、去序）。同计划双臂应共享主题标签，
    # 而离题件（如纯归档/登记模板）带有自成一体的桥接标签，不共享续借主题。
    return frozenset(searchable(tag) for tag in row['tags'])


def _relevant_partner(row, recalled):
    own = _topic_signature(row)
    if not own:
        return False
    return any(own & _topic_signature(member.row) for member in recalled)


def _fits_branch(row, notice):
    band = row['fields']['age_band']
    return band in ('all', notice.branch)


def complete_plan(hits, edition, frame, live, notice, intent):
    """补全同一计划里缺失的另一臂。

    仅当召回结果都落在同一个 (campaign, age_band) 计划、且缺少其中一臂时才补位。
    补位行必须在当前版本对本读者可见（本馆市场、生效窗口、授权、停用信号）、适配读者
    分馆、与已召回的同计划命中共享业务主题标签，且其配比要与已召回臂凑成同一计划的
    完整配比（basis_points 合计 10000）。权限受限、已停用、离题或配比不互补的模板
    不能拿来凑数。返回补齐后的命中与补位键集合。
    """
    if not hits:
        return tuple(hits), frozenset()
    plans = {_plan_key(hit.row['fields']) for hit in hits}
    if len(plans) != 1:
        return tuple(hits), frozenset()
    campaign, age_band = plans.pop()
    present_arms = {hit.row['fields']['arm'] for hit in hits}
    missing = [arm for arm in PLAN_ARMS if arm not in present_arms]
    present_keys = {hit.row['key'] for hit in hits}
    if not missing:
        return tuple(hits), frozenset()
    accounted_points = sum(hit.row['fields']['basis_points'] for hit in hits)
    filled, backfilled_keys = list(hits), set()
    for arm in missing:
        partner = next((row for name, row in sorted(edition.rows.items())
                        if name not in present_keys
                        and row['fields']['arm'] == arm
                        and _plan_key(row['fields']) == (campaign, age_band)
                        and row['fields']['basis_points'] == 10_000 - accounted_points
                        and _fits_branch(row, notice)
                        and _relevant_partner(row, hits)
                        and visible_listing(row, frame.actor, frame.at, live.states.get(name))), None)
        if partner is None:
            continue
        filled.append(Hit(partner, 0.0, (f'backfill:{arm}',), (), edition.number))
        present_keys.add(partner['key'])
        backfilled_keys.add(partner['key'])
    return tuple(filled), frozenset(backfilled_keys)


def evaluate(hits, notice, frame, states, intent, backfilled_keys=frozenset()):
    # 每条输入命中都必须恰好得到一条裁决：先做逐命中的资格判定，再在合格命中里
    # 为每个臂选出一个代表参与计划裁决，其余同臂命中记为重复变体。
    # 补位命中（检索未直接命中、为凑齐同计划配比而补入）单独标记，不冒充检索证据。
    decisions, representatives = [], {}
    for hit in hits:
        entry = hit.row['fields']
        name = entry['arm']
        if hit.row['key'] in backfilled_keys:
            decisions.append(refuse(hit, 'PLAN_PARTNER_BACKFILLED',
                                    backfilled_arm=name, campaign=entry['campaign'], age_band=entry['age_band']))
        elif notice.renewals_left == 0 or entry['age_band'] not in ('all', notice.branch):
            decisions.append(refuse(hit, 'NOT_ELIGIBLE_TO_RENEW'))
        elif name in representatives:
            decisions.append(refuse(hit, 'REPEATED_RENEWAL_VARIANT'))
        else:
            representatives[name] = hit
    arms = representatives
    baseline = arms.get('standard')
    other = arms.get('assist')

    # 辅助臂缺失（撤回、停用、授权收紧或无可见同计划模板）时，
    # 只要标准入口仍然健康，就降级返回标准入口，而不是整组拒证。
    if baseline and not other:
        policy = baseline.row['fields']
        split = {'standard': policy['basis_points']/10_000}
        samples = _exposure_samples((baseline,), states, frame, policy['horizon'], arms)
        gate = 'STANDARD_ROUTE_FALLBACK'
        if notice.exclude_group not in ('none', 'reminder'):
            gate = 'CHANNEL_MUTUAL_EXCLUSION'
        bucket = int(sha256(
            f'{notice.branch}:{notice.reader}:{policy["campaign"]}'.encode()).hexdigest()[:8], 16) % 10_000
        chosen = baseline
        decisions.append(allow(chosen, gate, 1.0, variant=chosen.row['fields']['arm'], bucket=bucket,
                               channel=notice.mode, exposure_count=len(samples),
                               sample_ratio_chi_square=mismatch(Counter(samples.values()), split)))
        return decisions

    if not baseline or not other:
        decisions.extend(refuse(hit, 'STRATUM_SUPPORT_MISSING') for hit in arms.values())
        return decisions
    policy = other.row['fields']
    split = {arm: candidate.row['fields']['basis_points']/10_000 for arm,candidate in arms.items()}
    samples = _exposure_samples(arms.values(), states, frame, policy['horizon'], arms)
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
    decisions.append(allow(chosen, gate, 1.0, variant=chosen.row['fields']['arm'], bucket=bucket, channel=notice.mode,
                           exposure_count=len(samples), sample_ratio_chi_square=chi_square))
    decisions.extend(refuse(candidate, 'ALTERNATE_NOTICE_SUPPRESSED')
                     for candidate in arms.values() if candidate != chosen)
    return decisions


def _exposure_samples(candidates, states, frame, horizon, arms):
    samples = {}
    for candidate in candidates:
        live = states.get(candidate.row['key'])
        for seen in live.exposure if live else ():
            if frame.at-seen['at'] < horizon and seen['arm'] in arms:
                samples.setdefault(seen['receipt'], seen['arm'])
    return samples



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


def verify_need(requirements):
    if requirements.mode not in ('email','sms','app'):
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
