"""Read-only evidence for the synthetic hosted acceptance run."""
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
# Resolve sample PDF hashes from the centralized repo-root path.
from zamp_ap.paths import SAMPLES_DIR

def evidence(state, source, postgres, ocr, model):
    now=datetime.now(timezone.utc)
    def recent(timestamp,seconds):
        if not timestamp: return False
        return 0<=(now-datetime.fromisoformat(timestamp)).total_seconds()<=seconds
    gmail=state.get('gmail',{})
    seen=state.get('mail_seen',{})
    def email_run(name,status):
        digest=sha256((SAMPLES_DIR/f'INV-{name}.pdf').read_bytes()).hexdigest()
        found=[]
        for r in state['runs'].values():
            mail=r.get('mail',{})
            if r['hash']!=digest or r['id'] not in seen.get(mail.get('message'),[]): continue
            if r['status']!=status or r.get('reader')!='Gemini' or not r.get('decision',{}).get('actor'): continue
            if not r.get('connected_source') or not mail.get('thread'): continue
            if r['evidence']['invoice']['value']!='INV-'+name.split('-unfamiliar')[0]: continue
            found.append(r)
        return found[0] if len(found)==1 else None
    def posted(r,po,receipt,qty,gross):
        if not r: return False
        rows=[a for a in state['posted'] if a['claim_id']==r['claim']]
        if len(rows)!=1: return False
        a=rows[0]
        return (a['invoice_number']==r['evidence']['invoice']['value'] and a['po_id']==po
                and a['receipt_id']==receipt and Decimal(a['qty'])==qty and Decimal(a['gross'])==gross
                and a['approved_at']==r['decision']['time'])
    clean=email_run('45-unfamiliar','Approved')
    old=email_run('44','Rejected')
    new=email_run('44-R1','Approved')
    return {
        'PostgreSQL connected':postgres,
        'Gemini configured and Tesseract available':bool(model and ocr),
        'Gmail watch active and inbox synced in the last five minutes':bool(
            gmail.get('expires',0)>now.timestamp() and recent(gmail.get('last_sync'),300)
            and not state.get('mail_error')),
        'Verified push received in the last day':recent(state.get('last_push'),86400),
        'Purchasing source synced in the last three minutes':bool(source and not state.get('sync_error')
            and recent(state.get('last_sync'),180)),
        'INV-45 received by email and posted once against PO-C':bool(clean and not clean.get('parent')
            and posted(clean,'PO-C','DC-719',6,14160)),
        'INV-44 rejected and corrected reply posted once against PO-A':bool(
            old and new and old.get('verified_overcharge') and old['claim']==new['claim']
            and old.get('child')==new['id'] and new['parent']==old['id']
            and old['mail']['thread']==new['mail']['thread']
            and old['mail']['sender'] and old['mail']['sender']==new['mail']['sender']
            and old['mail']['message']!=new['mail']['message']
            and posted(new,'PO-A','R-A',10,11800))
    }


# Offline CLI test runner now lives in scripts/release_checks.py to keep runtime code clean.
