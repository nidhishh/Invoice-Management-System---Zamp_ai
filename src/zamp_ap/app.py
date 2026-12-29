from concurrent.futures import ThreadPoolExecutor
import subprocess, httpx
import hashlib, io, json, os, secrets, copy, re
from datetime import datetime,timezone
from pathlib import Path
from fastapi import FastAPI, Request, BackgroundTasks, HTTPException, Depends
from fastapi.responses import RedirectResponse, Response, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from jinja2 import Environment,FileSystemLoader,select_autoescape
# Package-qualified imports and repo-root path constants for the src/ layout.
from zamp_ap.paths import ENV_FILE, SECRET_FILE, STATIC_DIR, SAMPLES_DIR, TEMPLATES_DIR
from zamp_ap.storage import workspace,document,initialize,transaction
from zamp_ap.procurement import imported,balances,D,key as po_key,receipt
from zamp_ap.rules import refresh,cash,allowed_rounding
from zamp_ap import supplier, controls
from zamp_ap import orders, review_ui, dashboard, agent, worker, release_checks, reader, pipeline, advances, intake, sources, mailbox_sync, sheet_agent
import threading, time
from time import perf_counter
from zamp_ap.procurement import money,seeded

if os.getenv('AP_TESTING')!='1':
    from dotenv import load_dotenv
    # Load .env from the repo root rather than inside src/zamp_ap/.
    load_dotenv(ENV_FILE,interpolate=False)
initialize()
app=FastAPI(docs_url=None,redoc_url=None)
secret=os.getenv('SESSION_SECRET')
if not secret:
    # Persist the generated session secret at the repo root so restarts reuse it.
    path=SECRET_FILE
    if not path.exists(): path.write_text(secrets.token_hex(32))
    secret=path.read_text()
app.add_middleware(SessionMiddleware,secret_key=secret,same_site='lax',https_only=os.getenv('HTTPS_ONLY')=='1')
# Mount frontend assets and sample files from repo-root directories regardless of CWD.
app.mount('/static',StaticFiles(directory=str(STATIC_DIR)))
app.mount('/samples',StaticFiles(directory=str(SAMPLES_DIR)))
env=Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)),autoescape=select_autoescape())
def uid(): return secrets.token_hex(16)
def now(): return datetime.now(timezone.utc).isoformat(timespec='milliseconds')
def digest(data): return hashlib.sha256(data).hexdigest()
def stamp(r): return digest(json.dumps(r,sort_keys=True).encode())
def display(u,x): return cash(D(x)) if u=='paise' else f"{x} {u}"
def amount(value, currency='INR'):
    """Format monetary values using the invoice's currency symbol, placing minus signs before the symbol."""
    try:
        n=D(str(value).replace(',',''))
        if n.is_finite() and abs(n)<=10**12:
            cur=str(currency or 'INR').upper()
            sym={'USD':'$','EUR':'€','GBP':'£'}.get(cur,'₹')
            paise=money(n)
            sign='-' if paise<0 else ''
            return f"{sign}{sym}{abs(D(paise))/100:,.2f}"
    except (ArithmeticError, ValueError): pass
    return '—'

def asset(name):
    # Append file mtime as a version query param so browsers reload updated CSS/JS instead of using stale cache.
    return f"/static/{name}?v={int((STATIC_DIR/name).stat().st_mtime)}"

env.globals.update(rupees=dashboard.rupees,review_ui=review_ui,amount=amount,uid=uid,stamp=stamp,display=display,D=D,cash=cash,asset=asset)
def require(ok,msg):
    if not ok: raise HTTPException(409,msg)
def find(s,rid):
    if rid not in s['runs']: raise HTTPException(404,'Unknown review')
    return s['runs'][rid]

def redirect(request,url):
    if request.headers.get('accept')=='application/json': return {'url':url}
    return RedirectResponse(url,303)

def gemini_enabled():
    """Return True only when an API key is configured and OCR_ONLY mode is not forced."""
    return bool(os.getenv('GEMINI_API_KEY')) and os.getenv('OCR_ONLY')!='1'

def central_enabled():
    return os.getenv('AP_TESTING')!='1' and len(os.getenv('AP_ACCESS_TOKEN',''))>=24

def credentials():
    tokens={'AP executive':os.getenv('AP_ACCESS_TOKEN','')}
    manager=os.getenv('AP_MANAGER_TOKEN','')
    if len(manager)>=24 and manager!=tokens['AP executive']:
        tokens['AP manager']=manager
    return tokens

def role(req):
    return req.session.get('role','AP executive')

def central_policy():
    import re
    limit=os.getenv('AP_APPROVAL_LIMIT_INR','').strip()
    if not re.fullmatch(r'[0-9]{1,10}(?:[.][0-9]{1,2})?',limit): return None
    return money(limit)

def approval_route(r,central,s):
    if r['status']!='Ready': return ''
    if r.get('requested') or r.get('followup',{}).get('state')=='dispatched': return 'Waiting'
    if central:
        limit=central_policy()
        if limit is None: return 'Policy missing'
        if worker.gross(r)>limit:
            return 'AP manager' if 'AP manager' in credentials() else 'Policy missing'
        return 'AP executive'
    return 'AP manager' if worker.authority(s,r)==worker.FIN else 'AP executive'

