import os, sqlite3, json, secrets
from contextlib import contextmanager
# Package-qualified imports and centralized default DB path for the src/ layout.
from zamp_ap.paths import DEFAULT_DB
from zamp_ap.procurement import seeded

@contextmanager
def transaction():
    url=os.getenv('DATABASE_URL')
    if url:
        import psycopg
        db=psycopg.connect(url)
    else:
        # Anchor the default SQLite path to the repo root rather than the caller's CWD.
        db=sqlite3.connect(os.getenv('AP_DB',str(DEFAULT_DB)),timeout=20)
        db.execute('BEGIN IMMEDIATE')
    try:
        def query(sql,*args):
            return db.execute(sql.replace('?','%s') if url else sql,args)
        yield query
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally: db.close()

def initialize():
    with transaction() as q:
        q('CREATE TABLE IF NOT EXISTS spaces (id TEXT PRIMARY KEY, body TEXT NOT NULL)')
        q('CREATE TABLE IF NOT EXISTS documents (space TEXT, hash TEXT, pdf BYTEA NOT NULL, PRIMARY KEY(space,hash))')

@contextmanager
def workspace(sid):
    with transaction() as q:
        q("INSERT INTO spaces VALUES (?,?) ON CONFLICT DO NOTHING",sid,'{}')
        lock=' FOR UPDATE' if os.getenv('DATABASE_URL') else ''
        raw=q("SELECT body FROM spaces WHERE id=?"+lock,sid).fetchone()[0]
        state=json.loads(raw) or dict(data=seeded(),dataset='Synthetic procurement',version=1,posted=[],runs={},requests={},reviewer='Demo AP · '+secrets.token_hex(3))
        yield state,q
        updated=json.dumps(state)
        if updated!=raw: q('UPDATE spaces SET body=? WHERE id=?',updated,sid)

def document(sid,digest):
    with transaction() as q:
        return bytes(q("SELECT pdf FROM documents WHERE space=? AND hash=?",sid,digest).fetchone()[0])

def list_spaces():
    """Return all workspace IDs so background retry/recovery covers both Central and Demo spaces."""
    with transaction() as q:
        return [row[0] for row in q("SELECT id FROM spaces").fetchall()]

