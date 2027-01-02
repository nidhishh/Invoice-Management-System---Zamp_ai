"""Read-only Gmail connector. Notifications wake a single checkpointed consumer."""
import base64, json, os, secrets, threading, time
from urllib.parse import urlencode
import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse, Response
# Package-qualified imports under zamp_ap.
from zamp_ap.storage import workspace
from zamp_ap.sources import CENTRAL
from zamp_ap.intake import ingest, now

ROOT='https://gmail.googleapis.com/gmail/v1/users/me/'
TOKEN='https://oauth2.googleapis.com/token'
SCOPE='https://www.googleapis.com/auth/gmail.readonly'
wake=threading.Event()

# Required server environment keys for read-only Gmail OAuth polling (Pub/Sub is optional).
REQUIRED_ENV=('GMAIL_CLIENT_ID','GMAIL_CLIENT_SECRET','GMAIL_ADDRESS',
    'PUBLIC_URL','GMAIL_TOKEN_KEY','AP_ACCESS_TOKEN')

def missing_config():
    # Expose only unset env var names (never secret values) for operator diagnostics in Data Import.
    return [k for k in REQUIRED_ENV if not os.getenv(k)]

def configured():
    # OAuth polling works on both localhost and hosted deployments without Pub/Sub push webhooks.
    return not missing_config()

def push_configured():
    # Google Cloud Pub/Sub push notifications are optional and require a public HTTPS endpoint.
    return configured() and all(os.getenv(k) for k in ('GMAIL_TOPIC','PUBSUB_SERVICE_ACCOUNT'))

def absolute(path):
    return os.environ['PUBLIC_URL'].rstrip('/')+path

def callback_url():
    # Return the exact OAuth Authorized redirect URI when PUBLIC_URL is configured (safe to display).
    base=(os.getenv('PUBLIC_URL') or '').strip().rstrip('/')
    return (base+'/google/callback') if base else ''

def authorize(req):
    if not configured(): raise HTTPException(409,'Gmail configuration is incomplete')
    state=secrets.token_urlsafe(32)
    req.session['google_state']=[state,time.time()]
    return RedirectResponse('https://accounts.google.com/o/oauth2/v2/auth?'+urlencode(dict(
        client_id=os.environ['GMAIL_CLIENT_ID'],redirect_uri=absolute('/google/callback'),response_type='code',
        scope=SCOPE,access_type='offline',prompt='consent',login_hint=os.environ['GMAIL_ADDRESS'],state=state)),303)

def exchange(**kwargs):
    res=httpx.post(TOKEN,data=dict(client_id=os.environ['GMAIL_CLIENT_ID'],
        client_secret=os.environ['GMAIL_CLIENT_SECRET'],**kwargs),timeout=20)
    res.raise_for_status()
    return res.json()

def api(token,path,body=None,**params):
    res=httpx.request('POST' if body else 'GET',ROOT+path,params={k:v for k,v in params.items() if v is not None},
        json=body,headers={'Authorization':'Bearer '+token},timeout=30)
    res.raise_for_status()
    return res.json()

def watch(token):
    return api(token,'watch',dict(topicName=os.environ['GMAIL_TOPIC'],labelIds=['INBOX'],labelFilterBehavior='INCLUDE'))

def callback(request:Request,state:str='',code:str=''):
    expected,started=request.session.pop('google_state',['',0])
    if not expected or not secrets.compare_digest(state,expected) or time.time()-started>600 or not code:
        raise HTTPException(403,'Invalid or expired mailbox connection')
    try:
        data=exchange(code=code,grant_type='authorization_code',redirect_uri=absolute('/google/callback'))
        token=data['access_token']
        profile=api(token,'profile')
        if profile['emailAddress'].casefold()!=os.environ['GMAIL_ADDRESS'].casefold():
            raise HTTPException(403,'Select the configured AP inbox')
        encrypted=Fernet(os.environ['GMAIL_TOKEN_KEY'].encode()).encrypt(data['refresh_token'].encode()).decode()
        # Register Gmail watch only when Pub/Sub push is configured; local OAuth mode polls via mail_loop().
        info=watch(token) if push_configured() else None
        with workspace(CENTRAL) as (s,_):
            old=s.get('gmail',{})
            same=old.get('email')==profile['emailAddress']
            s['gmail']=dict(email=profile['emailAddress'],refresh=encrypted,
                cursor=old['cursor'] if same else profile['historyId'],expires=int(info['expiration'])/1000 if info else 0,
                since=old['since'] if same else int(time.time())-120)
    except HTTPException: raise
    except Exception: raise HTTPException(409,'Connection failed. Check mailbox consent, credentials and topic permissions.') from None
    wake.set()
    return RedirectResponse('/imports',303)

