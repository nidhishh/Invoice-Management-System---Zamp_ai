"""Policy routing, reversible ledger decisions and export. Caller holds the workspace lock."""
import os, csv, hashlib, io, json
from datetime import datetime, timezone, timedelta
# Package-qualified imports and centralized samples path for the src/ layout.
from zamp_ap.paths import SAMPLES_DIR
from zamp_ap.procurement import D, balances, money
from zamp_ap.rules import refresh, cash, internal_issue, routing_verified, receipt_gap
from zamp_ap import advances

DEFAULTS=dict(strict=False,limit=25000,finance=100000)
FIN='Finance Approver'

def human_only():
    return os.getenv('AP_REQUIRE_HUMAN_APPROVAL','1')!='0'

def policy(s):
    p={**DEFAULTS,**s.get('policy',{})}
    # Respect optional AP_APPROVAL_LIMIT_INR env default for the AP -> Finance Manager threshold.
    env_cap=os.getenv('AP_APPROVAL_LIMIT_INR','').strip()
    if 'finance' not in s.get('policy',{}) and env_cap.isdigit():
        p['finance']=int(env_cap)
    if human_only(): p['strict']=True
    return p

def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')

def field(r,k):
    return r.get('evidence',{}).get(k,{}).get('value','')

def gross(r):
    try: return money(field(r,'gross'))
    except (ArithmeticError,ValueError): return 0

def authority(s,r):
    # Maker-Checker routing: Ready bills above the AP limit route to Finance Manager.
    return 'Finance Manager' if gross(r)>policy(s)['finance']*100 else 'AP executive'

def eligible(s,r):
    p=policy(s)
    return (not p['strict'] and r['status']=='Ready' and r.get('alloc') and not r['competition']
            and not r.get('manual_only') and not r.get('single_reader',True)
            and not r.get('followup') and not s.get('sync_error')
            and 0<gross(r)<=p['limit']*100 and all(c['ok'] for c in r['checks'])
            and all(D(a['ppv'])==0 for a in r['alloc']))

def post(s,r,actor,key,reason='',automatic=False):
    if (automatic and not eligible(s,r)) or r['status']!='Ready' or not r['alloc']:
        raise ValueError('Approval policy or matching check failed')
    if any(a['claim_id']==r['claim'] for a in s['posted']): raise ValueError('Already posted')
    at=now()
    s['posted'].extend(dict(a,approved_at=at) for a in r['alloc'])
    s.setdefault('applied',[]).extend(dict(a,claim_id=r['claim'],approved_at=at) for a in r['advances'])
    advances.remaining(s)
    balances(s['data'],s['posted'])
    if s.get('last_sync'): r['connected_source']=s['dataset']
    r.update(status='Approved',decision=dict(actor=actor,time=at,reason=reason,key=key,
             automatic=automatic,policy=policy(s)))
    r['events'].append([at,'Approved by '+actor+' / '+reason])
    r['audit_hash']=audit(r)

def audit(r):
    data={k:r.get(k) for k in ('id','claim','hash','snapshot','decision','alloc','advances','checks','records','evidence','events','round_off_paise','due_paise','links','case')}
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def settle(s):
    # Process the full concurrent intake before allocating shared capacity.
    if any(r['status']=='Processing' and not r.get('repeat_delivery') for r in s['runs'].values()): return
    for r in s['runs'].values():
        if not r.pop('route_on_read',False): continue
        if eligible(s,r):
            post(s,r,'Tier 0 STP','stp-'+r['id'],'Two verified readings, exact prices, no contention, gross within INR '+str(policy(s)['limit']),True)
            refresh(s)

def recall(s,r,reason,actor):
    cid=r['claim']
    r.setdefault('recalls',[]).append(dict(decision=r.pop('decision'),audit_hash=r.pop('audit_hash'),
        allocations=r['alloc'],advances=r['advances'],actor=actor,time=now(),reason=reason))
    s['posted']=[a for a in s['posted'] if a['claim_id']!=cid]
    s['applied']=[a for a in s.get('applied',[]) if a['claim_id']!=cid]
    r.update(status='Needs review',manual_only=True)
    r['events'].append([now(),actor+' recalled STP approval. '+reason])
    balances(s['data'],s['posted'])
    advances.remaining(s)

