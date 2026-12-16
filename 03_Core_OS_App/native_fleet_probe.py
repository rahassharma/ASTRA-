"""Local-test-only SQL compatibility probe, NOT a production storage adapter.

This deliberately does not wire Fleet to native storage. It is used to discover
SQL and behavior gaps against a disposable PostgreSQL service. It provides no
production concurrency, migration, privilege, retry, or error-handling contract.
"""
from contextlib import closing, contextmanager
import re
from urllib.parse import urlsplit
import psycopg


def sql_parameters(query):
    """Translate DB-API qmark parameters without replacing quoted question marks."""
    out=[]; i=0; quote=None
    while i<len(query):
        c=query[i]
        if quote:
            out.append('%%' if c=='%' else c)
            if c==quote:
                if i+1<len(query) and query[i+1]==quote:
                    out.append(quote);i+=1
                else:quote=None
        elif c in ("'",'"'):
            quote=c;out.append(c)
        elif c=='?':out.append('%s')
        elif c=='%':out.append('%%')
        elif c=='$' or query[i:i+2] in ('--','/*'):
            raise ValueError('Unsupported SQL syntax in compatibility probe.')
        else:out.append(c)
        i+=1
    if quote:raise ValueError('Unterminated SQL literal.')
    return ''.join(out)


class Row:
    def __init__(self,names,values):self.names=names;self.values=values
    def __getitem__(self,key):
        return self.values[key] if isinstance(key,(int,slice)) else self.values[self.names.index(key)]
    def __iter__(self):return iter(self.values)
    def __len__(self):return len(self.values)
    def keys(self):return self.names


class Cursor:
    def __init__(self,cursor):self.cursor=cursor
    @property
    def rowcount(self):return self.cursor.rowcount
    def _row(self,value):
        return None if value is None else Row([d.name for d in self.cursor.description],value)
    def fetchone(self):return self._row(self.cursor.fetchone())
    def fetchall(self):return [self._row(value) for value in self.cursor.fetchall()]
    def __iter__(self):
        for value in self.cursor:yield self._row(value)


class Connection:
    def __init__(self,pg):self.pg=pg
    @property
    def in_transaction(self):
        return self.pg.info.transaction_status in (psycopg.pq.TransactionStatus.INTRANS,
                                                   psycopg.pq.TransactionStatus.INERROR)
    def _sql(self,query):
        # Legacy Core session code still uses SQLite REPLACE. No production
        # backend file is changed by this test-only compatibility probe.
        if query.strip() == 'INSERT OR REPLACE INTO core_sessions VALUES(?,?,?,?,?,?)':
            query=('INSERT INTO core_sessions VALUES(?,?,?,?,?,?) ON CONFLICT(owner) DO UPDATE SET '
                   'id=excluded.id,days=excluded.days,started=excluded.started,'
                   'collected=excluded.collected,samples=excluded.samples')
        # SQLite's -1 means no limit; PostgreSQL spells that LIMIT ALL.
        query=re.sub(r'\bLIMIT\s+-1\b','LIMIT ALL',query,flags=re.I)
        # SQLite's instr(haystack, needle) is PostgreSQL strpos(haystack, needle).
        query=re.sub(r'\binstr\s*\(', 'strpos(', query, flags=re.I)
        if re.search(r'\b(?:PRAGMA|INSERT\s+OR|REPLACE\s+INTO)\b',query,re.I):
            raise ValueError('Unsupported SQL in native compatibility probe.')
        return sql_parameters(query)
    def execute(self,query,params=()):return Cursor(self.pg.execute(self._sql(query),params))
    def executemany(self,query,params):
        cursor=self.pg.cursor();cursor.executemany(self._sql(query),params);return Cursor(cursor)


@contextmanager
def transaction(url,freeze_due,write=True):
    if urlsplit(url).hostname != 'localhost':raise ValueError('Local test database required.')
    with closing(psycopg.connect(url,sslmode='disable',connect_timeout=5)) as pg, pg:
        # Fail conflicting mutations rather than replaying an uncertain OTA.
        # Application-level retries and side effects remain unimplemented.
        pg.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
        pg.execute('SET LOCAL search_path = astra_fleet_v1, pg_catalog')
        # This probe is deliberately not safe for production writes.
        db=Connection(pg)
        if write:
            import time
            started=int(time.time());freeze_due(db,started)
        yield db
        if write:freeze_due(db,int(time.time()),started)
