from collections import Counter, defaultdict
from math import log1p
import re
import unicodedata


UNIT = re.compile(r'[\u3400-\u9fff]+|[^\W_]+', re.UNICODE)


def searchable(value):
    return unicodedata.normalize('NFKC', value).casefold()


def fragments(value):
    bits = []
    for word in UNIT.findall(searchable(value)):
        bits.append(word)
        if all('\u3400' <= ch <= '\u9fff' for ch in word):
            bits.extend(word[i:i+2] for i in range(len(word) - 1))
    return bits


from collections import defaultdict


class Postings:
    def __init__(self, rows):
        self.documents, self.display, self.tags = {}, {}, {}
        self.collections = {}
        self.collections_by_fragment = defaultdict(set)
        for value in rows:
            identifier = value['key']
            lines = tuple(searchable(value[prop]) for prop in ('label','body'))
            attached_tags = tuple(map(searchable,value['tags']))
            tag_and_label = frozenset(part for text in (lines[0],*attached_tags) for part in fragments(text))
            body_terms = frozenset(fragments(lines[1]))
            self.documents[identifier], self.display[identifier] = value, lines
            self.tags[identifier] = attached_tags
            self.collections[identifier] = tag_and_label, body_terms
            for word in tag_and_label|body_terms:
                self.collections_by_fragment[word].add(identifier)

    def lexical(self, query, eligible):
        asked = set(part for term in query for part in fragments(term))
        matched = set()
        for symbol in asked:
            matched |= self.collections_by_fragment.get(symbol,set())
        matching = {}
        total = max(1,len(self.collections))
        for candidate in matched & eligible:
            headline, description = self.collections[candidate]
            all_terms = headline | description
            shared = asked & all_terms
            rates = ((total-len(self.collections_by_fragment[token])+1)/total for token in sorted(shared))
            rare_weight = sum(rates)
            breadth = len(shared)/len(asked)
            precision = len(shared)/max(1,len(all_terms))
            anchored = len(asked & headline)
            matching[candidate] = rare_weight + 2*breadth + precision + anchored / 2
        return matching

    def eligible(self, negative):
        denied = {name for name, fields in self.display.items()
                  if any(any(term in field for field in (*fields, *self.tags[name])) for term in negative)}
        return self.documents.keys() - denied

    def matched(self, name, terms):
        title, detail = self.display[name]
        return tuple(term for term in terms if term in title or term in detail or term in self.tags[name])

    def secondary(self, terms, eligible):
        cited = {}
        for identifier in eligible:
            label, detail = self.display[identifier]
            found = [point for word in terms if (point := detail.find(word)) >= 0]
            if found:
                found.sort()
                concentration = (len(found)*2)/(1+found[-1]-found[0])
                cited[identifier] = concentration + 2*sum(word in label for word in terms)
        return cited


def rank_fuse(channels, cap):
    ledger = defaultdict(list)
    for label, raw in channels.items():
        ranked = sorted((name for name in raw if raw[name] > 0), key=lambda name: (-raw[name], name))
        for rank, name in enumerate(ranked[:cap], 1):
            ledger[name].append((label, 1.0 / (28 + rank)))
    return {name: (sum(score for _, score in evidence), tuple(lane for lane, _ in evidence))
            for name, evidence in ledger.items()}


from collections import defaultdict


def build_facets(postings, candidates):
    inverted = defaultdict(set)
    for identity in candidates:
        attributes = postings.documents[identity]['fields']
        for facet in ('age_band', 'arm', 'campaign'):
            profile = attributes[facet]
            values = profile if isinstance(profile,(list,tuple)) else (profile,)
            for choice in values:
                normalized = searchable(str(choice))
                inverted[normalized].add((identity,facet))
    return inverted


def domain_lane(postings, intent, candidates):
    pairs = build_facets(postings,candidates)
    explicit = intent.facts.get('branch')
    exact = searchable(str(explicit)) if explicit is not None else None
    ranked = Counter()
    if exact:
        for identity, facet in pairs.get(exact,()):
            ranked[identity] += 4 if facet=='branch' else 2
    for location, records in sorted(pairs.items()):
        hits = sum(phrase in location for phrase in intent.positive)
        if hits == 0:
            continue
        for ident,_ in records:
            ranked[ident] += hits / len(records)
    return ranked
