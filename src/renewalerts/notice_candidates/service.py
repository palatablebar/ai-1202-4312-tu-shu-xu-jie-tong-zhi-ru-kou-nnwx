from functools import lru_cache

from .contracts import Hit, Retrieval, visible_listing
from .postings import Postings, domain_lane, rank_fuse
from ..primitives import Problem, decode, stable


@lru_cache(maxsize=12)
def _index(edition_stamp, corpus_stamp):
    return Postings(decode(corpus_stamp))


def retrieve(intent, edition, frame, live):
    if (intent.edition, intent.stamp) != (edition.number, edition.stamp) or live.edition != edition.number:
        raise Problem('RETRIEVAL_VERSION_CHANGED', status=409)
    rows = [row for name, row in sorted(edition.rows.items())
            if visible_listing(row, frame.actor, frame.at, live.states.get(name))]
    if not intent.positive or not rows:
        return Retrieval(edition.number, edition.stamp, (), len(rows), {'lexical': 0, 'anchor': 0, 'domain': 0})
    postings = _index(edition.stamp, stable(rows))
    eligible = postings.eligible(intent.excluded)
    channels = {'lexical': postings.lexical(intent.positive, eligible),
                'anchor': postings.secondary(intent.positive, eligible)}
    recognized = set().union(*(lane.keys() for lane in channels.values()))
    channels['domain'] = domain_lane(postings, intent, recognized)
    pool = rank_fuse(channels, max(16, frame.size * 4))
    seen = sorted(pool, key=lambda name: (-pool[name][0], name))
    return Retrieval(edition.number, edition.stamp, tuple(
        Hit(postings.documents[name], pool[name][0], pool[name][1], postings.matched(name, intent.positive), edition.number)
        for name in seen), len(rows), {label: len(items) for label, items in channels.items()})


def cache_status():
    return _index.cache_info()
