from collections import defaultdict

from .contracts import LiveView, Signal
from ..primitives import decode


def retain(signal, kind, item, event_at, as_of):
    if kind == 'reservation':
        if as_of < item['closes']:
            signal.reservations.append(dict(item,at=event_at))
        return
    if event_at < as_of - 28*86400:
        return
    receiver = signal.exposure if kind == 'exposure' else signal.outcome
    if kind == 'exposure':
        if all(saved['receipt'] != item['receipt'] for saved in receiver):
            receiver.append(dict(item,at=event_at))
    else:
        receiver.append(dict(item,at=event_at))


def fold(connection, catalog, at, enforce_at):
    by_target = {}
    head = 0
    found = connection.execute('''SELECT * FROM service_events WHERE
        CASE WHEN event_type IN ('block','resume','access') THEN observed_at <= ? ELSE observed_at <= ? END
        ORDER BY observed_at ASC,sequence ASC''',(enforce_at,at))
    for operation in found:
        sequence = operation['sequence']
        head = max(head,sequence)
        identifier = operation['target']
        entity = catalog.rows.get(identifier)
        if entity is None:
            continue
        category = operation['event_type']
        permanent = category in ('block','resume','access')
        if not permanent and entity['revision'] != operation['revision']:
            continue
        if identifier not in by_target:
            by_target[identifier] = Signal()
        state = by_target[identifier]
        values = decode(operation['report'])
        if category == 'resume':
            state.blocked = False
        elif category == 'block':
            state.blocked = True
        elif category == 'access':
            state.audience = tuple(values['roles'])
        else:
            observed = operation['observed_at']
            if category == 'reading':
                state.reading = {'observed_at':observed,**{key:item for key,item in values.items() if key != 'observed_at'}}
            else:
                retain(state,category,values,observed,at)
    return LiveView(catalog.number,head,by_target)
