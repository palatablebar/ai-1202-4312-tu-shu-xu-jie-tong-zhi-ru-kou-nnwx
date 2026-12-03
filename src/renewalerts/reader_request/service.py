from .contracts import SearchTerms
from .rewrite import expand, extract_focus, signed_terms
from ..primitives import Problem, key


ELLIPSIS = ('','呢','那这个呢','还有呢','同前','同一项','what about it')


def follow_step(frame, previous, latest):
    if not frame.follows:
        return None
    if frame.follows==frame.request:
        raise Problem('SELF_REFERENCE','follows',409)
    if previous is not None:
        if previous['edition']<=latest:
            return previous['question'] if frame.question.casefold() in ELLIPSIS else None
        raise Problem('FOLLOW_UP_EDITION_MISMATCH','follows',409)
    raise Problem('UNKNOWN_PREVIOUS_REQUEST','follows',404)


def prepare(frame, edition, previous=None):
    restored = follow_step(frame,previous,edition.number)
    shown = frame.question if restored is None else restored
    if shown=='':
        raise Problem('EMPTY_SEARCH','query')
    stripped, options = extract_focus(shown,frame.facts)
    default = options.get('locale','any')
    rendered, hits = expand(stripped,edition.aliases,key(default,'locale'),frame.at)
    groups = signed_terms(rendered)
    return SearchTerms(edition.number,edition.stamp,shown,rendered,*groups,hits,restored is not None,options)
