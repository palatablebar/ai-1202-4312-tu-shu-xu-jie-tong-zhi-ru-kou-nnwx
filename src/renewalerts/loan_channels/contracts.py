from dataclasses import dataclass
from typing import Any

from ..primitives import Problem, integer, key, record, text, vector, words


@dataclass(frozen=True)
class Listing:
    key: str
    revision: int
    label: str
    body: str
    market: str
    group: str
    opens: int
    closes: int
    audience: tuple[str, ...]
    tags: tuple[str, ...]
    fields: dict[str, Any]
    withdraw: bool = False

    def envelope(self):
        return dict(key=self.key,revision=self.revision,label=self.label,body=self.body,
                    market=self.market,group=self.group,opens=self.opens,closes=self.closes,
                    audience=list(self.audience),tags=list(self.tags),fields=self.fields,withdraw=self.withdraw)

    @classmethod
    def read(cls, raw, market):
        row = record(raw,'row')
        identifying = {'key':key(row.get('key'),'key'),'revision':integer(row.get('revision'),'revision',1)}
        if row.get('withdraw') is True:
            if len(row)!=3:
                raise Problem('WITHDRAW_MUST_BE_BARE')
            return cls(**identifying,label='',body='',market=market,group='',opens=0,closes=0,
                       audience=(),tags=(),fields={},withdraw=True)
        if row.get('withdraw',False) is not False:
            raise Problem('BOOLEAN_REQUIRED','withdraw')
        access = row.get('audience',['reader','reviewer'])
        audience = words(access,'audience',4)
        published = frozenset(('reader','reviewer','operator','all'))
        if not audience or not published.issuperset(audience):
            raise Problem('UNKNOWN_AUDIENCE','audience')
        start = integer(row.get('opens'),'opens')
        end = integer(row.get('closes'),'closes',1)
        if end<=start:
            raise Problem('EMPTY_INTERVAL','closes')
        arrived = key(row.get('market'),'market')
        if arrived!=market:
            raise Problem('FOREIGN_MARKET','market')
        facts = record(row.get('fields'),'fields')
        if len(facts)>30:
            raise Problem('TOO_MANY_FIELDS','fields')
        title = text(row.get('label'),'label',100)
        body = text(row.get('body'),'body',1600)
        group = key(row.get('group'),'group')
        return cls(**identifying,label=title,body=body,market=market,group=group,opens=start,closes=end,
                   audience=audience,tags=words(row.get('tags',[]),'tags',18),fields=facts)


@dataclass(frozen=True)
class ImportRequest:
    batch: str
    rows: tuple

    @classmethod
    def read(cls, raw):
        return cls(key(raw.get('batch'), 'batch'), tuple(vector(raw.get('rows'), 'rows', 400)))