def source_guard(s,sid):
    if sid!=sources.CENTRAL: return
    if sources.source_name():
        if not s.get('last_sync') or (datetime.now(timezone.utc)-datetime.fromisoformat(s['last_sync'])).total_seconds()>180 or s['dataset']!=sources.source_name():
            s['sync_error']='Refresh the connected procurement source before posting.'
    elif s.get('last_sync') or s['dataset']=='Synthetic procurement':
        s['sync_error']='Connect procurement or import a validated snapshot before approving inbox claims.'

@app.get('/erp/{fmt}')
def export_erp(request:Request,fmt:str):
    require(fmt in ('csv','json'),'Choose CSV or JSON')
    with workspace(session(request)) as (s,_): data=worker.export(s,fmt)
    return Response(data,media_type='text/csv' if fmt=='csv' else 'application/json',
        headers={'Cache-Control':'no-store','Content-Disposition':'attachment; filename="erp-postings.'+fmt+'"'})

def session(req):
    req.session.setdefault('csrf',uid())
    token=credentials().get(role(req))
    if central_enabled() and token and secrets.compare_digest(req.session.get('operator',''),digest(token.encode())):
        return sources.CENTRAL
    return req.session.setdefault('space',uid())

@app.exception_handler(HTTPException)
def problem(req,exc):
    from html import escape
    return HTMLResponse(f'<main style="font:18px system-ui;margin:10%">{escape(str(exc.detail))}<p><a href="/">Return to invoice desk</a></p></main>',status_code=exc.status_code)

def expire(r):
    if r['status']=='Processing' and (datetime.now(timezone.utc)-datetime.fromisoformat(r.get('started',r['events'][-1][0]))).total_seconds()>180:
        pipeline.fail(r,'Interrupted')
        r['events'].append([now(),'Interrupted · retry the reader'])

@app.get('/api/runs/{rid}/status')
def status(request:Request,rid:str):
    from fastapi.responses import JSONResponse
    with workspace(session(request)) as (s,_):
        r=find(s,rid)
        expire(r)
        return JSONResponse(dict(status=r['status'],stages=r.get('stages',[]),stamp=stamp(r)),headers={'Cache-Control':'no-store'})

@app.get('/favicon.ico')
def favicon():
    return Response('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><path fill="#1d4ed8" d="M5 4H29L24 11H0ZM12 13H24L10 28H3ZM16 21H32L27 28H10Z"/></svg>',media_type='image/svg+xml')

@app.get('/healthz')
def health():
    with transaction() as q:
        q('SELECT 1').fetchone()
    return {'status':'ok'}

def queue_version(s):
    changes=[(a['id'],a['status'],len(a.get('events',[])),bool(a.get('competition'))) for a in s['runs'].values()]
    return digest(json.dumps([s['version'],s.get('sync_error'),s.get('mail_error'),changes]).encode())

@app.get('/api/queue/status')
def queue_status(request:Request):
    with workspace(session(request)) as (s,_):
        return {'version':queue_version(s)}

