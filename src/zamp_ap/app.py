from concurrent.futures import ThreadPoolExecutor
import subprocess, httpx
import hashlib, io, json, os, random, secrets, copy, re
from datetime import datetime,timezone,timedelta
from pathlib import Path
from fastapi import FastAPI, Request, BackgroundTasks, HTTPException, Depends
from fastapi.responses import RedirectResponse, Response, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from jinja2 import Environment,FileSystemLoader,select_autoescape
# Package-qualified imports and repo-root path constants for the src/ layout.
from zamp_ap.paths import ENV_FILE, SECRET_FILE, STATIC_DIR, SAMPLES_DIR, TEMPLATES_DIR
from zamp_ap.storage import workspace,document,initialize,transaction,list_spaces
from zamp_ap.procurement import imported,balances,D,key as po_key,receipt
from zamp_ap.rules import refresh,cash,allowed_rounding,routing_verified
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
    # Single unified AP account — AP manager / second token removed so one account approves all Ready bills.
    return {'AP executive':os.getenv('AP_ACCESS_TOKEN','')}

def role(req):
    # Support 1-click role switching between AP executive and Finance Manager via session.
    return 'Finance Manager' if req.session.get('role')=='Finance Manager' else 'AP executive'

def approval_route(r,central,s):
    # Route Ready invoices above the AP approval limit to Finance Manager (Maker-Checker).
    if r['status']!='Ready': return ''
    if r.get('requested') or r.get('followup',{}).get('state')=='dispatched': return 'Waiting'
    return worker.authority(s,r)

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
    # Validate operator token against AP_ACCESS_TOKEN regardless of active AP/Manager role so switching preserves Central Workspace.
    token=os.getenv('AP_ACCESS_TOKEN','')
    if central_enabled() and token and secrets.compare_digest(req.session.get('operator',''),digest(token.encode())):
        return sources.CENTRAL
    return req.session.setdefault('space',uid())

@app.exception_handler(HTTPException)
def problem(req,exc):
    # Return structured JSON errors when AJAX fetch callers request application/json; keep HTML for browser navigation.
    if 'application/json' in req.headers.get('accept','').lower():
        return JSONResponse({'detail':str(exc.detail)},status_code=exc.status_code)
    from html import escape
    return HTMLResponse(f'<main style="font:18px system-ui;margin:10%">{escape(str(exc.detail))}<p><a href="/">Return to invoice desk</a></p></main>',status_code=exc.status_code)

# Bounded concurrent worker pool so multi-PDF uploads extract in parallel instead of a sequential waterfall.
EXTRACTION_POOL=ThreadPoolExecutor(max_workers=4,thread_name_prefix='zamp-extract')
RETRY_BACKOFF=(15,60,180)
MAX_AUTO_RETRIES=len(RETRY_BACKOFF)

def dispatch_process(sid,rid,attempt):
    """Run synchronously under AP_TESTING=1, or submit to the parallel worker pool in runtime."""
    if os.getenv('AP_TESTING')=='1':
        process(sid,rid,attempt)
    else:
        EXTRACTION_POOL.submit(process,sid,rid,attempt)

def is_retryable_error(ex=None,outage=None):
    """Retry only transient service/network/timeout failures; fail fast on permanent PDF or auth errors."""
    if isinstance(ex,HTTPException): return False
    if isinstance(ex,httpx.HTTPStatusError):
        return ex.response.status_code in (429,500,502,503,504)
    if outage in ('Gemini','Independent PDF reader'): return True
    if ex is None: return False
    return isinstance(ex,(TimeoutError,httpx.TransportError,OSError))

def schedule_retry(r,reason=''):
    """Schedule bounded exponential-backoff retry (15s -> 60s -> 180s with jitter) up to MAX_AUTO_RETRIES."""
    used=int(r.get('auto_retries',0))
    if used>=MAX_AUTO_RETRIES:
        r.pop('next_retry_at',None)
        return False
    delay=round(RETRY_BACKOFF[used]*random.uniform(0.85,1.15),1)
    r['auto_retries']=used+1
    r['next_retry_at']=(datetime.now(timezone.utc)+timedelta(seconds=delay)).isoformat(timespec='milliseconds')
    r['events'].append([now(),f'Auto-retry {used+1}/{MAX_AUTO_RETRIES} scheduled in ~{int(round(delay))}s'+(f' · {reason}' if reason else '')])
    return True

def expire(r):
    if r['status']=='Processing' and (datetime.now(timezone.utc)-datetime.fromisoformat(r.get('started',r['events'][-1][0]))).total_seconds()>180:
        pipeline.fail(r,'Interrupted')
        if not schedule_retry(r,'interrupted'):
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
    at=datetime.now(timezone.utc)
    # Include unread Gmail reply counts so incoming replies and acknowledgements refresh live views immediately.
    changes=[(a['id'],a['status'],len(a.get('events',[])),bool(a.get('competition')),
              sum(1 for m in a.get('mail_replies',[]) if m.get('unread')),
              bool(a.get('receipt_watch') and at>=datetime.fromisoformat(a['receipt_watch']['next_check']))) for a in s['runs'].values()]
    return digest(json.dumps([s['version'],s.get('sync_error'),s.get('mail_error'),changes]).encode())

@app.get('/api/queue/status')
def queue_status(request:Request):
    with workspace(session(request)) as (s,_):
        return {'version':queue_version(s)}

