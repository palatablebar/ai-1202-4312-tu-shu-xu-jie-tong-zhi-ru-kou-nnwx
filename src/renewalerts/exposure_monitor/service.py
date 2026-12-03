from .contracts import LiveEvent
from .fold import fold
from ..primitives import Problem, decode, integer, key, moment, real, stable


def validate(event):
    data = event.values
    kind = event.kind
    if kind == 'exposure':
        key(data.get('receipt'), 'receipt')
        key(data.get('arm'), 'arm')
        real(data.get('propensity'), 'propensity', 0.01, 1)
    elif kind == 'outcome':
        key(data.get('receipt'), 'receipt')
        if type(data.get('success')) is not bool:
            raise Problem('BOOLEAN_REQUIRED', 'success')
    elif kind == 'reservation':
        left = integer(data.get('opens'), 'opens')
        right = integer(data.get('closes'), 'closes')
        if right <= left:
            raise Problem('EMPTY_RESERVATION')
        key(data.get('request'), 'request')
    elif kind == 'reading':
        key(data.get('schema'), 'schema')
    return event


def insert_reports(database, event):
    statement = '''INSERT INTO service_events(event_id,target,event_type,revision,observed_at,report)
                   VALUES (?, ?, ?, ?, ?, ?) RETURNING sequence'''
    return database.execute(statement,(event.event,event.target,event.kind,event.revision,event.at,stable(event.values))).fetchone()[0]


def write(connection, document, edition):
    event = validate(LiveEvent.parse(document))
    marker = event.event
    receipt = connection.execute('SELECT * FROM service_events WHERE event_id=?',(marker,)).fetchone()
    if receipt is not None:
        same_revision = receipt['target']==event.target and receipt['revision']==event.revision
        same_time = receipt['observed_at']==event.at and receipt['event_type']==event.kind
        if not (same_revision and same_time and stable(event.values)==receipt['report']):
            raise Problem('EVENT_ID_CONFLICT','event',409)
        return dict(event=marker,sequence=receipt['sequence'],replayed=True)
    revision = edition.rows.get(event.target)
    if not revision:
        raise Problem('EVENT_TARGET_MISSING','target',404)
    if revision['revision'] != event.revision:
        raise Problem('STALE_EVENT_REVISION','revision',409)
    verify_transition(connection,event,revision)
    return dict(event=marker,sequence=insert_reports(connection,event),replayed=False)


def snapshot(connection, edition, at):
    return fold(connection, edition, at, max(at,moment()))




def verify_transition(connection, event, listing):
    """Apply ratio observation checks before appending an observation."""
    if event.kind == 'resume':
        cutoff = connection.execute("""SELECT MAX(observed_at) FROM service_events
            WHERE target=? AND event_type IN ('block','resume')""",(event.target,)).fetchone()[0]
        if cutoff is not None and event.at <= cutoff:
            raise Problem('STALE_RESUME','at',409)

    if event.kind == 'exposure' and (event.values['arm'] != listing['fields']['arm']):
        raise Problem('EXPOSURE_WRONG_VARIANT','arm',409)
    if event.kind in ('exposure','outcome'):
        cursor = connection.execute("""SELECT event_type,observed_at,report FROM service_events
            WHERE target=? AND revision=? AND event_type IN ('exposure','outcome')""",(event.target,event.revision))
        response = event.values['receipt']
        exposed = False
        for entry in cursor:
            evidence = decode(entry['report'])
            if evidence['receipt'] != response:
                continue
            if entry['event_type'] == event.kind:
                if evidence != event.values:
                    raise Problem('OBSERVATION_RECEIPT_CONFLICT','receipt',409)
            if entry['event_type'] == 'exposure' and entry['observed_at'] <= event.at:
                exposed = True
        if event.kind == 'outcome' and not exposed:
            raise Problem('OUTCOME_WITHOUT_PRIOR_EXPOSURE','receipt',409)
