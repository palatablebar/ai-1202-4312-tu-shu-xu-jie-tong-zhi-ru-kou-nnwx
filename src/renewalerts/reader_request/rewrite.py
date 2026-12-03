import unicodedata
from ..primitives import integer, key, real
from string import ascii_lowercase, digits
import re

from .contracts import Span, normalize_with_offsets, normalized
from ..primitives import Problem


WORDS = re.compile(r'[\u3400-\u9fff]+|[a-z0-9]+(?:[.:-][a-z0-9]+)*|[^\W_\u3400-\u9fff]+', re.UNICODE)
FILLERS = frozenset({'找', '查', '问', '看', '借', '办', '调', '配', '约', '还有呢', '同前', '呢', 'where', 'please'})


def tokens(value):
    return tuple(dict.fromkeys(word.group(0) for word in WORDS.finditer(normalized(value))
                               if word.group(0) not in FILLERS))


def literal_matches(phrase, aliases, locale, at):
    words = {(normalized(item['term']), normalized(item['target']), item['priority']*2 + (locale!='any' and locale==item['locale']))
             for item in aliases if item['locale'] in (locale,'any') and item['from'] <= at < item['until']}
    for lookup, expansion, rank in sorted(words):
        if not lookup:
            continue
        begins = 0
        while (start := phrase.find(lookup,begins)) >= 0:
            finish = start+len(lookup)
            begins = start+1
            if start > 0 and lookup[0] in ascii_lowercase+digits and phrase[start-1] in ascii_lowercase+digits:
                continue
            if finish<len(phrase) and lookup[-1] in ascii_lowercase+digits and phrase[finish] in ascii_lowercase+digits:
                continue
            yield start,finish,expansion,rank


def select_matches(options):
    from collections import defaultdict
    by_left = defaultdict(list)
    for candidate in options:
        by_left[candidate[0]].append(candidate)
    order, end = [], 0
    for position, alternatives in sorted(by_left.items()):
        if position < end:
            continue
        chosen = min(alternatives,key=lambda span:(-span[3],-span[1],span[2]))
        order.append(chosen)
        end = chosen[1]
    return order


def expand(raw, aliases, locale, at):
    normalized_text, offsets = normalize_with_offsets(raw)
    excluded = {pos for clause in re.finditer(r'(?<![^\s；;,，、])(?:[-!]|排除:)[^\s；;,，、]+',normalized_text)
                for pos in range(clause.start(),clause.end())}
    profiled = [row for row in literal_matches(normalized_text,aliases,locale,at)
                if excluded.isdisjoint(range(row[0],row[1]))]
    evidence = []
    for left,right,term,rank in select_matches(profiled):
        span = (offsets[left][0],offsets[right-1][1])
        if evidence and span[0] < evidence[-1].stop:
            continue
        evidence.append(Span(*span,raw[slice(*span)],term,rank))
    dispatched = raw
    for token in reversed(evidence):
        dispatched = dispatched[:token.start]+' '+token.replacement+' '+dispatched[token.stop:]
    result = ' '.join(dispatched.split())
    if len(result)>640:
        raise Problem('QUERY_EXPANSION_TOO_LARGE')
    return result,tuple(evidence)


def signed_terms(raw):
    paths = {True:[],False:[]}
    for split in re.split('[，；、,;\\s]+', raw):
        if split.startswith('排除:'):
            pieces, deny = split[3:],True
        else:
            pieces = split.lstrip('!-')
            deny = pieces != split
        paths[deny].extend(tokens(pieces))
    return tuple(dict.fromkeys(paths[False])),tuple(dict.fromkeys(paths[True]))

INLINE_FOCUS = re.compile(r'(?<!\S)分馆=([^，；、,;\s]+)')


def extract_focus(body, facts):
    qualifier = None
    filtered = dict(facts)
    for occurrence in INLINE_FOCUS.finditer(body):
        value = unicodedata.normalize('NFKC',occurrence[1])
        try:
            parsed = key(value, 'branch')
        except (ValueError, OverflowError):
            raise Problem('INVALID_INLINE_BRANCH', 'branch') from None
        if qualifier is not None and qualifier != parsed:
            raise Problem('CONFLICTING_INLINE_BRANCH', 'branch')
        qualifier = parsed
    if qualifier is not None:
        if 'branch' in filtered and filtered['branch'] != qualifier:
            raise Problem('CONFLICTING_INLINE_BRANCH', 'branch')
        filtered['branch'] = qualifier
    masked = INLINE_FOCUS.sub(lambda match: ' '*len(match[0]),body)
    return masked, filtered
