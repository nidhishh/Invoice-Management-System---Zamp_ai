"""Read-only, bounded exception investigation. Model selects tools, never values."""
import hashlib, io, json, os, subprocess, time
import httpx
from PIL import Image
from zamp_ap import reader
from zamp_ap.procurement import D, key, number
from zamp_ap.rules import cash, routing_verified

def context(s,r):
    orders={key(p) for p in r['records']['orders']}
    pending=sorted((x['id'],a['po_id'],a['qty']) for x in s['runs'].values()
                   if x['id']!=r['id'] and x['status'] in ('Ready','Needs review')
                   for a in x.get('alloc',[]) if key(a) in orders)
    facts=[r['snapshot'],r['evidence'],r['records'],r['checks'],r['competition'],pending]
    return hashlib.sha256(json.dumps(facts,sort_keys=True).encode()).hexdigest(),pending

def candidates(r,i):
    def field(k):
        v=r['evidence'][str(i)+'.'+k]
        return v['value'] if v['verified'] else ''
    if any(r['evidence'][str(i)+'.'+k]['value'] for k in ('po','receipt')): return []
    if not all(c['ok'] for c in r['checks'] if c['name'] in ('Supplier','Buyer','Duplicate risk','Procurement sync')): return []
    if not field('qty') or not field('unit') or not field('code'): return []
    try: q=number(field('qty'))
    except (ValueError,ArithmeticError): return []
    if q<=0: return []
    results=[]
    for p in r['records']['orders']:
        if (p['vendor_id'],p['buyer_id'],p['item_code'],p['unit'])!=(
                r['vendor'],r['evidence']['buyer']['value'],field('code'),field('unit')): continue
        for h in r['records']['receipts']:
            if key(p)!=key(h) or h['unit']!=p['unit']: continue
            free=min(D(p['open_qty']),D(h['free']))
            results.append(dict(line=i,po=p['po_id'],receipt=h['receipt_id'],order_line=p['line_id'],
                                receipt_line=h['receipt_line_id'],available=str(free),qty=str(q),
                                rate=p['net_rate'],fits=free>=q))
    return results

def unique(r,i):
    fits=[a for a in candidates(r,i) if a['fits']]
    return fits[0] if len(fits)==1 else None

def reread(raw,field,deadline):
    tess=reader.find_tesseract()
    box=field.get('box')
    if not tess or not box or not field['page']: return 'No isolated region available. Inspect the PDF.'
    img=Image.open(io.BytesIO(reader.render(raw,field['page']-1,2)))
    crop=img.crop(tuple(round(v*size) for v,size in zip(box,img.size*2)))
    buf=io.BytesIO()
    crop.save(buf,format='PNG')
    result=subprocess.run([tess,'stdin','stdout','--psm','7'],input=buf.getvalue(),capture_output=True,
                          timeout=min(10,deadline-time.monotonic()),check=True)
    return 'OCR suggestion only: '+(result.stdout.decode(errors='replace').strip()[:120] or 'unreadable')

def choose(names,done,deadline):
    # Model sees an allowlist and categorical outcomes only. No untrusted text.
    tools=[dict(name=n,description=('Finish investigation without further action' if n=='stop' else n.replace('_',' ')),parameters={'type':'OBJECT','properties':{}}) for n in names]
    body={'contents':[{'parts':[{'text':'Choose the most useful next check from the latest evidence, or stop when sufficient or no useful check remains. Draft only when clarification is needed. Do not exhaust the list by default. Evidence: '+str(done)}]}],
          'tools':[{'functionDeclarations':tools}],
          'toolConfig':{'functionCallingConfig':{'mode':'ANY'}}}
    model=os.getenv('GEMINI_MODEL','gemini-3.5-flash-lite')
    response=httpx.post(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',
                        headers={'x-goog-api-key':os.environ['GEMINI_API_KEY']},json=body,
                        timeout=min(12,deadline-time.monotonic()))
    response.raise_for_status()
    part,=response.json()['candidates'][0]['content']['parts']
    call=part['functionCall']
    if call['name'] not in names or call.get('args',{})!={}: raise ValueError('Invalid tool')
    return call['name']

