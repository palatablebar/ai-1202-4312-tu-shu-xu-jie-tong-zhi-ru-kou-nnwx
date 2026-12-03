from collections import Counter

from .present import render
from ..primitives import Problem, decode, fingerprint, stable


def stored(connection, owner, request):
    found = connection.execute('SELECT edition,signal_head,question,input_stamp,response FROM served_requests '
                               'WHERE owner=? AND request_id=?',(owner,request)).fetchone()
    if found is None:
        return None
    number,observed,question,signature,report = found
    return dict(edition=number,signal_head=observed,question=question,input_stamp=signature,result=decode(report))


def guard(connection, owner, request, message):
    signature = fingerprint(message)
    record = stored(connection,owner,request)
    if record and record['input_stamp'] != signature:
        raise Problem('REQUEST_ID_CONFLICT','request',409)
    return record,signature


def issue(connection, original, owner, stamp, frame, terms, retrieval, policy):
    values = render(frame,terms,retrieval,policy).summary()
    row = (owner,frame.request,stamp,values['edition'],values['signal_head'],terms.original,stable(values))
    info = connection.execute('''INSERT INTO served_requests VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(owner,request_id) DO UPDATE SET
        edition=excluded.edition,signal_head=excluded.signal_head,question=excluded.question,response=excluded.response
        WHERE served_requests.input_stamp=excluded.input_stamp AND served_requests.response<>excluded.response''',row)
    if not info.rowcount and original is None:
        raise Problem('REQUEST_ID_CONFLICT','request',409)
    return values


def previous(connection, actor, follows):
    row = connection.execute('SELECT question,edition FROM served_requests WHERE owner=? AND request_id=?',(actor,follows)).fetchone()
    return {'question':row['question'],'edition':row['edition']} if row is not None else None


def reconcile(connection, capacity=150):
    recent = connection.execute("SELECT response FROM served_requests ORDER BY rowid DESC LIMIT ?",(capacity,))
    receipts = tuple(decode(row[0]) for row in recent)
    reasons = Counter()
    for receipt in receipts:
        counts = receipt['metrics']
        if counts['considered'] != counts['eligible'] + counts['withheld']:
            raise RuntimeError('stored disposition does not reconcile')
        reasons.update(receipt['filters'])
    return {'recent_receipts':len(receipts),'outcomes':dict(Counter(r['status'] for r in receipts)),
            'by_edition':dict(Counter(str(r['edition']) for r in receipts)),
            'observed_signal_head':max((r['signal_head'] for r in receipts),default=0),
            'uncovered':sum(not r['metrics']['query_coverage'] for r in receipts),
            'reason_totals':dict(reasons),'renewal_stream':inspect_renewal_routing(receipts)}


def inspect_renewal_routing(receipts):
    from collections import defaultdict

    deliveries = defaultdict(list)
    skips = defaultdict(int)
    for notice in receipts:
        skips[notice['edition']] += notice['filters'].get('NOT_ELIGIBLE_TO_RENEW',0)
        for chosen in notice['rows']:
            timeline = chosen['details']
            deliveries[timeline['channel']].append((timeline['variant'], timeline['sample_ratio_chi_square'],
                                                     chosen['reason'] == 'SRM_BREAKER_OPEN'))
    by_channel = {}
    for channel, recent in sorted(deliveries.items()):
        counts = {variant: sum(selection[0] == variant for selection in recent) for variant in {item[0] for item in recent}}
        by_channel[channel] = {'assignments': counts, 'highest_sample_ratio_signal': max(item[1] for item in recent),
                               'automatic_fallbacks': sum(item[2] for item in recent)}
    return {'assignment_by_medium': by_channel, 'ineligible_by_version': {str(k): n for k,n in sorted(skips.items())},
            'assignment_health': summarize_ratio_over_time(receipts)}


def summarize_ratio_over_time(notices):
    deployments = {}
    for snapshot in notices:
        for candidate in snapshot['rows']:
            response = candidate['details']
            key = snapshot['edition'], response['channel']
            known = deployments.setdefault(key,{'experiences':0,'highest_exposure_count':0,'fallbacks':0})
            known['highest_exposure_count'] = max(known['highest_exposure_count'],response['exposure_count'])
            known['experiences'] += 1
            known['fallbacks'] += candidate['reason'] == 'SRM_BREAKER_OPEN'
    return [{'version':generation,'channel':mode,**figures} for (generation,mode),figures in sorted(deployments.items())]