@app.get('/balances')
@app.get('/imports')
@app.get('/')
@app.get('/runs')
@app.get('/runs/{rid}')
def view(request:Request,rid:str=''):
    sid=session(request)
    if sid==sources.CENTRAL and sources.source_name():
        with workspace(sid) as (existing,_): fresh=existing.get('last_sync')
        if not fresh: sources.sync()
    with workspace(sid) as (s,query):
        if (sid!=sources.CENTRAL and not s['runs'] and s['dataset']=='Synthetic procurement'
                and not s.get('blank_demo') and os.getenv('AP_DEMO_HISTORY','0' if os.getenv('AP_TESTING')=='1' else '1')=='1'):
            from zamp_ap import demo_history
            demo_history.install(sid,s,query)
        source_guard(s,sid)
        if s['version']==1 and s['dataset']=='Synthetic procurement' and len(s['data']['Vendors'])==1:
            s['data']=seeded()
        for item in s['runs'].values(): expire(item)
        refresh(s)
        r=find(s,rid) if rid else None
        # Compute financial numbers lazily for older runs saved before extract_financials() existed.
        if r and r.get('ocr_rows') and not r.get('financials'):
            r['financials']=reader.extract_financials(r['ocr_rows'])
        po,rec=balances(s['data'],s['posted'])
    page={'/balances':'balances','/imports':'imports'}.get(request.url.path,'review' if r else 'queue')
    model=os.getenv('GEMINI_MODEL','gemini-3.5-flash-lite')
    # Show active reader mode clearly in the top bar (Gemini vs Tesseract OCR vs Local Fallback).
    if gemini_enabled():
        badge='Gemini 3.5 Flash-Lite' if model=='gemini-3.5-flash-lite' else model
    else:
        badge='Tesseract OCR' if reader.find_tesseract() else 'Local Fallback'
    runs=sorted(s['runs'].values(),key=lambda item: {'Failed':0,'Needs review':1,'Ready':2,'Processing':3}.get(item['status'],4))
    routes={a['id']:approval_route(a,sid==sources.CENTRAL,s) for a in runs}
    actor=role(request) if sid==sources.CENTRAL else request.session.get('demo_role','AP executive')
    display_role=worker.FIN if actor=='AP manager' else 'AP'
    work={a['id']:worker.route(s,a,display_role) for a in runs}
    for job in runs:
        route=routes[job['id']]
        item=work[job['id']]
        case=job.get('case')
        if case and job['status']=='Needs review' and not item['waiting']:
            if case['context']==agent.context(s,job)[0]:
                item.update(case=case,target=case['target'],why=case['reason'])
                if case.get('proposal'): item['action']='Confirm order link'
                elif case.get('draft') and case['target']=='Procurement': item['action']='Ask procurement'
            else: item.update(why='Evidence changed. Refresh the recommendation.')
        if route:
            item.update(mine=route==actor,owner=worker.FIN if route=='AP manager' else 'AP' if route=='AP executive' else route)
            if route=='Policy missing': item.update(action='Configure approval authority',bucket='Exceptions',mine=actor=='AP executive')
            elif route=='Waiting': item.update(bucket='Waiting',waiting=True,action='Check response')
            elif route!=actor: item.update(action='Assigned to '+item['owner'],waiting=True,bucket='Waiting')
        if item['bucket']=='Exceptions' and not item['mine'] and not item['waiting'] and actor=='AP manager':
            item.update(bucket='Waiting',waiting=True)
        item['excess']=sum(max(0,x.get('gross_delta',0)) for x in job.get('comparison',[])) if job.get('verified_overcharge') else 0
        item['summary']={'Ready':'Matched within policy','Failed':'Reading failed','Processing':'Checking PDF',
                         'Duplicate blocked':'Previously approved','Approved':'Recorded for export',
                         'Superseded':'Replaced by revision','Rejected':'Claim rejected'}.get(job['status'],item['why'].split('. ')[0])
        if route=='Policy missing': item['summary']='Approval policy or manager credential missing'
        if item['waiting']: item['summary']='Awaiting '+item['owner']
        if item['excess'] and job['status']=='Needs review':
            item['summary']=cash(item['excess'])+' overcharge including GST'
            if item['waiting']: item['summary']+=' · Awaiting '+item['owner']
        if job.get('duplicate_matches'):
            item['summary']='Possible repeat bill'
        if job.get('competition'): item['summary']+=' · Claims exceed available balance'
    at=datetime.now(timezone.utc)
    for job in runs:
        item=work[job['id']]
        if item['waiting']:
            item['wait']=worker.waiting_item(job,item['owner'],at)
    owned={a['id'] for a in runs if work[a['id']]['mine']}
    runs.sort(key=lambda a:(a['id'] not in owned,work[a['id']]['bucket']!='Ready'))
    next_run=next((item for item in runs if item!=r and item['id'] in owned),None)
    return HTMLResponse(env.get_template('desk.html').render(work=work,board=dashboard.summary(runs, work) if page=='queue' else None,human_only=worker.human_only(),ap_cap=central_policy(),policy=worker.policy(s),display_role=display_role,
        order_lines=orders.overview(s['data'],s['posted'],runs,po) if page=='balances' else None,
        impact=worker.impact(runs,work),task=work[rid] if r else {},can_approve=r and routes[rid]==actor,routes=routes,owned=owned,actor=actor,next_run=next_run,changed=request.query_params.get('changed'),s=s,r=r,runs=runs,
        readiness=release_checks.evidence(s,sources.source_name(),bool(os.getenv('DATABASE_URL')),
            reader.find_tesseract(),gemini_enabled()) if page=='imports' and sid==sources.CENTRAL else {},
        queue_version=queue_version(s),central=sid==sources.CENTRAL,login=central_enabled(),mail_ready=mailbox_sync.configured(),
        records=r.get('records',{}) if r else {},
        linked=sources.source_name() if sid==sources.CENTRAL else None,free=advances.remaining(s),
        draft=intake.draft(r) if r and r.get('evidence') else '',csrf=request.session['csrf'],po=po,rec=rec,ai=badge,page=page,spend=sum(money(a['gross']) for a in s['posted']),
        balance=sum(item[1] for item in po.values())),headers={'Cache-Control':'no-store'})

@app.get('/runs/{rid}/source')
def source(request:Request,rid:str,page:int=0):
    sid=session(request)
    with workspace(sid) as (s,_): h=find(s,rid)['hash']
    raw=document(sid,h)
    if page:
        require(1<=page<=10,'Invalid page')
        return Response(reader.render(raw,page-1),media_type='image/png')
    return Response(raw,media_type='application/pdf',headers={'Content-Disposition':'attachment; filename="source.pdf"'})