def investigate(r,token,pending,raw,issue,model=False):
    deadline=time.monotonic()+60
    steps=[]
    case=dict(context=token,steps=steps,state='needs human',mode='Offline rules',reason=issue[2],target=issue[1])
    # Preserve the normal PO search when the supplier is verified.
    task=r.get('internal_assignment')
    searchable=task and task['action']=='Confirm order' and r.get('ambiguous_links') and any(
        c['name']=='Supplier' and c['ok'] for c in r['checks'])
    if task and not searchable:
        case.update(target=task['target'],reason=task['reason'],draft=task['reason'])
        steps.append(dict(tool='review_procurement',input={},found=task['reason']))
        return case
    bad=[c for c in r['checks'] if not c['ok']]
    uncertain=next((k for k,f in r['evidence'].items() if not f['verified'] and f['value']),None)
    line=next((i for i in range(1,r['count']+1) if any(c['name'].startswith(f'Line {i} ') and
               c['name'].endswith('Order and receipt') for c in bad)),None)
    tools=['resolve_vendor','check_history']
    signals={'unverified_field':bool(uncertain),'missing_link':bool(line),
             'price_exception':any(c['name'].endswith('Net price') for c in bad)}
    if line and routing_verified(r) and issue[1]!='Supplier': tools.append('search_pos')
    # Only offer OCR region re-read when bounding boxes or OCR lines actually exist (skip in zero-Tesseract math_erp mode).
    if uncertain and (r['evidence'][uncertain].get('box') or r.get('ocr_rows')): tools.append('reread_region')
    if any(x.get('delta') for x in r['comparison']): tools.append('compare_price')
    try:
        while len(steps)<6:
            options=tools.copy()
            if case['target'] in ('Receiving','Supplier','Procurement') and 'draft' not in case:
                options.append('draft_message')
            if not options and not model: break
            if time.monotonic()>=deadline: raise TimeoutError
            if model:
                signals['contact']=case['target']
                name=choose(options+['stop'],signals.copy(),deadline)
                case['mode']='Gemini tool selection'
            if time.monotonic()>=deadline: raise TimeoutError
            if not model: name=options[0]
            if name=='stop': break
            if name not in options: raise ValueError('Unavailable investigation tool')
            if name in tools: tools.remove(name)
            args={}
            if name=='draft_message':
                msg=f"Regarding invoice {r['evidence']['invoice']['value']}. {case['reason']} "+case.get('variance','')
                if case['target']=='Supplier' and case.get('variance'):
                    msg=f"Please correct invoice {r['evidence']['invoice']['value']} or provide the agreed price amendment. Differences from the order: {case['variance']}."
                if case['target']=='Receiving':
                    msg=f"Please confirm the goods received and GRN for invoice {r['evidence']['invoice']['value']}. "+' · '.join(
                        f"{x['code']} / {x['qty']} units / {x['po'] or 'order unknown'}" for x in r['comparison'][:10])
                case['draft']=msg
                args={'to':case['target']}
                found='Draft only. Nothing sent.'
                signals['draft_created']=True
            elif name=='resolve_vendor':
                vendor=next(c for c in r['checks'] if c['name']=='Supplier')
                found=vendor['detail']
                signals['supplier_verified']=bool(vendor['ok'])
                if not vendor['ok']:
                    tools=[t for t in tools if t not in ('search_pos','compare_price')]
                    case.update(target='AP',reason='Verify the supplier name and identity against the vendor register.')
            elif name=='check_history':
                prior=r['records']['history']
                signals.update(prior_allocations=len(prior),pending_allocations=len(pending))
                found=', '.join(f"{a['invoice_number']} on {a['po_id']} ({a['qty']} units)" for a in prior[:10])
                found=f'{len(prior)} prior allocations. '+found+f' · {len(pending)} pending allocations.'
            elif name=='search_pos':
                args={'line':line}
                matches=candidates(r,line)
                signals['qualified_matches']=sum(x['fits'] for x in matches)
                found=' · '.join(f"{a['po']} / {a['receipt']}: {a['available']} available at INR {a['rate']} net" for a in matches[:12])
                if matches:
                    qty=matches[0]['qty']
                    fit=unique(r,line)
                    if fit:
                        case.update(proposal=fit,state='awaiting confirmation',target='AP',
                                    reason=f"Only {fit['po']} / {fit['receipt']} covers all {qty} units on line {line}. Confirm the link to rerun checks.")
                    else:
                        count=sum(x['fits'] for x in matches)
                        case.update(target='Procurement' if count else 'Receiving',
                                    reason=f"{count} matches cover {qty} units on line {line}. Please confirm the order and receipt for this delivery.")
                else: found='No eligible reference-free match. Check printed references and item units.'
            elif name=='compare_price':
                found=' · '.join(f"Line {i}: {cash(x['delta'])} pre-tax, {cash(x['gross_delta'])} including tax"
                    for i,x in enumerate(r['comparison'],1) if x.get('delta'))
                case['variance']=found
                signals['variance_paise']=[(x['delta'],x['gross_delta']) for x in r['comparison'] if x.get('delta')][:12]
            elif name=='reread_region':
                f=dict(r['evidence'][uncertain])
                if not f.get('box'):
                    rows=[x for x in r.get('ocr_rows',[]) if x['page']==f['page'] and f['quote'] and f['quote'] in x['text']]
                    if len(rows)==1: f['box']=rows[0]['box']
                args={'field':uncertain,'page':f['page'],'box':f.get('box')}
                try:
                    found=reread(raw,f,deadline)
                except (OSError, ValueError, subprocess.SubprocessError):
                    # A supplementary OCR failure cannot invalidate a verified routing reason.
                    found='Region unavailable. Inspect the original PDF.'
                signals['ocr_result']='unavailable' if not found.startswith('OCR suggestion') else (
                    'matches' if found.split(': ',1)[-1].strip()==f['value'] else 'unconfirmed')
            if case.get('draft') and (case['target']!=signals.get('contact',case['target']) or name=='compare_price'):
                case.pop('draft')
                signals['draft_created']=False
            signals[name]='complete'
            steps.append(dict(tool=name,input=args,found=found))
        if time.monotonic()>=deadline: raise TimeoutError
    except Exception:
        case.pop('proposal',None)
        case.pop('draft',None)
        case.update(state='needs human',reason=issue[2],
                    mode='Model investigation incomplete' if model else 'Offline checks incomplete')
    return case
