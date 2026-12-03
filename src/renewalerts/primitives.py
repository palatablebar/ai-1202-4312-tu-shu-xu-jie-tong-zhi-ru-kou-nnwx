from dataclasses import dataclass
from hashlib import sha256
import json
import math
import re
from time import time


class Problem(ValueError):
    def __init__(self, code, field=None, status=400):
        self.code = code
        self.field = field
        self.status = status
        super().__init__(code if field is None else f'{code}: {field}')

    def response(self):
        result = {'error': self.code}
        if self.field is not None:
            result['field'] = self.field
        return result


def record(value, field):
    if not isinstance(value, dict):
        raise Problem('OBJECT_REQUIRED', field)
    return value


def vector(value, field, limit=256):
    if not isinstance(value, list) or len(value) > limit:
        raise Problem('LIST_REQUIRED_OR_TOO_LARGE', field)
    return value


def text(value, field, limit=160, *, blank=False):
    if not isinstance(value, str) or len(value) > limit:
        raise Problem('TEXT_REQUIRED_OR_TOO_LONG', field)
    value = value.strip()
    if (not value and not blank) or '\x00' in value or any(0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise Problem('INVALID_TEXT', field)
    return value


def key(value, field):
    value = text(value, field, 96)
    if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]*', value) is None:
        raise Problem('INVALID_IDENTIFIER', field)
    return value


def integer(value, field, minimum=0, maximum=4_102_444_800):
    if type(value) is not int or not minimum <= value <= maximum:
        raise Problem('INTEGER_OUT_OF_RANGE', field)
    return value


def real(value, field, minimum=-1e9, maximum=1e9):
    if type(value) not in (float, int) or not minimum <= value <= maximum or not math.isfinite(value):
        raise Problem('NUMBER_OUT_OF_RANGE', field)
    return float(value)


def words(value, field, cap=20):
    return tuple(dict.fromkeys(text(word, field, 80) for word in vector(value, field, cap)))


def moment(value=None):
    return int(time()) if value is None else integer(value, 'at')


def stable(document):
    return json.dumps(document, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))


def fingerprint(document):
    return sha256(stable(document).encode()).hexdigest()


def decode(payload):
    def no_duplicates(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise Problem('DUPLICATE_JSON_KEY', name)
            result[name] = value
        return result

    def no_constant(constant):
        raise Problem('NON_FINITE_JSON_NUMBER', constant)

    def finite_float(source):
        number = float(source)
        if not math.isfinite(number):
            return no_constant(source)
        return number

    try:
        value = json.loads(payload, object_pairs_hook=no_duplicates, parse_constant=no_constant, parse_float=finite_float)
        stable(value).encode()
        return value
    except (ValueError, UnicodeDecodeError, RecursionError) as error:
        if isinstance(error, Problem):
            raise
        raise Problem('INVALID_JSON') from None


@dataclass(frozen=True)
class Principal:
    name: str
    role: str
    market: str

    def permits(self, audience):
        return self.role == 'operator' or self.role in audience or 'all' in audience


@dataclass(frozen=True)
class RequestFrame:
    actor: Principal
    question: str
    request: str
    at: int
    size: int
    facts: dict
    follows: str | None

    @classmethod
    def read(cls, message, actor):
        prior = message.get('follows')
        facts = record(message.get('facts', {}), 'facts')
        if len(facts) > 32:
            raise Problem('TOO_MANY_FACTS')
        return cls(
            actor,
            text(message.get('query'), 'query', 280, blank=prior is not None),
            key(message.get('request'), 'request'),
            moment(message.get('at')),
            integer(message.get('limit', 5), 'limit', 1, 20),
            facts,
            key(prior, 'follows') if prior is not None else None,
        )