def investigate(sid,rid,expected):
    with workspace(sid) as (s,_):
        r=find(s,rid)
        refresh(s)
        if r['status']!='Needs review' or stamp(r)!=expected: return
        token,pending=agent.context(s,r)
        snapshot=copy.deepcopy(r)
    result=agent.investigate(snapshot,token,pending,document(sid,snapshot['hash']),worker.issue(snapshot),gemini_enabled())
    with workspace(sid) as (s,_):
        r=find(s,rid)
        refresh(s)
        if stamp(r)!=expected or agent.context(s,r)[0]!=token: return
        if r.get('case'): r.setdefault('past_cases',[]).append(r['case'])
        r['case']=result
        r['events'].append([now(),result['mode']+' / '+result['state']])

        job=supplier.reserve(s,r) if sid==sources.CENTRAL else None
    if job:
        sent=supplier.deliver(job)
        with workspace(sid) as (s,_):
            r=find(s,rid)
            follow=r.get('followup',{})
            if follow.get('token')!=job['token']: return
            follow.update(state='dispatched' if sent else 'failed',time=now())
            r['events'].append([now(),'Supplier request accepted by provider' if sent else 'Supplier delivery unconfirmed. Check before resending.'])

def process(sid,rid,attempt):
    deadline=time.monotonic()+180
    clock=perf_counter()
    def stage(index,msg,**updates):
        nonlocal clock
        with workspace(sid) as (s,_):
            r=find(s,rid)
            require(r['attempt']==attempt and r['status']=='Processing','Old run')
            if not index: r['started']=now()
            if time.monotonic()>=deadline: raise TimeoutError('Processing deadline')
            r.update(updates)
            elapsed=perf_counter()-clock if index else (datetime.now(timezone.utc)-datetime.fromisoformat(r['events'][-1][0])).total_seconds()
            pipeline.finish(r['stages'],index,elapsed,msg)
            r['events'].append([now(),msg])
            clock=perf_counter()
            return r['hash']
    try:
        ai=gemini_enabled()
        # Display OCR-only mode explicitly when Gemini is disabled and Tesseract is installed.
        label='Gemini' if ai else ('Tesseract OCR' if reader.find_tesseract() else 'Local Fallback')
        h=stage(0,'PDF saved',reader=label)
        raw=document(sid,h)
        pdf=reader.PdfReader(io.BytesIO(raw))
        count=len(pdf.pages)
        require(0<count<=10 and not pdf.is_encrypted,'Invalid PDF')
        # Detect whether the PDF contains selectable text so we label OCR source accurately.
        text_pages={n for n,p in enumerate(pdf.pages,1) if (p.extract_text() or '').strip()}
        has_text=bool(text_pages)
        mixed=0<len(text_pages)<count
        outage=None
        result=None
        if ai:
            # Only the network reader runs in a thread. PDF rendering stays on this worker.
            with ThreadPoolExecutor(max_workers=1) as pool:
                model=pool.submit(reader.model,raw,count,deadline=deadline-10)
                try:
                    raw_rows=reader.independent(raw,deadline=deadline-10)
                except (OSError,subprocess.SubprocessError):
                    raw_rows=[]
                try:
                    result=model.result()
                except (httpx.HTTPError,OSError,ValueError,KeyError,IndexError):
                    if not raw_rows: raise
                    outage='Gemini'
                    label='Local PDF' if has_text else 'Tesseract OCR'
                if not raw_rows: outage='Independent PDF reader'
        else:
            raw_rows=reader.independent(raw,deadline=deadline-10)
        ocr_rows=reader.ocr_lines(raw_rows)
        # Label text-layer extraction vs Tesseract OCR so reviewers know which engine produced the lines.
        ocr_source='PDF text layer' if has_text else ('Tesseract OCR' if ocr_rows else 'No OCR available')
        if mixed: ocr_source='PDF text + scan'
        single_reader=bool(outage)
        if result is None and has_text:
            label='Local PDF'
            result=reader.local(pdf)
            if not result[1] and not mixed:
                # Without an independent model, spatial readings are for review only.
                label='Local layout reader'
                result=reader.parse_ocr(raw_rows)
                single_reader=True
        elif result is None:
            # Single-reader OCR parses structured fields for review but still requires human/dual-reader sign-off.
            result=reader.parse_ocr(raw_rows)
            single_reader=True
        stage(1,f'{label} · {len(result[1])} goods rows',pages=count,reader=label)
        fields=reader.verify(result,raw_rows)
        if ai and not outage and len(text_pages)<count:
            from zamp_ap import recovery
            reader.recover_scan(raw,result,fields,set(range(1,count+1))-set(text_pages),deadline)
            if 1 not in text_pages:
                with workspace(sid) as (state,_):
                    preview=copy.deepcopy(state)
                recovery.resolve(preview,find(preview,rid),raw,fields,raw_rows,ocr_rows,deadline-3)
        # Account for every page even when only some have selectable text.
        covered={f['page'] for f in fields['evidence'].values() if f['verified']}
        missing=set(range(1,count+1))-covered
        if missing:
            fields['components'].append('Unverified PDF pages '+', '.join(map(str,sorted(missing)))+'. Check for omitted items or separate invoices.')
        if mixed and not ai:
            single_reader=True
        # Extract AP-focused financial numbers (charges, subtotals, totals, account balances) separately from raw OCR.
        financials=reader.extract_financials(ocr_rows)
        stage(2,f'{ocr_source} · {len(ocr_rows)} lines',**fields,ocr_rows=ocr_rows,ocr_source=ocr_source,single_reader=single_reader,financials=financials)
        if sid==sources.CENTRAL and sources.source_name(): sources.sync()
        with workspace(sid) as (s,_):
            source_guard(s,sid)
            r=find(s,rid)
            require(r['attempt']==attempt and r['status']=='Processing','Old attempt')
            def advance(next_index):
                nonlocal clock
                pipeline.finish(r['stages'],next_index-1,perf_counter()-clock,'Checked')
                clock=perf_counter()
            if time.monotonic()>=deadline: raise TimeoutError('Processing deadline')
            for step in fields.get('recovery_steps',[]):
                result=step['result']
                if result=='rechecked':
                    result=', '.join(step['resolved']) or 'No checks resolved'
                r['events'].append([now(),'Evidence recovery / '+step['tool']+' / '+result])
            if fields.get('recovery_steps'): r['manual_only']=True
            r['status']='Needs review'
            if outage:
                # Evaluate a snapshot so provisional claims never reserve receipts or route mail.
                preview=copy.deepcopy(s)
                provisional=find(preview,rid)
                refresh(preview,provisional)
                for key in ('checks','stages'):
                    r[key]=provisional[key]
                r.update(status='Failed',reader_outage=outage)
                r['stages'][1 if outage=='Gemini' else 2].update(status='flagged',summary=outage+' unavailable')
                r['events'].append([now(),outage+' unavailable. Saved provisional reading from '+label])
                return
            refresh(s,r,advance)
            r['stages'][5]['duration_ms']=round((perf_counter()-clock)*1000,2)
            for step in r['stages'][3:]:
                r['events'].append([now(),step['name']+' · '+step['summary']])
            r['events'].append([now(),'Review complete · '+r['status']])
            r['route_on_read']=sid!=sources.CENTRAL and not worker.policy(s)['strict']
            worker.settle(s)
            investigate_stamp=stamp(r) if r['status']=='Needs review' else None
        if investigate_stamp: investigate(sid,rid,investigate_stamp)
    except Exception as ex:
        with workspace(sid) as (s,_):
            r=find(s,rid)
            if r['attempt']==attempt and r['status']=='Processing':
                pipeline.fail(r,'Reader failed · '+type(ex).__name__)
                r['events'].append([now(),'Reader failed · '+type(ex).__name__+' · check PDF, reader settings or connection'])

