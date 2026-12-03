from contextlib import contextmanager
from pathlib import Path
import sqlite3


SCHEMA = SCHEMA_VERSION = 1
SCHEMA_PATH = Path(__file__).with_name('schema.sql')


def initialize(connection):
    connection.execute('PRAGMA journal_mode=WAL').fetchone()
    existing = connection.execute('PRAGMA user_version').fetchone()[0]
    if existing > SCHEMA_VERSION:
        raise RuntimeError(f'Unsupported catalog schema {existing}; expected {SCHEMA_VERSION}')
    if existing < SCHEMA_VERSION:
        connection.executescript(SCHEMA_PATH.read_text(encoding='utf-8'))



class Store:
    def __init__(self, filename):
        self.file = Path(filename)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            initialize(connection)

    @contextmanager
    def connection(self):
        con = sqlite3.connect(self.file, timeout=8.0)
        con.row_factory = sqlite3.Row
        try:
            con.execute('PRAGMA foreign_keys=ON')
            yield con
        finally:
            con.close()

    @contextmanager
    def transaction(self, *, write=False):
        with self.connection() as con:
            con.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                yield con
            except BaseException:
                con.rollback()
                raise
            else:
                con.commit()

    def healthy(self):
        with self.connection() as conn:
            row = conn.execute('SELECT active FROM serving_head WHERE singleton=1').fetchone()
            return {'ready': True, 'edition': row['active'], 'storage': conn.execute('PRAGMA journal_mode').fetchone()[0]}