def issue(r):
    if r.get('control_hold'):
        hold=r['control_hold']
        return hold['name'],'AP',hold['detail']
    if r.get('internal_assignment') and r['status']=='Needs review':
        task=r['internal_assignment']
        return task['action'],task['target'],task['reason']
    bad=[c['name'] for c in r.get('checks',[]) if not c['ok']]
    if 'Printed rounding' in bad and r.get('round_review'):
        return ('Verify round-off','AP','Confirm the printed amount against the PDF.')
    if 'Procurement sync' in bad: return ('Refresh source','Procurement','The purchasing source is stale or unavailable. Restore the connection and sync before approval.')
    if r.get('link_hold'): return ('Match reply','AP','The reply has no unique parent. Check the thread and supplier before linking it.')
    # A verified discrepancy can be investigated while unrelated readings remain on hold.
    # Do not substitute an inferred order when a printed reference is still uncertain.
    trusted=routing_verified(r)
    if trusted:
        for i,row in enumerate(r.get('comparison',[]),1):
            if f'Line {i} · Net price' not in bad: continue
            if ('Currency' in bad or f'Line {i} · Extension' in bad or
                    any(f'Reading · {i}.{k}' in bad for k in ('po','receipt'))):
                continue
            return ('Verify rate','Supplier',f"Line {i}: {cash(row['delta'])} difference before GST. Billed {cash(money(row['net_rate']))} vs agreed {cash(money(row['po_rate']))} per unit before GST. Ask the supplier for a correction or supporting terms.")
        if r.get('status')=='Needs review':
            assignment=internal_issue(r)
            if assignment: return assignment
    if not trusted or any(k.startswith(('Reading','Dual-reader')) for k in bad):
        return ('Verify reading','AP','The readers could not verify every field. Check the highlighted source before correcting a transcription.')
    if any(k.endswith('Order and receipt') or k.startswith('Receipt ') for k in bad):
        if r.get('records',{}).get('orders'):
            return ('Ask receiving','Receiving','The receipt does not uniquely support the billed quantity. Ask the warehouse to confirm the count and GRN.')
        return ('Verify order','Procurement','No unique order and receipt match this line. Ask procurement to verify the order reference.')
    if r.get('competition'): return ('Compare claims','AP','The combined claims exceed available capacity. Check delivery evidence before selecting which claim to approve.')
    return ('Review exception','AP',(bad[0] if bad else 'Verification')+' needs attention. Review the supporting evidence before continuing.')

def waiting_item(r,owner,at):
    """An assignment is not evidence that a message went out."""
    watch=r.get('receipt_watch')
    follow=watch or r.get('followup') or {}
    sent=bool(watch) or follow.get('state')=='dispatched'
    requested=r.get('requested')
    if not sent and not requested:
        return dict(who=owner,message='No message sent',channel='Assigned',when='',
                    due='',action='View assignment',chase=False)
    def stamp(value):
        try:
            dt=datetime.fromisoformat(value)
            return dt.astimezone(timezone.utc) if dt.tzinfo else None
        except (ValueError,TypeError):
            return None
    when=stamp(follow.get('time') if sent else requested)
    due=stamp(follow.get('next_check')) if sent else None
    if not due and when: due=when+timedelta(days=1)
    def ist(dt):
        return dt.astimezone(timezone(timedelta(hours=5,minutes=30))).strftime('%d %b %Y, %I:%M %p IST') if dt else ''
    chase=bool(due and due<=at)
    return dict(who=follow.get('to','Supplier') if sent else 'Supplier',
                message=follow.get('message') if sent else 'Correction requested. Original message unavailable.',
                channel='Monitoring receipt · No email sent' if watch else 'Simulated' if sent and follow.get('channel')=='Demo outbox' else 'Sent externally',
                when_ist=ist(when),due_ist=ist(due),when=when.isoformat() if when else '',due=due.isoformat() if due else '',
                action='Follow up now' if chase else 'Review receipt' if watch else 'Check for reply',chase=chase)