async def forms(request:Request):
    size=request.headers.get('content-length','')
    if not size.isdigit() or int(size)>12000000:
        raise HTTPException(413,"Upload limit is 12 MB")
    # Allow up to 20 files so picking a messy company directory of Excel/CSV sheets works in one upload.
    async with request.form(max_files=20,max_fields=24) as fields:
        yield fields

@app.get('/google/callback')
def google_callback(request:Request,state:str='',code:str=''):
    if session(request)!=sources.CENTRAL: raise HTTPException(403,'Operator sign-in required')
    return mailbox_sync.callback(request,state,code)

app.post('/google/push')(mailbox_sync.notification)

@app.post('/{action}')
@app.post('/claims/{rid}/{action}')
def change(action:str,request:Request,background:BackgroundTasks,rid:str='',f=Depends(forms)):
    sid=session(request)
    require(f.get('csrf')==request.session['csrf'],'Session expired. Reload before continuing.')
    actor=role(request) if sid==sources.CENTRAL else None
    key=f.get('key','')
    require(0<len(key)<100,'Missing request key')
    if action in ('reset','blank-demo','role'):
        require(sid!=sources.CENTRAL,'Demo only')
        if action in ('reset','blank-demo'):
            request.session.update(space=uid(),demo_role='AP executive',csrf=uid())
            if action=='blank-demo':
                with workspace(request.session['space']) as (blank,_):
                    blank['blank_demo']=True
                    blank['policy']={**worker.policy(blank),'strict':True}
        else:
            require(f.get('role') in ('AP executive','AP manager'),'Invalid role')
            request.session['demo_role']=f['role']
        return RedirectResponse('/runs/'+rid if rid else '/',303)
    if action=='operator':
        supplied=f.get('token','').encode()
        actor=next((name for name,token in credentials().items() if secrets.compare_digest(supplied,token.encode())),None)
        if not central_enabled() or not actor: raise HTTPException(403,'Invalid workspace credentials')
        request.session.update(operator=digest(supplied),role=actor,csrf=uid())
        return RedirectResponse('/imports',303)
    if action=='logout':
        request.session.clear()
        return RedirectResponse('/',303)
    if (actor or request.session.get('demo_role'))=='AP manager' and action in ('resolve-duplicate','verify-round','accept-link','investigate','responded','dispatch','draft','corrections'):
        raise HTTPException(403,'AP executive required')
    if actor=='AP manager' and action not in ('approve','reject','policy'):
        raise HTTPException(403,'Use an AP executive account to manage intake and exceptions.')
    if action in ('connect','sync','backfill'):
        if sid!=sources.CENTRAL: raise HTTPException(403,'Operator sign-in required')
        if action=='connect': return mailbox_sync.authorize(request)
        if action=='backfill':
            require(mailbox_sync.configured(),'Gmail is not configured')
            with workspace(sid) as (state,_):
                mail=state.get('gmail')
                require(mail and mail['email'].casefold()==os.environ['GMAIL_ADDRESS'].casefold(),'Connect Gmail first')
                mail.setdefault('backfill',now())
        else:
            sources.sync()
        mailbox_sync.wake.set()
        return RedirectResponse('/imports',303)
    if sid==sources.CENTRAL and action=='approve':
        if sources.source_name(): sources.sync()
        else:
            with workspace(sid) as (current,_):
                require(not current.get('last_sync') and current['dataset']!='Synthetic procurement','Connect the procurement source')
    files={}
    for file in f.getlist('files'):
        require(hasattr(file,'file') and file.filename,'Choose a file')
        raw=file.file.read(8000001)
        require(len(raw)<=8000000 and file.filename not in files,'Each file must have a unique name and be under 8 MB')
        files[file.filename]=raw
    sig=digest(str((action,rid,sorted((k,v) for k,v in f.items() if k!='files'),[(n,digest(v)) for n,v in files.items()])).encode())
    if action=='imports' and not rid:
        with workspace(sid) as (state,_):
            require(sid!=sources.CENTRAL or not sources.source_name(),'Manage the connected source instead')
            if key in state['requests']:
                old,url=state['requests'][key]
                require(sig==old,'This request key was already used.')
                return redirect(request,url)
            baseline=(state['version'],copy.deepcopy(state['posted']),state.get('applied',[]))
        try:
            data,import_report=sheet_agent.ingest(files,copy.deepcopy(baseline[1]))
        except Exception as ex:
            raise HTTPException(422,'Import cancelled. Check the base tables and optional advances. '+str(ex)[:180])
    with workspace(sid) as (s,q):
        reviewer=actor or s['reviewer']
        if key in s['requests']:
            old,url=s['requests'][key]
            require(sig==old,'This request key was already used.')
            return redirect(request,url)
        source_guard(s,sid)
        if rid:
            r=find(s,rid)
            refresh(s)
            if f.get('stamp')!=stamp(r):
                return RedirectResponse('/runs/'+rid+'?changed=1',303)
        reason=f.get('reason','').strip()
        if action=='resolve-duplicate' and rid:
            controls.resolve_duplicate(r,f.get('other',''),reason,reviewer,now(),require)
        elif action=='verify-round' and rid:
            proof=r.get('round_review')
            require(proof and r['status']=='Needs review' and not r.get('round_verified')
                    and not r.get('requested') and r.get('followup',{}).get('state')!='dispatched',
                    'Refresh the invoice before verifying.')
            value=f.get('amount','').strip()
            require(f.get('confirmed') and re.fullmatch(r'[+-]?[01](?:\.[0-9]{1,2})?',value),
                    'Confirm the signed amount printed on the PDF.')
            amount_paise=int(D(value)*100)
            expected=proof['expected']
            require(allowed_rounding(amount_paise,expected),'Check the sign and the one rupee rounding limit.')
            r.update(manual_only=True,round_verified=dict(proof=proof,actor=reviewer,time=now(),amount=amount_paise))
            r['events'].append([now(),f"{reviewer} verified {cash(amount_paise)} round-off against PDF. Calculated {cash(expected)}, residual {cash(expected-amount_paise)} within INR 1."])
            refresh(s)
        elif action in ('investigate','accept-link') and rid:
            require(r['status']=='Needs review' and not r.get('requested') and
                    r.get('followup',{}).get('state')!='dispatched','Return this invoice to review first')
            if action=='investigate':
                background.add_task(investigate,sid,rid,stamp(r))
            else:
                case=r.get('case',{})
                link=case.get('proposal')
                require(reason and link and case['state']=='awaiting confirmation' and
                        case['context']==agent.context(s,r)[0] and link==agent.unique(r,link['line']),
                        'Confirm a current unique proposal with a reason. Investigate again if balances changed.')
                r.setdefault('links',{})[str(link['line'])]=dict(link,version=s['version'])
                r['manual_only']=True
                case['state']='confirmed'
                r['events'].append([now(),f"{reviewer} linked line {link['line']} to {link['po']} / {link['receipt']} · {reason}"])
                refresh(s)
                if r['status']=='Needs review': background.add_task(investigate,sid,rid,stamp(r))
        elif action=='policy' and not rid:
            if sid==sources.CENTRAL or worker.human_only(): raise HTTPException(403,'Approval settings are locked by the workspace configuration.')
            p=worker.policy(s)
            if f.get('toggle'): p['strict']=not p['strict']
            else:
                try: low,high=int(f.get('limit','')),int(f.get('finance',''))
                except ValueError: raise HTTPException(422,'Use whole rupees')
                require(0<=low<=high<=10**10,'Check approval thresholds')
                p.update(limit=low,finance=high)
            s['policy']=p
            s.setdefault('policy_history',[]).append([now(),reviewer,p.copy()])
        elif action=='example-link' and not rid:
            require(sid!=sources.CENTRAL and s['dataset']=='Synthetic procurement','Demo workspace only')
            from zamp_ap.samples import invoice
            qty=f.get('qty')
            require(qty in ('10','25'),'Choose a demo quantity')
            buf=io.BytesIO()
            invoice(buf,'DEMO-'+qty,[('','',int(qty))])
            rid=intake.create(sid,s,q,'missing-references.pdf',buf.getvalue())
            s['runs'][rid]['demo']=True
            background.add_task(process,sid,rid,1)
        elif action=='morning' and not rid:
            require(sid!=sources.CENTRAL and not s['runs'] and s['dataset']=='Synthetic procurement','Reset Demo first for fresh balances.')
            for job in worker.morning(sid,s,q): background.add_task(process,sid,job,1)
        elif action=='recall' and rid:
            require(r['status']=='Approved' and r['decision'].get('automatic') and reason,'Choose an STP approval and give a reason')
            worker.recall(s,r,reason,reviewer)
        elif action in ('draft','dispatch','resume','responded') and rid and not (action=='resume' and r.get('requested')):
            require((r['status']=='Needs review' or (action in ('resume','responded') and r['status']=='Ready')) and not r.get('child'),'Only open exceptions can be followed up')
            worker.follow(s,r,action,f,sid!=sources.CENTRAL and r.get('demo'),require)
        elif action=='sample-mail':
            require(sid!=sources.CENTRAL,'Demo only')
            if rid:
                require(intake.replaceable(r) and r.get('mail',{}).get('thread')=='example-44','Choose the rejected demo email')
            clean=not rid and f.get('scenario')=='clean'
            mid='example-clean' if clean else ('example-reply' if rid else 'example-original')
            jobs=intake.ingest(sid,s,q,intake.sample_message(bool(rid),clean),mid,'example-42' if clean else 'example-44')
            rid=s['mail_seen'][mid][0]
            if jobs: background.add_task(process,sid,rid,1)
        elif action=='clarify' and rid:
            require(r['status']=='Needs review' and not r.get('requested') and not r.get('child') and intake.draft(r),'No outstanding supplier discrepancy')
            worker.follow(s,r,'dispatch',dict(to='Supplier',confirmed=True),False,require)
            r['requested']=now()
            r['events'].append([r['requested'],reviewer+' confirmed a supplier request was sent. Decision pending.'])
        elif action=='resume' and rid:
            require(r.get('requested') and not r.get('child') and r['status'] in ('Ready','Needs review'),'No pending clarification')
            r.pop('requested')
            r.pop('followup',None)
            r['events'].append([now(),reviewer+' resumed review after follow-up'])
        elif action=='follow-up' and rid:
            require(r['status']=='Rejected' and not r.get('child') and not r.get('requested'),'Only an outstanding rejection can await a reply')
            r['requested']=now()
            r['events'].append([r['requested'],reviewer+' confirmed a correction request was sent outside the app'])
        elif action=='resolve' and rid:
            require(r.get('link_hold') and reason and r['status']=='Needs review','Select an unresolved email and give a reason')
            target=f.get('parent')
            if target!='separate':
                parent=find(s,target)
                require(intake.replaceable(parent) and target!=rid and parent.get('vendor')==r.get('vendor') and r.get('vendor'),'Check supplier and rejected claim')
                intake.link(parent,rid)
                r.update(parent=target,claim=parent['claim'])
            r.pop('link_hold')
            r['events'].append([now(),reviewer+' confirmed email linkage · '+reason])
        elif action=='imports' and not rid:
            require(sid!=sources.CENTRAL or not sources.source_name(),'Manage the connected source instead')
            require(baseline==(s['version'],s['posted'],s.get('applied',[])),'Balances changed during import. Retry with current records.')
            try:
                advances.remaining(s,data)
            except Exception as ex:
                raise HTTPException(422,'Import cancelled. Check the base tables and optional advances. '+str(ex)[:180])
            try: sources.install(s,data,', '.join(sorted({Path(n).name for n in files})))
            except ValueError as ex: raise HTTPException(422,str(ex))
            s['import_report']=import_report
            s.pop('sync_error',None)
            s.pop('last_sync',None)
        elif (action=='uploads' and not rid) or (action=='revisions' and rid):
            require(1<=len(files)<=6 and (not rid or len(files)==1),'Choose up to six PDFs or one replacement')
            if len(files)>1:
                for name,raw in files.items():
                    require(name.lower().endswith('.pdf') and raw.startswith(b'%PDF-'),'Expected PDFs')
                    job=intake.create(sid,s,q,name,raw)
                    background.add_task(process,sid,job,1)
                s['requests'][key]=[sig,'/']
                return redirect(request,'/')
            name,raw=next(iter(files.items()))
            require(name.lower().endswith('.pdf') and raw.startswith(b'%PDF-'),'Expected a PDF')
            if rid:
                require(intake.replaceable(r),'Choose a rejected invoice or outstanding clarification')
            rid=intake.create(sid,s,q,name,raw,rid,r.get('mail') if rid else None)
            background.add_task(process,sid,rid,1)
        elif action=='retry' and rid:
            require(r['status']=='Failed','Only failed runs can retry')
            r.pop('reader_outage',None)
            r.update(status='Processing',attempt=r['attempt']+1,stages=pipeline.start(),started=now())
            r['events'].append([now(),'Retry requested'])
            background.add_task(process,sid,rid,r['attempt'])
        elif action=='corrections' and rid:
            require(r['status'] in ['Ready','Needs review'] and reason,'Provide a correction reason')
            field=f.get('field')
            require(field in r['evidence'],'Select an extracted field')
            new=uid()
            revision=copy.deepcopy(r)
            revision.update(id=new,parent=rid,status='Needs review',manual_only=True)
            revision.pop('followup',None)
            revision.pop('round_verified',None)
            revision.pop('links',None)
            revision.pop('case',None)
            value=f.get('value','').strip()
            page=int(f['page']) if f.get('page','').isdigit() else 0
            require(0<page<=r['pages'] and 0<len(value)<=256 and f.get('confirmed'),'Check the source page and confirm the printed value')
            # Preserve taxable-column metadata (amount_kind, line_taxes, tax_source) when a
            # reviewer verifies a field so GST reconciliation still runs on taxable lines.
            prior_field=r['evidence'][field]
            updated={k:prior_field[k] for k in ('amount_kind','line_taxes','tax_source') if k in prior_field}
            updated.update(value=value,verified=True,page=page,quote='Reviewer transcription',box=None)
            revision['evidence'][field]=updated
            revision['events'].append([now(),f"{reviewer} corrected {field} from {r['evidence'][field]['value']} to {value} on page {page} · {reason}"])
            r.update(status='Superseded',child=new)
            s['runs'][new]=revision
            rid=new
            refresh(s)
            if revision['status']=='Needs review': background.add_task(investigate,sid,rid,stamp(revision))
        elif action in ('approve','reject') and rid:
            require(r['status'] in ('Ready','Needs review','Duplicate blocked'),'This review is closed')
            route=approval_route(r,sid==sources.CENTRAL,s)
            actor=actor or request.session.get('demo_role','AP executive')
            if actor=='AP manager' and route!='AP manager':
                raise HTTPException(403,'This decision is not assigned to the manager.')
            if action=='approve':
                if route and route!=(actor or 'AP executive'):
                    raise HTTPException(403,'Approval unavailable. Check the assigned approver or workspace policy.')
                require(r['status']=='Ready' and r['alloc'],'Resolve all findings first')
                require(not r['competition'] or (reason and f.get('ack')),'Acknowledge competing claims and record your reason')
                require(not any(a['claim_id']==r['claim'] for a in s['posted']),'Already posted')
                worker.post(s,r,('Finance Approver' if actor=='AP manager' else 'AP')+' / '+reviewer,key,reason)
                balances(s['data'],s['posted'])
            else:
                require(reason,'Rejection requires a reason')
                r.pop('requested',None)
                r['status']='Rejected'
                if r.get('verified_overcharge'): r['events'].append([now(),'Verified overcharge included in vendor history'])
                if s.get('last_sync'): r['connected_source']=s['dataset']
                r['decision']=dict(actor=reviewer,time=now(),reason=reason,key=key,route=route)
                r['events'].append([now(),'Rejected by '+reviewer])
        else: raise HTTPException(404,'Unknown operation')
        if rid and action not in ('uploads','sample-mail','example-link'):
            s.setdefault('interventions',[]).append(dict(run=rid,claim=s['runs'][rid]['claim'],actor=reviewer,action=action,time=now()))
        refresh(s)
        url='/' if action=='approve' and f.get('origin')=='queue' else ('/runs/'+rid if rid else '/')
        s['requests'][key]=[sig,url]
        return redirect(request,url)




