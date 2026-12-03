from .contracts import Edition, alias_entries
from .reconcile import apply_changes, recover_rows, summarize_change
from ..primitives import Problem, decode, fingerprint, integer, stable


def head(connection, sequence=None):
    version = sequence
    if version is None:
        version, = connection.execute('SELECT active FROM serving_head WHERE singleton=1').fetchone()
    if version == 0:
        return Edition()
    fact = connection.execute('SELECT stamp,payload,written_at FROM serving_editions WHERE sequence = ?', (version,)).fetchone()
    if fact is None:
        raise Problem('NO_SUCH_EDITION','edition',404)
    body = decode(fact['payload'])
    return Edition(version,fact['stamp'],fact['written_at'],body['rows'],tuple(body['aliases']),body['tombstones'],body['scoped'])


def write_move(connection, expected, checkpoint, document, operation, clock, outcome):
    base = integer(expected,'expected')
    if base != checkpoint.number:
        raise Problem('EDITION_ADVANCED','expected',409)
    stamp = fingerprint(document)
    if outcome.get('restored_from') is None and checkpoint.stamp == stamp:
        raise Problem('EMPTY_EDITION',status=409)
    successor = base+1
    connection.execute('INSERT INTO serving_editions VALUES (?,?,?,?,?,?)',
                       (successor,base,stamp,stable(document),operation,clock))
    connection.execute('UPDATE serving_head SET active=? WHERE singleton=1',(successor,))
    outcome.update(edition=successor,parent=base,stamp=stamp,records=len(document['rows']))
    return outcome


def release(connection, expected, incoming, aliases, source, at):
    pointer = head(connection)
    if pointer.number != integer(expected,'expected'):
        raise Problem('EDITION_ADVANCED','expected',409)
    offered = alias_entries(aliases) if aliases is not None else pointer.aliases
    table,tombstones,scope,changes,skips = apply_changes(pointer,incoming)
    state = {'aliases':offered,'rows':table,'tombstones':tombstones,'scoped':scope}
    audit = dict(changed=changes,unchanged=skips,impact=summarize_change(pointer.rows,table))
    return write_move(connection,expected,pointer,state,source,at,audit)


def restore(connection, expected, target, at):
    current = head(connection)
    if current.number != integer(expected,'expected'):
        raise Problem('EDITION_ADVANCED','expected',409)
    prior = head(connection,integer(target,'target',1))
    if prior.number >= current.number:
        raise Problem('TARGET_MUST_BE_OLDER','target',409)
    requested, withdrawn, access = recover_rows(current,prior)
    rowset = dict(rows=requested,aliases=prior.aliases,tombstones=withdrawn,scoped=access)
    audit = dict(restored_from=prior.number,suppressed=sorted(set(prior.rows).difference(requested)),
                 impact=summarize_change(current.rows,requested))
    return write_move(connection,expected,current,rowset,f'restore:{prior.number}',at,audit)


def history(connection, cap):
    limit = range(cap)
    rows = connection.execute('SELECT sequence,parent,stamp,source,written_at FROM serving_editions ORDER BY sequence DESC')
    return [dict(i) for _,i in zip(limit, rows)]
