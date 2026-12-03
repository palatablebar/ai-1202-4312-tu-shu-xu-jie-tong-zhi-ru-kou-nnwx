from dataclasses import dataclass, field

from ..primitives import Problem, integer, key, text, vector


@dataclass(frozen=True)
class Edition:
    number: int = 0
    stamp: str = 'empty'
    written_at: int = 0
    rows: dict = field(default_factory=dict)
    aliases: tuple = ()
    tombstones: dict = field(default_factory=dict)
    scoped: dict = field(default_factory=dict)

    def payload(self):
        return {'rows': self.rows, 'aliases': list(self.aliases),
                'tombstones': self.tombstones, 'scoped': self.scoped}


from collections import defaultdict
import unicodedata


def read_phrase(candidate):
    if not isinstance(candidate,dict):
        raise Problem('ALIAS_OBJECT_REQUIRED','aliases')
    normalized = {'term':text(candidate.get('term'),'term',70),'target':text(candidate.get('target'),'target',70),
                  'locale':key(candidate.get('locale','any'),'locale'),'priority':integer(candidate.get('priority',0),'priority',0,100)}
    opening = integer(candidate.get('from',0),'from')
    stop = integer(candidate.get('until',4_102_444_800),'until')
    if stop <= opening:
        raise Problem('EMPTY_ALIAS_WINDOW','aliases')
    normalized.update({'from':opening,'until':stop})
    return normalized


def alias_entries(data):
    ordered = tuple(map(read_phrase,vector(data,'aliases',80)))
    active = defaultdict(list)
    for word in ordered:
        scope = (unicodedata.normalize('NFKC',word['term']).casefold(),word['locale'],word['priority'])
        active[scope] += [(word['from'],1),(word['until'],-1)]
    for timestamps in active.values():
        concurrency = 0
        for instant,delta in sorted(timestamps):
            concurrency += delta
            if concurrency>1:
                raise Problem('OVERLAPPING_ALIASES','aliases')
    return ordered