def monitor_receipt(r,reviewer,at,require):
    gap=receipt_gap(r)
    require(gap and not r.get('receipt_watch') and (r.get('internal_assignment') or {}).get('target')=='Receiving',
            'Refresh this invoice. Only a verified receipt shortage can be monitored.')
    due=(at+timedelta(days=1)).isoformat()
    r['receipt_watch']=dict(label=gap['label'],baseline=gap,to='Receiving',time=at.isoformat(),next_check=due,
                            message=f"{gap['label']}: waiting for {gap['missing']} more {gap['unit']}.")
    r['events'].append([at.isoformat(),f"{reviewer} started monitoring {gap['label']} until {due}. No email sent."])

def route(s,r,role):
    st=r['status']
    decision={'Approved':'approved','Rejected':'rejected','Duplicate blocked':'blocked'}.get(st,'pending')
    follow=r.get('followup',{})
    waiting=bool((follow.get('state')=='dispatched' or r.get('requested')) and not r.get('child') and st in ('Needs review','Rejected'))
    act,target,why=issue(r)
    owner='AP'
    bucket='Exceptions'
    if r.get('receipt_watch'):
        waiting=True
        owner='Receiving'
        bucket='Waiting'
        act='Monitor receipt'
    elif waiting: owner=follow.get('to','Supplier'); bucket='Waiting'; act='Await '+owner.lower()
    elif st=='Needs review' and r.get('manager_escalated'):
        owner='Finance Manager'
        act='Manager review'
    elif st=='Needs review' and r.get('internal_assignment'): owner=target
    elif st=='Processing': bucket=act='Processing'
    elif st=='Failed': act='Retry now' if r.get('next_retry_at') else 'Retry reading'
    elif st=='Ready' and not r.get('competition'):
        owner=authority(s,r)
        bucket='Ready'
        act='Review corrected invoice' if r.get('parent') else ('Approve > INR '+format(policy(s)['finance'],',') if owner=='Finance Manager' else 'Confirm invoice')
    elif st not in ('Needs review','Ready'):
        bucket='Ready for ERP' if st=='Approved' else st
        act={'Approved':'View posting','Duplicate blocked':'View original'}.get(st,'View decision')
        owner=r.get('decision',{}).get('actor','Worker')
    risk=gross(r) if st=='Duplicate blocked' else money(r.get('verified_overcharge') or '0')
    if not risk and bucket=='Exceptions' and target=='Receiving':
        risk=(receipt_gap(r) or {}).get('exposure',0)
    age=max(0,int((datetime.now(timezone.utc)-datetime.fromisoformat(r['events'][0][0])).total_seconds()/60))
    # Single AP account owns all open Exceptions and Ready invoices while owner/target indicates who to contact.
    return dict(bucket=bucket,decision=decision,owner=owner,action=act,target=target,why=why,
        mine=bucket in ('Exceptions','Ready'),waiting=waiting,risk=risk,
        age=f'{age//1440}d' if age>=1440 else f'{age//60}h' if age>=60 else f'{age}m')

def impact(runs,work):
    current=[r for r in runs if not r.get('child') and r['status']!='Processing']
    auto=sum(bool(r.get('decision',{}).get('automatic') or r['status']=='Duplicate blocked')
             and not r.get('parent') and not r.get('recalls') for r in current)
    return dict(rate=round(100*auto/max(1,len(current))),
        needs=sum(v['mine'] for v in work.values()),waiting=sum(v['waiting'] for v in work.values()),
        erp=sum(r['status']=='Approved' for r in runs))

