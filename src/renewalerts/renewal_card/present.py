from collections import Counter


def compile_result(frame, query, retrieved, decided):
    labels = Counter()
    response = []
    accounted = 0
    retrieved_keys = {hit.row['key'] for hit in retrieved.hits}
    for decision in (*decided.allowed,*decided.withheld):
        accounted += 1
        if not decision.eligible:
            labels[decision.reason] += 1
        elif len(response) < frame.size:
            details, evidence = decision.hit.row, decision.hit
            row = {attr:details[attr] for attr in ('key','label','revision','group')}
            row.update(until=details['closes'],rank=len(response)+1)
            row.update(reason=decision.reason,score=round(decision.value,6),details={**decision.details})
            row['sources'] = list(evidence.routes)
            row['matched'] = list(evidence.overlap)
            response.append(row)
    # 对账对象是裁决层实际处理的全部命中（含为凑齐同计划配比而补入的伙伴臂）。
    decided_keys = {entry.hit.row['key'] for entry in (*decided.allowed,*decided.withheld)}
    expected = retrieved_keys | {key for key in decided_keys if key not in retrieved_keys}
    if accounted != len(expected) or decided_keys != expected:
        raise RuntimeError('one or more candidates lack a response record')
    matched = {term for outcome in response for term in outcome['matched']}
    window = set(query.positive)
    matched_count = len(matched.intersection(window))
    metrics = dict(considered=accounted,indexed=retrieved.pool_size,rendered=len(response),
                   eligible=accounted-sum(labels.values()),withheld=sum(labels.values()),
                   query_coverage=(matched_count/len(window)) if window else 0.0)
    return response,labels,metrics


from collections import Counter
from dataclasses import asdict

from .contracts import Receipt
from ..primitives import Problem


def render(frame, terms, retrieval, policy):
    if terms.edition != policy.edition or retrieval.edition != terms.edition:
        raise Problem('RECEIPT_VERSION_MISMATCH', status=409)
    entries, reasons, metrics = compile_result(frame, terms, retrieval, policy)
    receipt = {'status':'matched' if entries else 'insufficient_evidence', 'operation':'route-renewal',
               'rows':entries, 'metrics':metrics, 'filters':dict(sorted(reasons.items())),
               'query':{'effective':terms.changed,'follows_context':terms.carried,
                        'changes':[asdict(span) for span in terms.rewrites]},
               'business_checks':policy.review,'retrieval_paths':retrieval.route_counts, 'versions':{'terms':terms.edition,'index':retrieval.edition,
                   'policy':policy.edition,'receipt':policy.edition},
               'business_result':operational_view(entries,reasons,terms), 'renewal_stream': renewal_stream(entries,metrics)}
    return Receipt(policy.edition, terms.stamp, policy.signal_head, frame.request, receipt)


def operational_view(rows, suppressed, query):
    served = rows[0] if rows else None
    if served is None:
        return {'assignment':None,'has_route':False}
    evidence = served['details']
    return {'assignment':evidence.get('active_route',evidence.get('variant')),
            'bucket':evidence['bucket'],'has_route':True,'gate':served['reason']}


def renewal_stream(rows, stat):
    issued = tuple(row for row in rows if row['revision'] > 0)
    delivered_exposures = max((line['details']['exposure_count'] for line in issued if line['details'].get('exposure_count') is not None),default=None)
    scoped = {}
    for delivered in issued:
        bucket = delivered['group']
        row = {'record':delivered['key'], 'revision':delivered['revision'], 'reason':delivered['reason']}
        scoped.setdefault(bucket,[]).append(row)
    return {'delivered_exposures':delivered_exposures,'issued_by_group':scoped,'omitted_candidates':stat['eligible']-stat['rendered']}
