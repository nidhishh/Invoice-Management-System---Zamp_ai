"""Server-selected sources only. An invalid refresh blocks posting without replacing the last valid snapshot."""
import os, sqlite3, threading
from datetime import datetime, timezone
from pathlib import Path
# Package-qualified imports under zamp_ap.
from zamp_ap.procurement import columns, validate, imported, key, receipt
from zamp_ap.advances import remaining
from zamp_ap.rules import refresh
from zamp_ap.storage import workspace

CENTRAL='central-ap'

def source_name():
    if os.getenv('PROCUREMENT_XLSX'): return 'Connected Excel'
    if os.getenv('PROCUREMENT_SQL'): return 'Connected SQL'
    return None

def fetch():
    path=os.getenv('PROCUREMENT_XLSX')
    url=os.getenv('PROCUREMENT_SQL')
    if path and url: raise ValueError('Select one procurement source')
    if path:
        file=Path(path)
        if file.stat().st_size>12_000_000: raise ValueError('Workbook too large')
        return imported({'connected.xlsx':file.read_bytes()},[])
    if not url: raise ValueError('No source')
    if url.startswith('sqlite:///'):
        db=sqlite3.connect(Path(url[10:]).resolve().as_uri()+'?mode=ro',uri=True)
        db.execute('BEGIN')
    else:
        import psycopg
        db=psycopg.connect(url,connect_timeout=8)
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        db.execute("SET LOCAL statement_timeout='10s'")
    try:
        tables={}
        for name,cols in columns.items():
            names=cols.split()
            fields=', '.join(names)
            # Table and column names are constants from the input contract.
            rows=db.execute(f'SELECT {fields} FROM {name} ORDER BY {fields} LIMIT 5001').fetchall()
            tables[name]=[names,*rows]
        return validate(tables)
    finally:
        db.close()

def install(s,data,label,trusted=True,provenance='workbook_import'):
    # Package-qualified import for balance validation before installing a snapshot.
    import re
    from zamp_ap.procurement import balances
    balances(data,s['posted'])
    remaining(s,data)
    for table,lookup in [('PO_Lines',key),('Receipts',receipt)]:
        old={lookup(x):x for x in s['data'][table]}
        new={lookup(x):x for x in data[table]}
        for a in s['posted']:
            k=lookup(a)
            for col in ('unit','item_code','buyer_id','net_rate','tax_rate'):
                if old[k].get(col)!=new[k].get(col): raise ValueError('Posted allocation basis changed')
    if s['data']!=data or s['dataset']!=label:
        s.update(data=data,version=s['version']+1,dataset=label)
    # Preserve pending onboarding requests separately from the authoritative Vendor Master across every refresh.
    # Reconcile a pending request ONLY when a trusted import includes that GSTIN with status='approved'.
    pending=s.setdefault('pending_vendors',{})
    if trusted and pending:
        approved_by_gst={
            re.sub(r'[^A-Z0-9]','',str(v.get('identity_reference') or '').upper()):v
            for v in data.get('Vendors',[])
            if str(v.get('status') or '').lower()=='approved'
        }
        now_iso=datetime.now(timezone.utc).isoformat()
        for gstin in list(pending.keys()):
            vendor=approved_by_gst.get(gstin)
            if not vendor:
                continue
            req=pending.pop(gstin)
            s.setdefault('reconciled_vendors',[]).append(dict(
                identity_reference=gstin,legal_name=vendor['legal_name'],
                vendor_id=vendor['vendor_id'],requested_at=req.get('requested_at'),
                approved_at=now_iso,source=label,provenance=provenance,
            ))
            # Annotate open runs waiting on this GSTIN so the audit trail documents the independent approval.
            for run in s.get('runs',{}).values():
                if run.get('status')!='Needs review':
                    continue
                ev_id=re.sub(r'[^A-Z0-9]','',str((run.get('evidence') or {}).get('identity',{}).get('value') or '').upper())
                if ev_id==gstin or run.get('claim')==req.get('claim_id'):
                    run.setdefault('events',[]).append([
                        now_iso,
                        f"Vendor {vendor['legal_name']} ({gstin}) approved in authoritative Vendor Master ({label} · {provenance}) — rechecking invoice"
                    ])

_refresh_lock=threading.Lock()

def sync(sid=None):
    if sid is None: sid=CENTRAL
    with _refresh_lock:
        _sync(sid)

def _sync(sid):
    label=source_name()
    if not label: return
    try:
        data=fetch()
        with workspace(sid) as (s,_):
            install(s,data,label,trusted=True,provenance='connected_source')
            s['last_sync']=datetime.now(timezone.utc).isoformat()
            s.pop('sync_error',None)
            refresh(s)
    except Exception as exc:
        with workspace(sid) as (s,_):
            s['sync_error']=f'{label} unavailable or invalid ({type(exc).__name__}). Check the source and refresh.'
            refresh(s)