def verified_sender(token,audience):
    from google.auth.transport.requests import Request as GoogleRequest
    from google.oauth2.id_token import verify_oauth2_token
    return verify_oauth2_token(token,GoogleRequest(),audience=audience)

def notification(request:Request,payload:dict):
    # Trust no mailbox content from the notification. Only the authenticated history API supplies messages.
    # Keep /google/push disabled (404) whenever Pub/Sub topic/service-account credentials are not configured.
    if not push_configured(): raise HTTPException(404,'Mailbox disabled')
    try:
        bearer=request.headers['authorization'].split()
        if len(bearer)!=2 or bearer[0].lower()!='bearer': raise ValueError()
        claims=verified_sender(bearer[1],absolute('/google/push'))
        if claims['email']!=os.environ['PUBSUB_SERVICE_ACCOUNT'] or claims['email_verified'] is not True: raise ValueError()
        data=json.loads(decode(payload['message']['data']))
        if data['emailAddress'].casefold()!=os.environ['GMAIL_ADDRESS'].casefold(): raise ValueError()
    except Exception: raise HTTPException(403,'Invalid notification') from None
    with workspace(CENTRAL) as (s,_): s['last_push']=now()
    wake.set()
    return Response(status_code=204)

def decode(data):
    return base64.urlsafe_b64decode(data+'='*(-len(data)%4))

def pages(token,path,**params):
    cursor=None
    while True:
        page=api(token,path,pageToken=cursor,**params)
        yield page
        cursor=page.get('nextPageToken')
        if not cursor: return

def collect(token,mail):
    ids={}
    cursor=mail['cursor']
    try:
        # Listen for both messageAdded (fresh Inbox mail) and labelAdded (emails rescued from Spam via "Not spam").
        # Raw Spam stays untouched; downstream mail_seen deduplicates any message ID seen more than once.
        for page in pages(token,'history',startHistoryId=mail['cursor'],historyTypes=['messageAdded','labelAdded'],labelId='INBOX'):
            for event in page.get('history',[]):
                for x in event.get('messagesAdded',[]):
                    ids[x['message']['id']]=True
                for x in event.get('labelsAdded',[]):
                    if 'INBOX' in x.get('labelIds',['INBOX']):
                        ids[x['message']['id']]=True
            cursor=page['historyId']
    except httpx.HTTPStatusError as error:
        if error.response.status_code!=404: raise
        cursor=api(token,'profile')['historyId']
        # Omit has:attachment so plain-text vendor replies are also picked up after a history reset.
        for page in pages(token,'messages',q=f"in:inbox after:{mail['since']}"):
            for item in page.get('messages',[]): ids[item['id']]=True
    return list(ids),cursor

def sync(process):
    if not configured(): return
    with workspace(CENTRAL) as (s,_): mail=s.get('gmail')
    if not mail: return
    if mail['email'].casefold()!=os.environ['GMAIL_ADDRESS'].casefold(): raise ValueError('Reconnect mailbox')
    refresh=Fernet(os.environ['GMAIL_TOKEN_KEY'].encode()).decrypt(mail['refresh'].encode()).decode()
    token=exchange(grant_type='refresh_token',refresh_token=refresh)['access_token']
    # Renew the Pub/Sub watch only when push is configured so local polling never fails on a missing GMAIL_TOPIC.
    if push_configured() and mail['expires']<time.time()+86400:
        mail['expires']=int(watch(token)['expiration'])/1000
    ids,cursor=collect(token,mail)
    if mail.get('backfill'):
        # Search existing inbox PDFs only on an explicit operator request.
        # Never move the history checkpoint past a concurrent delivery.
        previous=[]
        for page in pages(token,'messages',q='in:inbox has:attachment filename:pdf'):
            previous.extend(item['id'] for item in page.get('messages',[]))
        ids=list(dict.fromkeys([*reversed(previous),*ids]))
    for mid in ids:
        with workspace(CENTRAL) as (s,_):
            if mid in s.get('mail_seen',{}): continue
        try:
            msg=api(token,'messages/'+mid,format='raw')
        except httpx.HTTPStatusError as error:
            if error.response.status_code!=404: raise
            with workspace(CENTRAL) as (s,_): s.setdefault('mail_errors',{})[mid]='Message unavailable'
            continue
        with workspace(CENTRAL) as (s,q):
            jobs=ingest(CENTRAL,s,q,decode(msg['raw']),mid,msg['threadId'])
        for rid in jobs: process(CENTRAL,rid,1)
    with workspace(CENTRAL) as (s,_):
        if s.get('gmail',{}).get('refresh')==mail['refresh']:
            s['gmail'].update(cursor=cursor,expires=mail['expires'],last_sync=now())
            if mail.get('backfill') and s['gmail'].get('backfill')==mail['backfill']:
                s['gmail'].pop('backfill')
                s['gmail']['backfill_completed']=now()
            s.pop('mail_error',None)