# One consumer per deployment. Keep source refresh independent of slow document reads.
stop_worker=threading.Event()
workers=[]

def mail_loop():
    while not stop_worker.is_set():
        mailbox_sync.wake.clear()
        try:
            mailbox_sync.sync(process)
        except Exception as error:
            with workspace(sources.CENTRAL) as (s,_):
                s['mail_error']='Mailbox refresh failed · '+type(error).__name__
        # Poll Gmail automatically on a short configurable cadence (default 15s, minimum 5s) while still waking instantly on events.
        try: poll_seconds=max(5,int(os.getenv('GMAIL_POLL_SECONDS','15')))
        except ValueError: poll_seconds=15
        mailbox_sync.wake.wait(poll_seconds)

def source_loop():
    while not stop_worker.is_set():
        sources.sync()
        stop_worker.wait(60)

@app.on_event('startup')
def start_workers():
    if not central_enabled(): return
    stop_worker.clear()
    for target,enabled in [(source_loop,sources.source_name()),(mail_loop,mailbox_sync.configured())]:
        if enabled:
            thread=threading.Thread(target=target,daemon=True)
            workers.append(thread)
            thread.start()

@app.on_event('shutdown')
def stop_workers():
    stop_worker.set()
    mailbox_sync.wake.set()
    for worker in workers: worker.join(timeout=2)
    workers.clear()
