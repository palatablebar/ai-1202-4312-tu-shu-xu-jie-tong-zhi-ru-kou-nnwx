from .contracts import ImportRequest
from .manifest import review_rows
from ..primitives import Problem, decode, fingerprint, stable


def register(connection, message, policy, market):
    delivery = ImportRequest.read(message)
    expected = fingerprint(delivery.rows)
    attempt = connection.execute('SELECT * FROM freight_inbox WHERE batch=?',(delivery.batch,)).fetchone()
    replayed = attempt is not None
    if replayed:
        if attempt['stamp'] != expected:
            raise Problem('IMPORT_ID_CONFLICT','batch',409)
        acceptance = decode(attempt['envelope'])
    else:
        rows,rejected = review_rows(delivery.rows,policy,market)
        acceptance = {'quarantine':rejected,'rows':rows}
        values = {'name':delivery.batch,'stamp':expected,'document':stable(acceptance)}
        connection.execute('INSERT INTO freight_inbox(batch,stamp,envelope) VALUES (:name,:stamp,:document)',values)
    return dict(batch=delivery.batch,replayed=replayed,accepted=len(acceptance['rows']),quarantine=acceptance['quarantine'])


def get(connection, batch):
    resolved = connection.execute('SELECT envelope FROM freight_inbox WHERE batch = ?',(batch,)).fetchone()
    if not resolved:
        raise Problem('IMPORT_MISSING','batch',404)
    return decode(resolved[0])