COLUMNS='invoice_id supplier POs GRNs net GST PPV advance_deducted net_payable approver policy_rule audit_hash claim_id approved_at round_off'.split()
def export(s,fmt):
    rows=[]
    for r in s['runs'].values():
        if r['status']!='Approved': continue
        items=[a for a in s['posted'] if a['claim_id']==r['claim']]
        if not items: raise ValueError('Missing ledger entries')
        def refs(k): return '|'.join(dict.fromkeys(a[k] for a in items))
        def total(k): return format(sum(D(a[k]) for a in items),'.2f')
        d=r['decision']
        vals=[field(r,'invoice'),field(r,'supplier'),refs('po_id'),refs('receipt_id'),total('net'),total('tax'),total('ppv'),
              format(D(sum(a['paise'] for a in r.get('advances',[])))/100,'.2f'),format(D(r['due_paise'])/100,'.2f'),
              d['actor'],d['reason'] if d.get('automatic') else 'Manual',r.get('audit_hash') or audit(r),r['claim'],d['time'],format(D(r.get('round_off_paise',0))/100,'.2f')]
        rows.append(dict(zip(COLUMNS,vals)))
    if fmt=='json': return json.dumps(rows,ensure_ascii=False,indent=2)
    buf=io.StringIO(newline='')
    writer=csv.DictWriter(buf,fieldnames=COLUMNS)
    writer.writeheader()
    for row in rows:
        writer.writerow({k:("'"+v if k in ('invoice_id','supplier','POs','GRNs','approver','claim_id') and v.lstrip().startswith(('=','+','-','@')) else v) for k,v in row.items()})
    return buf.getvalue()

def morning(sid,s,q):
    # Resolve demo helpers and sample PDFs through the zamp_ap package and SAMPLES_DIR.
    from zamp_ap.samples import invoice
    from zamp_ap import intake
    for ref,po,grn,qty in [('51','PO-B','R-B',5),('52','PO-A','R-A',6),('53','PO-B','R-X',4)]:
        buf=io.BytesIO()
        invoice(buf,'INV-'+ref,[(po,grn,qty)])
        job=intake.create(sid,s,q,'INV-'+ref+'.pdf',buf.getvalue(),mail=dict(sender='billing@meridian.example',thread='demo-'+ref,subject='Delivery '+ref,message=ref))
        s['runs'][job]['demo']=True
        yield job
    job=intake.ingest(sid,s,q,intake.sample_message(False),'example-original','example-44')[0]
    s['runs'][job]['demo']=True
    yield job
    for i in range(2):
        raw=(SAMPLES_DIR/'INV-45-unfamiliar.pdf').read_bytes()
        job=intake.create(sid,s,q,'INV-45-unfamiliar.pdf',raw,mail=dict(sender='billing@kaveri.example',subject='Controller delivery',thread='demo-45',message='45-'+str(i)))
        s['runs'][job].update(demo=True,repeat_delivery=bool(i))
        yield job

def follow(s,r,action,f,demo,require):
    from zamp_ap import intake
    if action=='responded':
        follow=r.get('followup',{})
        require(follow.get('state')=='dispatched' and f.get('reason','').strip(),'Record the response')
        follow.update(state='responded',response=f['reason'].strip())
        r['events'].append([now(),'Response from '+follow['to']+' / '+follow['response']])
        return
    if action=='resume':
        if r.get('followup'): r.setdefault('resolved',[]).append(dict(r['followup'],state='resolved'))
        r.pop('followup',None)
        r['events'].append([now(),'Follow-up resolved. Returned to AP for review'])
        return
    target=f.get('to')
    require(target in ('Supplier','Receiving','Procurement'),'Select a recipient')
    sent=action=='dispatch'
    require(not sent or demo or f.get('confirmed'),'Confirm external dispatch first')
    msg=(f.get('message') or intake.draft(r) or issue(r)[2]).strip()[:4000]
    require(msg,'Enter the request')
    follow=dict(to=target,state='dispatched' if sent else 'draft',message=msg,
        channel='Demo outbox' if demo else 'External',time=now(),next_check=None)
    if sent:
        follow['next_check']=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        if demo: s.setdefault('outbox',[]).append(dict(follow,run=r['id']))
    r['followup']=follow
    r['events'].append([now(),follow['channel']+' / '+target+' / '+follow['state']+' / '+msg])
