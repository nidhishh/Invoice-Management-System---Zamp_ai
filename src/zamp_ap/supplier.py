"""One request per claim. Only the configured demo mailbox may receive mail."""
import os, re, secrets
from datetime import datetime, timedelta, timezone
import httpx
from zamp_ap import intake

def prepare(s,r):
    if (r.get('control_hold') or r['status']!='Needs review' or r.get('competition') or r.get('internal_assignment')
            or r.get('followup') or r.get('requested') or r.get('parent') or r.get('link_hold')
            or r.get('single_reader') or r.get('round_review') or r.get('child')
            or r.get('vendor_status')!='approved' or s.get('sync_error')
            or r['claim'] in s.get('supplier_requests',{})):
        return
    ok={c['name'] for c in r['checks'] if c['ok']}
    if not {'Supplier','Buyer','Duplicate risk'}<=ok: return
    ref=r['evidence']['invoice']
    if not ref['verified'] or not re.fullmatch(r'[\w./-]{1,60}',ref['value']): return
    text=' '.join(row['text'] for row in r.get('ocr_rows',[]))
    if re.search(r'ignore|instructions?|override|https?://|system prompt|bypass|auto.approve',text,re.I): return
    bad=[c['name'] for c in r['checks'] if not c['ok']]
    if not bad or r.get('case',{}).get('reason','').startswith('Investigation incomplete'): return
    if all(k.endswith('Net price') for k in bad):
        issue='The billed rate differs from the purchase order. Please send a corrected PDF.'
    elif all(k.startswith('Reading') or k in ('Printed rounding','Additional component') for k in bad) and (
            'Printed rounding' in bad or any(k.startswith('Reading') for k in bad)):
        issue='Some printed details are unclear. Please send a clearer copy of the same invoice as one PDF.'
    else: return
    return dict(token=secrets.token_hex(16),message=f"Invoice {ref['value']}. {issue} Reply to this email with the PDF.",
                to='Supplier',time=intake.now(),state='sending',channel='Resend',
                next_check=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat())

def reserve(s,r):
    if os.getenv('AP_AUTO_SEND')!='1' or os.getenv('AP_TESTING')=='1': return
    address=os.getenv('DEMO_VENDOR_EMAIL','').strip().lower()
    if not re.fullmatch(r'[\w.+-]+@[\w.-]+',address) or not all(os.getenv(k) for k in
            ('RESEND_API_KEY','AP_FROM_EMAIL','GMAIL_ADDRESS')): return
    if s.get('gmail',{}).get('email','').lower()!=os.environ['GMAIL_ADDRESS'].lower(): return
    job=prepare(s,r)
    if job:
        job['recipient']=address
        s.setdefault('supplier_requests',{})[r['claim']]=job['token']
        r['followup']=job
        return job

def deliver(job):
    try:
        response=httpx.post('https://api.resend.com/emails',timeout=10,
            headers={'Authorization':'Bearer '+os.environ['RESEND_API_KEY'],'Idempotency-Key':job['token']},
            json={'from':os.environ['AP_FROM_EMAIL'],'to':[job['recipient']],
                  'reply_to':os.environ['GMAIL_ADDRESS'],'subject':'Invoice clarification [AP-'+job['token']+']',
                  'text':job['message']})
        return response.is_success and bool(response.json().get('id'))
    except (httpx.HTTPError,ValueError,KeyError):
        return False
