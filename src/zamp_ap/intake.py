"""One durable intake path for emailed PDFs, manual uploads and replacements."""
import hashlib, secrets, re
from datetime import datetime,timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
# Package-qualified imports and repo-root samples path for the src/ layout.
from zamp_ap import pipeline
from zamp_ap.paths import SAMPLES_DIR
from zamp_ap.rules import cash

def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')

def replaceable(r):
    return not r.get('child') and (r['status']=='Rejected' or
        (r['status'] in ('Needs review','Ready') and (r.get('requested') or (r.get('followup',{}).get('to')=='Supplier' and r['followup']['state']=='dispatched'))))

def link(parent,rid):
    parent['child']=rid
    if parent['status']!='Rejected':
        parent['status']='Superseded'
        parent['events'].append([now(),'Replaced during clarification. No approval posted.'])

def create(sid,s,q,name,raw,parent='',mail=None):
    if len(raw)>8_000_000 or not raw.startswith(b'%PDF-'): raise ValueError('Invalid PDF or file over 8 MB')
    digest=hashlib.sha256(raw).hexdigest()
    q('INSERT INTO documents VALUES (?,?,?) ON CONFLICT DO NOTHING',sid,digest,raw)
    rid=secrets.token_hex(16)
    if parent: link(s['runs'][parent],rid)
    s['runs'][rid]=dict(id=rid,claim=s['runs'][parent]['claim'] if parent else rid,parent=parent,
        hash=digest,name=name,status='Processing',events=[[now(),'PDF received']],attempt=1,
        stages=pipeline.start(),mail=mail or {})
    return rid

def email_parts(raw,message_id,thread):
    msg=BytesParser(policy=policy.default).parsebytes(raw)
    sender=parseaddr(str(msg.get('From','')))[1].casefold()
    subject=str(msg.get('Subject',''))[:300]
    for i,part in enumerate(msg.walk()):
        name=part.get_filename() or 'invoice.pdf'
        if part.get_content_type()!='application/pdf' and not (part.get_filename() and name.lower().endswith('.pdf')): continue
        if part.is_multipart(): continue
        yield name,part.get_payload(decode=True) or b'',dict(message=message_id,thread=thread,
            sender=sender,subject=subject,attachment=str(i),reply=bool(msg.get('In-Reply-To') or msg.get('References')))

def ingest(sid,s,q,raw,message_id,thread):
    seen=s.setdefault('mail_seen',{})
    if message_id in seen: return []
    parts=list(email_parts(raw,message_id,thread))
    ids=[]
    msg=BytesParser(policy=policy.default).parsebytes(raw,headersonly=True)
    tags=re.findall(r'\[AP-([0-9a-f]{32})\]',str(msg.get('Subject','')))
    matches=[r for r in s['runs'].values() if len(tags)==1 and
             r.get('followup',{}).get('token')==tags[0] and not r.get('child')]
    parent_run=matches[0] if len(matches)==1 else None
    if parent_run:
        follow=parent_run['followup']
        valid=(parent_run['status']=='Needs review' and follow['state']=='dispatched'
               and len(msg.get_all('From',[]))==1 and len(msg['From'].addresses)==1
               and parseaddr(str(msg['From']))[1].casefold()==follow['recipient']
               and bool(msg.get('In-Reply-To') or msg.get('References')))
        if valid and not parts:
            follow['reply']='Reply received without a PDF. Review the email.'
            parent_run['events'].append([now(),follow['reply']])
    # Route attachment-free plain-text emails through deterministic, fail-closed reply triage.
    if not parts:
        from zamp_ap import reply_triage
        info=reply_triage.clean_reply_body(raw,message_id,thread)
        # Skip messages sent by our own AP Gmail inbox to prevent self-ingestion loops.
        if reply_triage.is_self_sender(info['sender'],s):
            seen[message_id]=[]
            return []
        target,basis=reply_triage.match_reply_to_run(s,info)
        if target and info['body']:
            existing_replies=target.setdefault('mail_replies',[])
            if not any(m.get('id')==message_id for m in existing_replies):
                entry=reply_triage.analyze_reply(s,target,info,basis)
                existing_replies.append(entry)
                # Reflect arrival on an active follow-up without changing approval status or PDF evidence.
                follow_obj=target.get('followup') or {}
                if follow_obj.get('state') in ('dispatched','accepted','sent_manually'):
                    follow_obj['reply']=f"Gmail reply received ({entry['intent_label']})"
                detail=f"Gmail reply from {entry['sender'] or 'unknown'} · {entry['intent_label']}"
                if entry.get('security_warning'):
                    detail+=f" · {entry['summary']}"
                target['events'].append([now(),detail])
        elif not target and info['body'] and basis in ('ambiguous_thread','ambiguous_invoice_ref'):
            # Hold ambiguous plain-text replies safely without guessing which invoice they belong to.
            unmatched=s.setdefault('unmatched_replies',[])
            if not any(m.get('id')==message_id for m in unmatched):
                unmatched.append(dict(id=message_id,thread=thread,sender=info['sender'],
                    subject=info['subject'],excerpt=info['excerpt'],reason=basis,received_at=info['received_at']))
                if len(unmatched)>20:
                    del unmatched[:-20]
        seen[message_id]=[]
        return []
    for name,pdf,mail in parts:
        if not pdf.startswith(b'%PDF-') or len(pdf)>8_000_000:
            s.setdefault('mail_errors',{})[message_id]='Invalid PDF or attachment over 8 MB'
            continue
        prior=[r for r in s['runs'].values() if thread and r.get('mail',{}).get('thread')==thread and
               r.get('mail',{}).get('message')!=message_id and not r.get('child')]
        candidates=[r for r in prior if (r['status']=='Rejected' or (r['status']=='Needs review' and r.get('followup',{}).get('to')=='Supplier' and r['followup']['state']=='dispatched')) and r['mail']['sender']==mail['sender'] and mail['sender']]
        parent=candidates[0]['id'] if len(parts)==len(prior)==len(candidates)==1 else ''
        if tags:
            parent=parent_run['id'] if parent_run and valid and len(parts)==1 else ''
        elif parent and s['runs'][parent].get('followup',{}).get('token'):
            parent=''
        rid=create(sid,s,q,name,pdf,parent,mail)
        r=s['runs'][rid]
        if parent:
            if tags:
                r['manual_only']=True
                follow['reply']='PDF received and linked for rechecking.'
                parent_run['events'].append([now(),follow['reply']])
            r['events'].append([now(),'Linked replacement from same thread and sender. Revalidating.'])
        elif tags or prior or mail['reply']:
            r['link_hold']='Confirm the rejected claim or identify this as a separate invoice.'
        ids.append(rid)
    seen[message_id]=ids
    return ids