@app.get('/auth')
def auth_page(request:Request):
    # Zero-token 1-click role picker allowing instant switching between AP Executive and Finance Manager.
    sid=session(request)
    raw_next=str(request.query_params.get('next') or '/').strip()
    next_url=raw_next if (raw_next.startswith('/') and not raw_next.startswith('//')) else '/'
    with workspace(sid) as (s,_):
        cap=worker.policy(s)['finance']
    return HTMLResponse(env.get_template('auth.html').render(
        csrf=request.session['csrf'],
        current_role=role(request),
        cap=cap,
        next_url=next_url,
    ),headers={'Cache-Control':'no-store'})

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
    # Resolve active workspace role (AP executive or Finance Manager) from session.
    actor=role(request)
    display_role='Finance Manager' if actor=='Finance Manager' else 'AP Executive'
    work={a['id']:worker.route(s,a,display_role) for a in runs}
    for job in runs:
        route=routes[job['id']]
        item=work[job['id']]
        item['gap']=worker.receipt_gap(job) if (job.get('internal_assignment') or {}).get('target')=='Receiving' else None
        case=job.get('case')
        if case and job['status']=='Needs review' and not item['waiting'] and not case.get('mode','').endswith('incomplete'):
            if case['context']==agent.context(s,job)[0]:
                item.update(case=case,target=case['target'],why=case['reason'])
                if case.get('proposal'): item['action']='Confirm order link'
                elif case.get('draft') and case['target']=='Procurement': item['action']='Ask procurement'
            elif not job.get('internal_assignment') and (case.get('proposal') or case.get('draft')):
                # Preserve fresh deterministic internal_assignment reasons (e.g. conflicting POs) instead of overwriting with stale-cache notice.
                item.update(why='Evidence changed. Refresh the recommendation.')
        if route:
            can_sign=route==actor or (actor=='Finance Manager' and route=='AP executive')
            item.update(mine=(route==actor),can_sign=can_sign,owner='AP' if route=='AP executive' else route)
            if route=='Waiting': item.update(bucket='Waiting',waiting=True,action='Check response')
        if actor=='Finance Manager' and job.get('manager_escalated') and job['status']=='Needs review':
            item.update(mine=True,owner='Finance Manager')
        elif actor=='AP executive' and job.get('manager_escalated') and job['status']=='Needs review':
            item.update(owner='Finance Manager')
        item['excess']=sum(max(0,x.get('gross_delta',0)) for x in job.get('comparison',[])) if job.get('verified_overcharge') else 0
        item['summary']={'Ready':'Matched within policy','Failed':'Reading failed','Processing':'Checking PDF',
                         'Duplicate blocked':'Previously approved','Approved':'Recorded for export',
                         'Superseded':'Replaced by revision','Rejected':'Claim rejected'}.get(job['status'],item['why'].split('. ')[0])
        if job['status']=='Failed' and job.get('next_retry_at'):
            item['summary']=f"Retrying automatically ({job.get('auto_retries',1)}/{MAX_AUTO_RETRIES})"
        if item['waiting']: item['summary']='Awaiting '+item['owner']
        elif item['gap']:
            gap=item['gap']
            item['summary']=f"{gap['requested']} billed, {gap['available']} available. Wait for {gap['missing']} more or ask Receiving?"
        elif item['bucket']=='Ready' and not job.get('competition'):
            item['summary']='PO and receipt matched · No duplicate found'
        if item['excess'] and job['status']=='Needs review':
            item['summary']=cash(item['excess'])+' overcharge including GST'
            if item['waiting']: item['summary']+=' · Awaiting '+item['owner']
        if job.get('duplicate_matches'):
            item['summary']='Possible repeat bill'
        if job.get('competition'): item['summary']+=' · Claims exceed available balance'
        # Surface unread plain-text Gmail replies immediately in My inbox without breaking Waiting tab membership.
        replies=job.get('mail_replies') or []
        unread=sum(1 for m in replies if m.get('unread'))
        item['unread_replies']=unread
        item['latest_reply']=replies[-1] if replies else None
        if unread and job['status'] in ('Needs review','Ready'):
            item['mine']=True
    at=datetime.now(timezone.utc)
    for job in runs:
        item=work[job['id']]
        if item['waiting']:
            item['wait']=worker.waiting_item(job,item['owner'],at)
    owned={a['id'] for a in runs if work[a['id']]['mine']}
    runs.sort(key=lambda a:(a['id'] not in owned,work[a['id']]['bucket']!='Ready'))
    next_run=next((item for item in runs if item!=r and item['id'] in owned),None)
    # Track eligible Ready invoices (no contention) that the active role is authorized to approve.
    ready_queue_ids=[
        a['id'] for a in runs
        if work[a['id']]['bucket']=='Ready'
        and (routes[a['id']]==actor or (actor=='Finance Manager' and routes[a['id']]=='AP executive'))
        and not a.get('competition')
    ]
    next_ready=next((a for a in runs if a['id'] in ready_queue_ids and (not r or a['id']!=r['id'])),None)
    can_approve=bool(r and r['status']=='Ready' and (routes[rid]==actor or (actor=='Finance Manager' and routes[rid]=='AP executive')))
    # Compute the dedicated Finance Manager view model only when viewing '/' as Finance Manager.
    mgr=dashboard.manager_summary(s,runs,work,routes,worker.policy(s)) if (page=='queue' and actor=='Finance Manager') else None
    return HTMLResponse(env.get_template('desk.html').render(work=work,board=dashboard.summary(runs, work) if page=='queue' else None,mgr=mgr,human_only=worker.human_only(),policy=worker.policy(s),display_role=display_role,
        order_lines=orders.overview(s['data'],s['posted'],runs,po) if page=='balances' else None,
        impact=worker.impact(runs,work),task=work[rid] if r else {},can_approve=can_approve,routes=routes,owned=owned,actor=actor,next_run=next_run,
        ready_queue_ids=ready_queue_ids,next_ready=next_ready,current_path=request.url.path,changed=request.query_params.get('changed'),s=s,r=r,runs=runs,
        readiness=release_checks.evidence(s,sources.source_name(),bool(os.getenv('DATABASE_URL')),
            reader.find_tesseract(),gemini_enabled()) if page=='imports' and sid==sources.CENTRAL else {},
        queue_version=queue_version(s),central=sid==sources.CENTRAL,login=central_enabled(),
        mail_ready=mailbox_sync.configured(),mail_missing=mailbox_sync.missing_config(),mail_callback=mailbox_sync.callback_url(),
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

def investigate(sid,rid,expected,use_model=False):
    with workspace(sid) as (s,_):
        r=find(s,rid)
        refresh(s)
        if r['status']!='Needs review' or stamp(r)!=expected: return
        token,pending=agent.context(s,r)
        snapshot=copy.deepcopy(r)
    # Provider tool selection requires an explicit opt-in.
    result=agent.investigate(snapshot,token,pending,document(sid,snapshot['hash']),worker.issue(snapshot),use_model)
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
        # Detect whether every page has selectable text (pure digital PDF) vs scanned/mixed pages.
        text_pages={n for n,p in enumerate(pdf.pages,1) if (p.extract_text() or '').strip()}
        has_text=bool(text_pages)
        is_digital=len(text_pages)==count
        mixed=0<len(text_pages)<count
        outage=None
        outage_exc=None
        independent_failed=False
        result=None
        raw_rows=[]
        scan_ocr=None
        verification_mode='text_layer' if is_digital else 'ocr'
        if ai and is_digital:
            # Digital PDF: run Gemini Vision and fast pdfplumber text extraction (~30ms) concurrently (zero Tesseract).
            with ThreadPoolExecutor(max_workers=1) as pool:
                model_future=pool.submit(reader.model,raw,count,deadline=deadline-10)
                try:
                    raw_rows=reader.independent(raw,deadline=deadline-10)
                except (OSError,subprocess.SubprocessError):
                    raw_rows=[]
                    independent_failed=True
                try:
                    result=model_future.result()
                except (httpx.HTTPError,TimeoutError,OSError,ValueError,KeyError,IndexError) as exc:
                    if not raw_rows: raise
                    outage='Gemini'
                    outage_exc=exc
                    label='Local PDF'
                # Preserve provisional Gemini reading as Failed whenever the independent PDF reader fails or times out.
                if not raw_rows:
                    outage='Independent PDF reader'
        elif ai and not is_digital:
            # Scanned/mixed PDF: unconditionally run deskewed TSV OCR on EVERY page (1..count) in parallel with blind Gemini.
            verification_mode='math_erp'
            with ThreadPoolExecutor(max_workers=1) as pool:
                ocr_future=pool.submit(reader.scan_ocr_pages,raw,count,deadline-10)
                try:
                    result=reader.model(raw,count,deadline=deadline-10)
                except (httpx.HTTPError,TimeoutError,OSError,ValueError,KeyError,IndexError) as exc:
                    with workspace(sid) as (s,_):
                        r=find(s,rid)
                        if r['attempt']==attempt and r['status']=='Processing':
                            pipeline.fail(r,'Gemini unavailable · '+type(exc).__name__)
                            r['reader_outage']='Gemini'
                            r['events'].append([now(),'Gemini unavailable · '+type(exc).__name__])
                            if is_retryable_error(exc,outage='Gemini'):
                                schedule_retry(r,'Gemini transient error')
                    return
                scan_ocr=ocr_future.result()
        else:
            # Offline fallback when Gemini is disabled: preserve local text / Tesseract path with single_reader guard.
            raw_rows=reader.independent(raw,deadline=deadline-10)
        ocr_rows=reader.ocr_lines(raw_rows) if raw_rows else []
        ocr_source=('Math + ERP verification' if verification_mode=='math_erp'
                    else 'PDF text layer' if is_digital
                    else 'PDF text + scan' if mixed
                    else ('Tesseract OCR' if ocr_rows else 'No OCR available'))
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
        if verification_mode=='math_erp':
            # Fetch workspace vendor/buyer IDs ONLY after blind Gemini extraction, strictly for the GSTIN Mod-36 checksum guard.
            with workspace(sid) as (s_ref,_):
                known_vendors=[v['identity_reference'] for v in s_ref['data']['Vendors']]
                known_buyers=list({p['buyer_id'] for p in s_ref['data']['PO_Lines']})
            fields=reader.verify_scan(result,count,scan_ocr=scan_ocr,known_vendors=known_vendors,known_buyers=known_buyers,deadline=deadline-3)
        else:
            fields=reader.verify(result,raw_rows)
            # Graceful non-waterfall fallback: only fall back to Math + ERP when the digital text reader succeeded
            # (not an outage) yet grounded zero core headers (garbled embedded font). Never override an outage or clean disagreement.
            if ai and is_digital and not outage and not independent_failed:
                ev=fields['evidence']
                core=('supplier','identity','invoice','net','gross')
                present_core=[k for k in core if ev[k]['value']]
                verified_core=sum(1 for k in present_core if ev[k]['verified'])
                if raw_rows and present_core and verified_core==0:
                    with workspace(sid) as (s_ref,_):
                        known_vendors=[v['identity_reference'] for v in s_ref['data']['Vendors']]
                        known_buyers=list({p['buyer_id'] for p in s_ref['data']['PO_Lines']})
                    scan_ocr=reader.scan_ocr_pages(raw,count,deadline-10)
                    fields=reader.verify_scan(result,count,scan_ocr=scan_ocr,
                                              known_vendors=known_vendors,known_buyers=known_buyers,deadline=deadline-3)
                    verification_mode='math_erp'
                    ocr_source='Math + ERP fallback'
            else:
                covered={f['page'] for f in fields['evidence'].values() if f['verified']}
                missing=set(range(1,count+1))-covered
                if missing:
                    fields['components'].append('Unverified PDF pages '+', '.join(map(str,sorted(missing)))+'. Check for omitted items or separate invoices.')
        if verification_mode=='math_erp' and scan_ocr:
            scan_rows=scan_ocr.get('rows',[])
            ocr_rows=reader.ocr_lines(scan_rows)
            if scan_rows and not single_reader:
                from zamp_ap import recovery
                with workspace(sid) as (state_ref,_):
                    preview=copy.deepcopy(state_ref)
                preview_run=find(preview,rid)
                preview_run['verification_mode']=verification_mode
                quads=scan_ocr.get('quads',{})
                if quads: fields['photo_quads']=quads
                preview_run['id_pools']={'identity':known_vendors,'buyer':known_buyers}
                recovery.resolve(preview,preview_run,raw,fields,scan_rows,ocr_rows,deadline-3)
                if quads:
                    reader.restore_photo_boxes(fields,ocr_rows,quads)
                    fields.pop('photo_quads')
        if mixed and not ai:
            single_reader=True
        # Extract AP-focused financial numbers when text-layer/OCR lines were captured.
        financials=reader.extract_financials(ocr_rows) if ocr_rows else {}
        # Flag explicit OCR timeouts when Tesseract returned zero rows so UI shows Retry instead of 20+ field errors.
        ocr_timed_out=bool(scan_ocr and scan_ocr.get('timed_out') and not ocr_rows)
        stage2_summary=('OCR timed out · retry reading' if ocr_timed_out
                        else f'{ocr_source} · {fields["count"]} rows' if verification_mode=='math_erp'
                        else f'{ocr_source} · {len(ocr_rows)} lines')
        stage(2,stage2_summary,**fields,ocr_rows=ocr_rows,ocr_source=ocr_source,single_reader=single_reader,
              verification_mode=verification_mode,financials=financials,ocr_timed_out=ocr_timed_out)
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
                if is_retryable_error(outage_exc,outage=outage):
                    schedule_retry(r,outage+' transient error')
                return
            r.pop('reader_outage',None)
            r.pop('next_retry_at',None)
            r['auto_retries']=0
            refresh(s,r,advance)
            r['stages'][5]['duration_ms']=round((perf_counter()-clock)*1000,2)
            for step in r['stages'][3:]:
                r['events'].append([now(),step['name']+' · '+step['summary']])
            r['events'].append([now(),'Review complete · '+r['status']])
            r['route_on_read']=sid!=sources.CENTRAL and not worker.policy(s)['strict']
            worker.settle(s)
            investigate_stamp=stamp(r) if r['status']=='Needs review' else None
        if investigate_stamp:
            # Dispatch real Gemini agent investigation asynchronously in runtime so extraction stays fast (~5s),
            # while running synchronously under AP_TESTING=1 for deterministic tests.
            if os.getenv('AP_TESTING')=='1':
                investigate(sid,rid,investigate_stamp)
            else:
                EXTRACTION_POOL.submit(investigate,sid,rid,investigate_stamp)
    except Exception as ex:
        with workspace(sid) as (s,_):
            r=find(s,rid)
            if r['attempt']==attempt and r['status']=='Processing':
                pipeline.fail(r,'Reader failed · '+type(ex).__name__)
                r['events'].append([now(),'Reader failed · '+type(ex).__name__+' · check PDF, reader settings or connection'])
                if is_retryable_error(ex):
                    schedule_retry(r,type(ex).__name__)

async def forms(request:Request):
    size=request.headers.get('content-length','')
    if not size.isdigit() or int(size)>12000000:
        raise HTTPException(413,"Upload limit is 12 MB")
    # Allow up to 20 files and 120 form fields so folder imports and multi-field unified verification work in one submit.
    async with request.form(max_files=20,max_fields=120) as fields:
        yield fields

@app.get('/google/callback')
def google_callback(request:Request,state:str='',code:str=''):
    if session(request)!=sources.CENTRAL: raise HTTPException(403,'Operator sign-in required')
    return mailbox_sync.callback(request,state,code)

app.post('/google/push')(mailbox_sync.notification)

@app.post('/imports/preview')
def preview_import(request:Request,f=Depends(forms)):
    """Read-only dry-run validation of uploaded spreadsheets before replacing workspace procurement records."""
    sid=session(request)
    require(f.get('csrf')==request.session['csrf'],'Session expired. Reload before continuing.')
    files={}
    for file in f.getlist('files'):
        require(hasattr(file,'file') and file.filename,'Choose a file')
        raw=file.file.read(8000001)
        require(len(raw)<=8000000 and file.filename not in files,'Each file must have a unique name and be under 8 MB')
        files[file.filename]=raw
    require(bool(files),'Choose at least one Excel or CSV file')
    with workspace(sid) as (state,_):
        require(sid!=sources.CENTRAL or not sources.source_name(),'Manage the connected source instead')
        posted=copy.deepcopy(state['posted'])
        applied=copy.deepcopy(state.get('applied',[]))
        replacing=dict(
            dataset=state['dataset'],
            suppliers=len(state['data'].get('Vendors',[])),
            po_lines=len(state['data'].get('PO_Lines',[])),
            receipts=len(state['data'].get('Receipts',[])),
            advances=len(state['data'].get('Advances',[])),
        )
    try:
        # Validate both schema mapping and advance balances in-memory without touching stored workspace state.
        data,report=sheet_agent.ingest(files,posted)
        advances.remaining({'data':data,'applied':applied},data)
    except Exception as ex:
        raise HTTPException(422,'Validation failed. Check the required columns and sample workbook. '+str(ex)[:200])
    return JSONResponse({
        'ok':True,
        'replacing':replacing,
        'report':{
            'engine':report['engine'],
            'files_scanned':report['files_scanned'],
            'mapped':[
                {'file':m['file'],'tab':m['tab'],'target':m['target'],'rows':m['rows'],'column_pairs':m['column_pairs']}
                for m in report['mapped']
            ],
            'skipped_count':len(report['skipped']),
            'skipped_sample':report['skipped'][:5],
            'ignored_count':len(report['ignored']),
            'ignored_sample':report['ignored'][:5],
        },
    })

@app.post('/{action}')
@app.post('/claims/{rid}/{action}')
def change(action:str,request:Request,background:BackgroundTasks,rid:str='',f=Depends(forms)):
    sid=session(request)
    require(f.get('csrf')==request.session['csrf'],'Session expired. Reload before continuing.')
    actor=role(request) if sid==sources.CENTRAL else None
    key=f.get('key','')
    require(0<len(key)<100,'Missing request key')
    if action in ('reset','blank-demo'):
        require(sid!=sources.CENTRAL,'Demo only')
        request.session.update(space=uid(),csrf=uid())
        if action=='blank-demo':
            with workspace(request.session['space']) as (blank,_):
                blank['blank_demo']=True
                blank['policy']={**worker.policy(blank),'strict':True}
        return RedirectResponse('/runs/'+rid if rid else '/',303)
    if action=='auth-login':
        # Zero-token 1-click role switch between AP executive and Finance Manager inside the current workspace.
        chosen=f.get('role','').strip()
        require(chosen in ('AP executive','Finance Manager'),'Select a valid role.')
        request.session['role']=chosen
        raw_next=f.get('next','/').strip()
        dest=raw_next if (raw_next.startswith('/') and not raw_next.startswith('//')) else '/'
        return RedirectResponse(dest,303)
    if action=='operator':
        supplied=f.get('token','').encode()
        actor=next((name for name,token in credentials().items() if secrets.compare_digest(supplied,token.encode())),None)
        if not central_enabled() or not actor: raise HTTPException(403,'Invalid workspace credentials')
        request.session.update(operator=digest(supplied),role='AP executive',csrf=uid())
        return RedirectResponse('/imports',303)
    if action=='logout':
        request.session.clear()
        return RedirectResponse('/',303)
    if action=='central-reset':
        # Operator-only clean reset of Central Workspace invoices/postings/sheets so demos can be
        # cleared anytime while preserving the encrypted Gmail OAuth token and history cursor.
        if sid!=sources.CENTRAL: raise HTTPException(403,'Operator sign-in required')
        with workspace(sources.CENTRAL) as (state,q):
            gmail=copy.deepcopy(state.get('gmail'))
            if gmail:
                gmail.pop('backfill',None)
                gmail.pop('backfill_completed',None)
            old_version=int(state.get('version',1))
            reviewer=state.get('reviewer','AP executive')
            # Delete stored PDF binaries for old runs in Central Workspace within the same transaction.
            q('DELETE FROM documents WHERE space=?',sources.CENTRAL)
            state.clear()
            state.update(
                data=seeded(),
                dataset='Synthetic procurement',
                version=old_version+1,
                posted=[],
                applied=[],
                runs={},
                requests={},
                reviewer=reviewer,
            )
            if gmail:
                state['gmail']=gmail
        if sources.source_name():
            sources.sync()
        dest=f.get('next','').strip()
        return RedirectResponse(dest if dest in ('/','/imports') else '/imports',303)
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
        # Allow Dashboard "Sync Gmail" to return straight to '/' while blocking arbitrary external redirects.
        dest=f.get('next','').strip()
        return RedirectResponse(dest if dest in ('/','/imports') else '/imports',303)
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
            p=worker.policy(s)
            current_actor=role(request)
            if f.get('toggle'):
                if sid==sources.CENTRAL or worker.human_only(): raise HTTPException(403,'Approval settings are locked by the workspace configuration.')
                p['strict']=not p['strict']
            elif f.get('finance','').strip() and not f.get('limit','').strip():
                # Allow Finance Manager to adjust the Maker-Checker AP approval limit even when strict manual mode is locked.
                if current_actor!='Finance Manager': raise HTTPException(403,'Only Finance Manager can update the AP approval limit.')
                try:
                    high=int(f.get('finance',''))
                except ValueError: raise HTTPException(422,'Use whole rupees')
                require(0<=high<=10**10,'Check approval threshold')
                p['finance']=high
                # Record policy limit changes in the governance feed for executive visibility.
                s.setdefault('interventions',[]).append(dict(run='',claim='',actor='Finance Manager',action='policy',detail=f'AP limit set to ₹{high:,}',time=now()))
            else:
                if sid==sources.CENTRAL or worker.human_only(): raise HTTPException(403,'Approval settings are locked by the workspace configuration.')
                try:
                    low=int(f.get('limit',''))
                    high=int(f.get('finance','')) if f.get('finance','').strip() else max(low,p['finance'])
                except ValueError: raise HTTPException(422,'Use whole rupees')
                require(0<=low<=high<=10**10,'Check approval thresholds')
                p.update(limit=low,finance=high)
            s['policy']=p
            s.setdefault('policy_history',[]).append([now(),reviewer,p.copy()])
        elif action=='escalate-manager' and rid:
            # AP Executive can escalate any open exception directly into the Finance Manager's inbox.
            require(r['status']=='Needs review' and not r.get('child'),'Only open exceptions can be escalated to Finance Manager.')
            note=f.get('reason','').strip() or 'Escalated by AP for Finance Manager review.'
            r['manager_escalated']=dict(by=reviewer,time=now(),reason=note)
            r['events'].append([now(),f"{reviewer} escalated to Finance Manager · {note}"])
        elif action=='return-to-ap' and rid:
            # Two-way Maker-Checker loop: Finance Manager returns an escalated exception to AP with guidance.
            if role(request)!='Finance Manager':
                raise HTTPException(403,'Finance Manager role required')
            require(r['status']=='Needs review' and not r.get('child') and r.get('manager_escalated'),
                    'Only an escalated invoice can be returned to AP')
            require(reason,'Enter guidance for AP before returning this invoice')
            r.pop('manager_escalated',None)
            r['manager_note']=dict(actor='Finance Manager',time=now(),note=reason)
            r['events'].append([now(),f'Finance Manager returned to AP · {reason}'])
        elif action=='example-link' and not rid:
            require(sid!=sources.CENTRAL and s['dataset']=='Synthetic procurement','Demo workspace only')
            from zamp_ap.samples import invoice
            qty=f.get('qty')
            require(qty in ('10','25'),'Choose a demo quantity')
            buf=io.BytesIO()
            invoice(buf,'DEMO-'+qty,[('','',int(qty))])
            rid=intake.create(sid,s,q,'missing-references.pdf',buf.getvalue())
            s['runs'][rid]['demo']=True
            background.add_task(dispatch_process,sid,rid,1)
        elif action=='morning' and not rid:
            require(sid!=sources.CENTRAL and not s['runs'] and s['dataset']=='Synthetic procurement','Reset Demo first for fresh balances.')
            for job in worker.morning(sid,s,q): background.add_task(dispatch_process,sid,job,1)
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
            if jobs: background.add_task(dispatch_process,sid,rid,1)
        elif action=='clarify' and rid:
            require(r['status']=='Needs review' and not r.get('requested') and not r.get('child') and intake.draft(r),'No outstanding supplier discrepancy')
            worker.follow(s,r,'dispatch',dict(to='Supplier',confirmed=True),False,require)
            r['requested']=now()
            r['events'].append([r['requested'],reviewer+' confirmed a supplier request was sent. Decision pending.'])
        elif action=='monitor-receipt' and rid:
            worker.monitor_receipt(r,reviewer,datetime.now(timezone.utc),require)
        elif action=='stop-monitoring' and rid:
            require(r.get('receipt_watch'),'This invoice is no longer being monitored.')
            r.pop('receipt_watch')
            r['events'].append([now(),reviewer+' returned the receipt shortage to AP for review'])
        elif action=='ack-reply' and rid:
            # Mark all unread plain-text Gmail replies on this invoice as reviewed by AP.
            replies=r.get('mail_replies') or []
            unread_items=[m for m in replies if m.get('unread')]
            require(unread_items,'No unread replies to review.')
            for m in unread_items:
                m['unread']=False
                m['reviewed_by']=reviewer
                m['reviewed_at']=now()
            r['events'].append([now(),f"{reviewer} reviewed {len(unread_items)} email reply(s)"])
        elif action=='apply-reply-link' and rid:
            # Apply a verified PO/GRN reference named in a vendor email reply ONLY after human click and live recheck.
            require(r['status']=='Needs review' and not r.get('requested') and not r.get('child'),
                    'Return this invoice to review before applying an order link.')
            reply_id=f.get('reply_id','').strip()
            entry=next((m for m in r.get('mail_replies',[]) if m.get('id')==reply_id),None)
            require(entry and entry.get('suggested_link'),'No verified order suggestion is available for this reply.')
            require(not entry.get('security_warning') and not entry.get('sender_mismatch'),
                    'Verify sender identity and security alerts before applying a suggested link.')
            require(routing_verified(r),'Verify invoice identity and reading checks before linking an order.')
            link=entry['suggested_link']
            po_bal,rec_bal=balances(s['data'],s['posted'])
            po_key=(link['po'],link['order_line'])
            rec_key=(link['receipt'],link['receipt_line'])
            qty=D(str(link['qty']))
            require(po_key in po_bal and rec_key in rec_bal and min(po_bal[po_key][0],rec_bal[rec_key])>=qty,
                    'The referenced order or receipt no longer has enough available quantity.')
            r.setdefault('links',{})[str(link['line'])]=dict(link,version=s['version'])
            r['manual_only']=True
            entry['applied_link']=True
            entry['unread']=False
            entry['reviewed_by']=reviewer
            entry['reviewed_at']=now()
            r['events'].append([now(),f"{reviewer} linked line {link['line']} to {link['po']} / {link['receipt']} from Gmail reply by {entry['sender'] or 'supplier'}"])
            refresh(s)
            if r['status']=='Needs review': background.add_task(investigate,sid,rid,stamp(r))
        elif action=='sample-text-reply' and rid:
            # Demo-only helper feeding a synthetic plain-text reply through the exact production intake.ingest() path.
            require(sid!=sources.CENTRAL,'Demo only')
            require(r['status'] in ('Needs review','Ready') and not r.get('child'),'Choose an open invoice.')
            scenario=f.get('scenario','po').strip()
            require(scenario in ('po','delivery','credit','bank'),'Select a valid reply scenario.')
            raw_reply=intake.sample_text_reply(r,scenario)
            thread_id=(r.get('mail') or {}).get('thread') or f'demo-thread-{rid[:8]}'
            intake.ingest(sid,s,q,raw_reply,f'sample-reply-{uid()[:8]}',thread_id)
        elif action=='verify-supplier-email' and rid:
            # States 1 & 2 (and insufficient_evidence/ambiguous): use real Resend delivery via supplier.send_verification()
            # with retry-safe idempotency, or save an editable transparent draft when Resend is not configured.
            require(r['status']=='Needs review' and not r.get('child'),
                    'Only open reviews can email the supplier for verification.')
            require((r.get('followup') or {}).get('state') not in ('accepted','dispatched','sent_manually'),
                    'A supplier verification request was already sent for this invoice.')
            inv_no=str(r['evidence'].get('invoice',{}).get('value') or r['name'])
            sup_name=str(r['evidence'].get('supplier',{}).get('value') or 'your company')
            sup_id=str(r['evidence'].get('identity',{}).get('value') or 'missing GSTIN')
            custom_msg=f.get('message','').strip()
            msg=custom_msg or (
                f"Hello {sup_name}, regarding invoice {inv_no}: the supplier identifier printed on the invoice "
                f"({sup_name} / {sup_id}) does not match or could not be clearly verified against our company records. "
                f"Please confirm your legal name and GSTIN or send a clear corrected invoice."
            )
            delivery_state,provider_id=supplier.send_verification(s,r,msg)
            require(delivery_state!='duplicate','A supplier verification request was already sent for this invoice.')
            if delivery_state=='accepted':
                r['events'].append([now(),f"{reviewer} sent supplier verification email for {inv_no} (accepted by Resend · id {provider_id})"])
            elif delivery_state=='failed':
                r['events'].append([now(),f"{reviewer} attempted supplier verification email for {inv_no} · provider delivery failed (retry safe)"])
            else:
                r['events'].append([now(),f"{reviewer} prepared supplier verification draft for {inv_no} (email provider not configured)"])
        elif action=='mark-supplier-sent' and rid:
            # Honest manual-send tracking when AP sends the edited draft from their own email client.
            require(r['status']=='Needs review' and not r.get('child') and not r.get('requested'),
                    'Only open reviews can be marked sent manually.')
            require((r.get('followup') or {}).get('state') not in ('accepted','dispatched','sent_manually'),
                    'A supplier verification request was already sent for this invoice.')
            inv_no=str(r['evidence'].get('invoice',{}).get('value') or r['name'])
            msg=f.get('message','').strip()[:4000]
            if not msg:
                msg=str((r.get('followup') or {}).get('message') or '').strip()
            require(msg,'Enter the verification message before marking as sent.')
            r['followup']=dict(to='Supplier',state='sent_manually',channel='Manual (marked sent by AP)',
                               message=msg,time=now(),
                               next_check=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat())
            r['requested']=now()
            r['events'].append([r['requested'],f"{reviewer} marked supplier verification email as sent manually for {inv_no}"])
        elif action=='escalate-suspended' and rid:
            # State 3: allow escalating a possible suspended-vendor match to Procurement when a noisy/unverified
            # scan may have misread an approved supplier, instead of forcing a blind rejection.
            require(r['status']=='Needs review' and not r.get('child') and not r.get('requested'),
                    'Only open reviews can be escalated.')
            vm=review_ui.vendor_matches(r,s['data']['Vendors'],s['data']['PO_Lines'],s['data']['Receipts'])
            inv_no=str(r['evidence'].get('invoice',{}).get('value') or r['name'])
            sup_name=str(r['evidence'].get('supplier',{}).get('value') or 'unknown supplier')
            sup_id=str(r['evidence'].get('identity',{}).get('value') or 'missing GSTIN')
            matched=vm['top_vendor'] or {}
            signals=', '.join(vm['suspended_match_signals']) or 'vendor register status'
            scan_note='The scan reading is unverified and could be an OCR misread.' if vm['suspended_scan_unverified'] else 'The supplier reading is verified.'
            msg=(
                f"Invoice {inv_no} matched suspended vendor {matched.get('legal_name',sup_name)} "
                f"({matched.get('identity_reference',sup_id)}) on: {signals}. "
                f"Printed on invoice: {sup_name} / {sup_id}. {scan_note} "
                f"Please confirm whether this vendor is suspended or if the noisy scan misread an approved supplier before we reject."
            )
            worker.follow(s,r,'dispatch',dict(to='Procurement',confirmed=True,message=msg),
                          sid!=sources.CENTRAL and r.get('demo'),require)
            r['events'].append([now(),f"{reviewer} escalated possible suspended-vendor match for {inv_no} to Procurement"])
        elif action=='add-vendor' and rid:
            # State 4: separate onboarding request from approval! Store pending request separately from
            # the authoritative Vendor Master and keep the invoice unverified/blocked until an authoritative
            # Vendor Master workbook import supplies the vendor with status='approved'.
            require(r['status']=='Needs review' and not r.get('child'),
                    'Only open reviews can request vendor onboarding.')
            legal_name=f.get('legal_name','').strip()
            gstin=re.sub(r'[^A-Z0-9]','',f.get('identity_reference','').upper())
            require(0<len(legal_name)<=200 and 5<=len(gstin)<=32,
                    'Provide a valid legal name and GSTIN / supplier ID.')
            existing=s['data']['Vendors']
            require(not any(re.sub(r'[^A-Z0-9]','',str(v.get('identity_reference') or '').upper())==gstin for v in existing),
                    f'GSTIN {gstin} already exists in Vendor Master.')
            pending=s.setdefault('pending_vendors',{})
            require(gstin not in pending,f'Onboarding request for {gstin} is already pending Procurement approval.')
            pending[gstin]=dict(
                legal_name=legal_name,identity_reference=gstin,status='pending',
                requested_by=reviewer,requested_at=now(),claim_id=r['claim'],run_id=rid,
            )
            r['events'].append([now(),f"{reviewer} requested vendor onboarding for {legal_name} ({gstin}) · pending Procurement approval in Vendor Master"])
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
            # Explicitly pass trusted provenance so pending onboarding requests reconcile only against authoritative imports.
            try: sources.install(s,data,', '.join(sorted({Path(n).name for n in files})),trusted=True,provenance='workbook_import')
            except ValueError as ex: raise HTTPException(422,str(ex))
            s['import_report']=import_report
            s.pop('sync_error',None)
            s.pop('last_sync',None)
        elif (action=='uploads' and not rid) or (action=='revisions' and rid):
            require(1<=len(files)<=6 and (not rid or len(files)==1),'Choose up to six PDFs or one replacement')
            if len(files)>1:
                # Dispatch every uploaded PDF into the concurrent worker pool after commit (no sequential batch waterfall).
                for name,raw in files.items():
                    require(name.lower().endswith('.pdf') and raw.startswith(b'%PDF-'),'Expected PDFs')
                    job=intake.create(sid,s,q,name,raw)
                    background.add_task(dispatch_process,sid,job,1)
                s['requests'][key]=[sig,'/']
                return redirect(request,'/')
            name,raw=next(iter(files.items()))
            require(name.lower().endswith('.pdf') and raw.startswith(b'%PDF-'),'Expected a PDF')
            if rid:
                require(intake.replaceable(r),'Choose a rejected invoice or outstanding clarification')
            rid=intake.create(sid,s,q,name,raw,rid,r.get('mail') if rid else None)
            background.add_task(dispatch_process,sid,rid,1)
        elif action=='retry' and rid:
            require(r['status']=='Failed' or (r['status']=='Needs review' and r.get('ocr_timed_out')),
                    'Only failed or timed-out runs can retry')
            # Manual retry resets auto-retry budget and timed-out flag and runs immediately.
            r.pop('reader_outage',None)
            r.pop('next_retry_at',None)
            r.pop('ocr_timed_out',None)
            r['auto_retries']=0
            r.update(status='Processing',attempt=r['attempt']+1,stages=pipeline.start(),started=now())
            r['events'].append([now(),'Retry requested'])
            background.add_task(dispatch_process,sid,rid,r['attempt'])
        elif action=='verify-fields' and rid:
            # Unified single-submission verification: confirm unchanged readings without typing a reason,
            # or edit incorrect/missing readings with a documented reason, creating ONE atomic revision.
            require(r['status'] in ('Ready','Needs review') and not r.get('child') and not r.get('requested')
                    and (r.get('followup') or {}).get('state')!='dispatched',
                    'Return this invoice to review before verifying readings.')
            require(r.get('vendor_status')!='suspended' and r.get('matched_vendor_status')!='suspended',
                    'Suspended vendor invoices cannot be verified here.')
            keys=[k for k in f.getlist('verify_keys') if k in r['evidence']]
            confirm_pair=f.get('confirm_supplier_pair')=='1'
            # Single-click Accept on blurry/unreadable scans: confirm all extracted non-empty readings in one revision.
            confirm_all=f.get('confirm_all_readings')=='1'
            new=uid()
            revision=copy.deepcopy(r)
            revision.update(id=new,parent=rid,status='Needs review',manual_only=True)
            revision.pop('followup',None)
            revision.pop('round_verified',None)
            revision.pop('links',None)
            revision.pop('case',None)
            confirmed_keys=[]
            corrected_keys=[]
            if confirm_all:
                # Never silently confirm empty/missing fields; deterministic 3-way match and math still re-run in refresh().
                plan=review_ui.verification_plan(r,s['data']['Vendors'],s['data']['PO_Lines'])
                for item in plan['fields']:
                    k=item['key']
                    if k not in revision['evidence']:
                        continue
                    prior_field=r['evidence'][k]
                    if not str(prior_field.get('value') or '').strip():
                        continue
                    revision['evidence'][k]=dict(prior_field,verified=True,page=item['page'])
                    confirmed_keys.append(k)
                if confirmed_keys:
                    revision['events'].append([now(),f"{reviewer} confirmed {len(confirmed_keys)} extracted readings from blurry scan"])
            else:
                if confirm_pair:
                    sup_page=review_ui.supplier_confirmation_page(r,s['data']['Vendors'])
                    require(sup_page,'Supplier pair is no longer eligible for single confirmation.')
                    for sf in ('supplier','identity'):
                        revision['evidence'][sf]['verified']=True
                        confirmed_keys.append(sf)
                    sup_val=revision['evidence'].get('supplier',{}).get('value','')
                    id_val=revision['evidence'].get('identity',{}).get('value','')
                    revision['events'].append([now(),f"{reviewer} confirmed supplier {sup_val} ({id_val}) against PDF page {sup_page}"])
                for k in keys:
                    if confirm_pair and k in ('supplier','identity'):
                        continue
                    if not f.get(f'checked__{k}'):
                        continue
                    mode=f.get(f'mode__{k}','confirm').strip()
                    raw_page=str(f.get(f'page__{k}','')).strip()
                    page=int(raw_page) if raw_page.isdigit() else 0
                    require(0<page<=r['pages'],f'Check source page for {review_ui.field_label(k)}.')
                    prior_field=r['evidence'][k]
                    orig_val=str(prior_field.get('value') or '').strip()
                    new_val=f.get(f'value__{k}','').strip()
                    field_reason=f.get(f'reason__{k}','').strip()
                    # Unchanged confirmation needs NO typed reason; edited or missing values REQUIRE a reason.
                    if mode=='confirm' and orig_val and (not new_val or new_val==orig_val):
                        revision['evidence'][k]=dict(prior_field,verified=True,page=page)
                        revision['events'].append([now(),f"{reviewer} confirmed {k} ({orig_val}) against PDF page {page}"])
                        confirmed_keys.append(k)
                    else:
                        require(0<len(new_val)<=256,f'Enter the printed value for {review_ui.field_label(k)}.')
                        require(field_reason,f'Enter a correction reason for edited field {review_ui.field_label(k)}.')
                        updated={p:prior_field[p] for p in ('amount_kind','line_taxes','tax_source') if p in prior_field}
                        updated.update(value=new_val,verified=True,page=page,quote='Reviewer transcription',box=None)
                        revision['evidence'][k]=updated
                        revision['events'].append([now(),f"{reviewer} corrected {k} from {orig_val or 'missing'} to {new_val} on page {page} · {field_reason}"])
                        corrected_keys.append(k)
            require(confirmed_keys or corrected_keys,'Tick at least one reading to confirm or edit.')
            r.update(status='Superseded',child=new)
            s['runs'][new]=revision
            rid=new
            refresh(s)
            if revision['status']=='Needs review': background.add_task(investigate,sid,rid,stamp(revision))
        elif action in ('corrections','verify-supplier') and rid:
            if action=='verify-supplier':
                page=review_ui.supplier_confirmation_page(r,s['data']['Vendors'])
                require(page and f.get('confirmed')=='supplier-pdf',
                        'Check the supplier name and GSTIN on the current PDF.')
            else:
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
            if action=='verify-supplier':
                # Confirm the original evidence atomically for BOTH supplier and identity in 1 click
                # so the human never hits a 2-click loop after verifying the PDF.
                for field in ('supplier','identity'):
                    revision['evidence'][field]['verified']=True
                sup_val=revision['evidence'].get('supplier',{}).get('value','')
                id_val=revision['evidence'].get('identity',{}).get('value','')
                revision['events'].append([now(),f"{reviewer} confirmed supplier {sup_val} ({id_val}) against PDF page {page}"])
            else:
                value=f.get('value','').strip()
                page=int(f['page']) if f.get('page','').isdigit() else 0
                require(0<page<=r['pages'] and 0<len(value)<=256 and f.get('confirmed'),'Check the source page and confirm the printed value')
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
            current_actor=role(request)
            route=approval_route(r,sid==sources.CENTRAL,s)
            if action=='approve':
                # Enforce Maker-Checker server-side: invoices above AP limit require Finance Manager approval.
                allowed=route==current_actor or (current_actor=='Finance Manager' and route=='AP executive')
                require(r['status']=='Ready' and r['alloc'] and allowed,
                        'Requires Finance Manager approval for invoices above the AP limit')
                require(not r['competition'] or (reason and f.get('ack')),'Acknowledge competing claims and record your reason')
                require(not any(a['claim_id']==r['claim'] for a in s['posted']),'Already posted')
                approver_label=('Finance Manager / ' if current_actor=='Finance Manager' else 'AP / ')+reviewer
                worker.post(s,r,approver_label,key,reason)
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
        # Keep users on /imports after a procurement import so the Last Import Report bench is immediately visible.
        allowed_filters={'Open','Ready','Exceptions','Waiting','History','Ready for ERP','All'}
        ret_filter=f.get('return_filter','').strip()
        if ret_filter not in allowed_filters: ret_filter=''
        next_act=f.get('next_action','').strip()
        if action=='imports' and not rid:
            url='/imports'
        elif action=='approve':
            from urllib.parse import urlencode
            # Check remaining eligible Ready invoices authorized for the active role (individual approval enforced).
            current_actor=role(request)
            rem_ready=[
                a['id'] for a in s['runs'].values()
                if a['status']=='Ready' and not a.get('competition')
                and not a.get('requested') and (a.get('followup') or {}).get('state')!='dispatched'
                and (approval_route(a,sid==sources.CENTRAL,s)==current_actor
                     or (current_actor=='Finance Manager' and approval_route(a,sid==sources.CENTRAL,s)=='AP executive'))
            ]
            if f.get('origin')=='queue':
                qp={}
                if ret_filter: qp['filter']=ret_filter
                if next_act=='next':
                    qp['next_approve' if rem_ready else 'all_approved']='1'
                url='/'+(('?'+urlencode(qp)) if qp else '')
            elif next_act=='next':
                if rem_ready:
                    url='/runs/'+rem_ready[0]
                else:
                    qp={'all_approved':'1'}
                    if ret_filter: qp['filter']=ret_filter
                    url='/?'+urlencode(qp)
            else:
                url='/runs/'+rid
        elif action=='return-to-ap' and f.get('origin')=='manager':
            url='/'
        else:
            url='/runs/'+rid if rid else '/'
        s['requests'][key]=[sig,url]
        if action=='imports' and not rid and 'application/json' in request.headers.get('accept','').lower():
            rep=s.get('import_report') or {}
            return JSONResponse({
                'ok':True,'url':url,
                'mapped':len(rep.get('mapped',[])),
                'skipped':len(rep.get('skipped',[])),
                'ignored':len(rep.get('ignored',[])),
            })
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

def process_due_retries():
    """Recover timed-out Processing runs and re-dispatch Failed runs whose backoff timer has elapsed."""
    due=[]
    now_dt=datetime.now(timezone.utc)
    for sid in list_spaces():
        with workspace(sid) as (s,_):
            for r in s.get('runs',{}).values():
                expire(r)
                due_at=r.get('next_retry_at')
                if r.get('status')!='Failed' or not due_at: continue
                try:
                    ready=datetime.fromisoformat(due_at)<=now_dt
                except ValueError:
                    r.pop('next_retry_at',None)
                    continue
                if not ready: continue
                # Atomically claim the retry inside the workspace transaction so manual retries cannot collide.
                r.pop('next_retry_at',None)
                r.pop('reader_outage',None)
                r.update(status='Processing',attempt=r['attempt']+1,stages=pipeline.start(),started=now())
                r['events'].append([now(),f"Automatic retry {r.get('auto_retries',1)}/{MAX_AUTO_RETRIES} started"])
                due.append((sid,r['id'],r['attempt']))
    for sid,rid,attempt in due:
        dispatch_process(sid,rid,attempt)
    return len(due)

def retry_loop():
    while not stop_worker.is_set():
        try:
            process_due_retries()
        except Exception:
            pass
        stop_worker.wait(10)

@app.on_event('startup')
def start_workers():
    if os.getenv('AP_TESTING')=='1': return
    stop_worker.clear()
    # Always run the lightweight retry loop across all workspaces; gate mail/source loops on central_enabled().
    targets=[(retry_loop,True)]
    if central_enabled():
        targets.extend([(source_loop,sources.source_name()),(mail_loop,mailbox_sync.configured())])
    for target,enabled in targets:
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