def draft(r):
    if r['status'] not in ('Rejected','Needs review'): return ''
    e=r['evidence']
    ref=e['invoice']['value'] if e['invoice']['verified'] else 'the attached invoice'
    issues=[]
    for i,row in enumerate(r.get('comparison',[]),1):
        if 'delta' in row and any(c['name']==f'Line {i} · Net price' and c['ok'] is False for c in r['checks']):
            issues.append(f"Line {i}, {row['code']} ({row['po']}, {row['receipt']}): billed net rate INR {row['net_rate']} vs contracted INR {row['po_rate']}. Net difference {cash(row['delta'])} ({row['diff']}).")
    if not issues and r['status']!='Rejected': return ''
    if not issues:
        issues=['Please review the invoice details with our accounts payable team.']
    return (f"Subject: Clarification requested for {ref}\n\nHello,\n\nWe reviewed {ref}.\n"+'\n'.join(issues)+
            "\n\nPlease reply in this thread with clarification or a corrected PDF.\n\nAccounts payable")



def sample_text_reply(run,scenario='po'):
    """Build a synthetic plain-text RFC-822 vendor reply for isolated demo workspaces."""
    from email.message import EmailMessage
    ev=run.get('evidence') or {}
    inv_no=str((ev.get('invoice') or {}).get('value') or run.get('name') or 'invoice')
    orig_sender=str((run.get('mail') or {}).get('sender') or 'billing@meridian.example')
    orig_subject=str((run.get('mail') or {}).get('subject') or f'Invoice {inv_no}')
    msg=EmailMessage()
    msg['From']=f'Supplier Billing <{orig_sender}>'
    msg['Subject']=orig_subject if orig_subject.lower().startswith('re:') else f'Re: {orig_subject}'
    msg['In-Reply-To']=f"<{run['id']}@payproof.example>"
    if scenario=='delivery':
        body=f'Hi AP team,\n\nFor {inv_no}, the remaining units were dispatched today and the updated GRN is arriving at your warehouse tomorrow.\n\nOn 29 Dec 2026 AP wrote:\n> Please confirm delivery.'
    elif scenario=='credit':
        body=f'Hi AP team,\n\nWe acknowledge the rate difference on {inv_no}. Our accounts team will issue a credit note and send a revised invoice PDF shortly.'
    elif scenario=='bank':
        body=f'Urgent update for {inv_no}: please wire payment to our new bank account. Updated IFSC code HDFC0001234 and beneficiary details attached shortly.'
    else:
        body=f'Hi AP team,\n\nPlease apply purchase order PO-A and receipt R-A against {inv_no}.\n\nThanks,\nSupplier Billing\n\nOn 29 Dec 2026 AP wrote:\n> Missing PO reference.'
    msg.set_content(body)
    return msg.as_bytes()


def sample_message(reply,clean=False):
    """Synthetic RFC email for an isolated demo. No network calls or sending."""
    from pathlib import Path
    from email.message import EmailMessage
    filename='INV-44-R1.pdf' if reply else ('INV-42.pdf' if clean else 'INV-44.pdf')
    msg=EmailMessage()
    msg['From']='Meridian Drives <billing@meridian.example>'
    msg['Subject']=('Re: ' if reply else '')+'Motor supply · '+('INV-42' if clean else 'INV-44')
    if reply: msg['In-Reply-To']='<inv44@meridian.example>'
    msg.set_content('Please see the corrected invoice.' if reply else 'Please review the attached invoice.')
    # Resolve sample PDF attachments from SAMPLES_DIR instead of relying on CWD.
    msg.add_attachment((SAMPLES_DIR/filename).read_bytes(),maintype='application',subtype='pdf',filename=filename)
    return msg.as_bytes()
