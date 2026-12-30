import base64, io, os, sqlite3, tempfile, unittest
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch
# Package-qualified imports for tests/ and src/zamp_ap/.
from tests import test_flow
from zamp_ap import app, reader, intake, sources, mailbox_sync, advances
from zamp_ap.storage import workspace
real_session=app.session
from zamp_ap.procurement import seed, columns
from zamp_ap.samples import invoice
from pypdf import PdfWriter
from openpyxl import Workbook
from cryptography.fernet import Fernet

def message(pdf,sender='supplier@example.test',reply=False):
    msg=EmailMessage()
    msg['Subject']='Motor supplies'
    msg['From']=sender
    if reply: msg['In-Reply-To']='<first@example.test>'
    msg.set_content('Please review the attached invoice.')
    msg.add_attachment(pdf,maintype='application',subtype='pdf',filename='invoice.pdf')
    return msg.as_bytes()

def book(path,received=80,advance=False):
    wb=Workbook()
    wb.remove(wb.active)
    for table,header in columns.items():
        sheet=wb.create_sheet(table)
        sheet.append(header.split())
        for record in seed[table]:
            values=list(record)
            if table=='Receipts' and values[0]=='R-A': values[4]=received
            sheet.append(values)
        if table=='Advances' and advance: sheet.append(['ADV-7','V1','PO-B',5000,1000,'INR'])
    wb.save(path)

class Integration(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'source.xlsx'
        self.flow=test_flow.Flow()
        self.flow.setUp()
        self.client=self.flow.c
        self.sid=app.uid()
        # Patch targets must use the full zamp_ap.* module path.
        sessions=patch('zamp_ap.app.session',return_value=self.sid)
        sessions.start()
        self.addCleanup(sessions.stop)


    def decide(self,page,op,**kw):
        return self.client.post(self.flow.route(page,op),data=self.flow.form(page,**kw))

    def deliver(self,no,mid,**kw):
        raw=message(Path(f'samples/INV-{no}.pdf').read_bytes(),**kw)
        with workspace(self.sid) as (s,q):
            jobs=intake.ingest(self.sid,s,q,raw,mid,'thread')
        for rid in jobs: app.process(self.sid,rid,1)
        return self.client.get('/runs/'+jobs[0]) if jobs else None

    def test_email_correction(self):
        original=self.deliver(44,'a')
        self.assertIn('Vendor clarification',original.text)
        self.assertIn('PO-A',intake.draft(self.run_data(original)))
        self.assertIsNone(self.deliver(44,'a'))
        self.decide(original,'reject',reason='Price mismatch')
        revised=self.deliver(42,'b',reply=True)
        self.assertIn('Previous revision',revised.text)
        self.assertIn('id="confirm"',revised.text)
        with workspace(self.sid) as (s,_):
            self.assertFalse(s['posted'])
            self.assertEqual(len({r['claim'] for r in s['runs'].values()}),1)
        self.assertIn('Approved by',self.decide(revised,'approve').text)
        self.assertIsNone(self.deliver(42,'b',reply=True))
        with workspace(self.sid) as (s,_): self.assertEqual(len(s['posted']),2)

    def run_data(self,page):
        with workspace(self.sid) as (s,_): return s['runs'][page.url.path.split('/')[-1]]

    def test_ambiguous_sender(self):
        orig=self.deliver(44,'c')
        self.decide(orig,'reject',reason='Wrong rate')
        other=self.deliver(42,'d',sender='other@example.test',reply=True)
        self.assertIn('Email linkage',other.text)
        self.assertNotIn('id="confirm"',other.text)
        result=self.decide(other,'resolve',parent=orig.url.path.split('/')[-1],reason='Verified by AP')
        self.assertIn('Previous revision',result.text)
        self.assertIn('id="confirm"',result.text)

    def test_advance_post_and_replay(self):
        book(self.path,advance=True)
        with patch.dict(os.environ,PROCUREMENT_XLSX=str(self.path),PROCUREMENT_SQL=''):
            sources.sync(self.sid)
            missing=self.flow.upload(42)
            self.assertNotIn('id="confirm"',missing.text)
            self.assertIn('missing or conflicting deduction',missing.text)
            self.decide(missing,'reject',reason='missing reference')
            pdf=self.path.with_suffix('.pdf')
            invoice(pdf,'INV-57',[('PO-B','R-B',10)],advance=('ADV-7',4000))
            page=self.client.post('/uploads',data=self.flow.form(),files={'files':('fresh.pdf',pdf.read_bytes())})
            self.assertIn('id="confirm"',page.text)
            self.assertIn('Net payable ₹7,800.00',page.text)
            f=self.flow.form(page)
            for _ in range(2):
                approved=self.client.post(self.flow.route(page,'approve'),data=f)
                self.assertIn('Approved by',approved.text)
            sources.sync(self.sid)
            with workspace(self.sid) as (s,_):
                self.assertEqual(advances.remaining(s),{'ADV-7':0})
                self.assertEqual(len(s['applied']),1)
                self.assertEqual(s['posted'][0]['gross'],'11800.00')
            invoice(pdf,'INV-58',[('PO-B','R-B',10)],advance=('ADV-7',4000))
            denied=self.client.post('/uploads',data=self.flow.form(),files={'files':('fresh.pdf',pdf.read_bytes())})
            self.assertNotIn('id="confirm"',denied.text)

    def test_sync_change_and_failure(self):
        book(self.path)
        with patch.dict(os.environ,PROCUREMENT_XLSX=str(self.path),PROCUREMENT_SQL=''):
            sources.sync(self.sid)
            page=self.flow.upload(42)
            book(self.path,received=79)
            sources.sync(self.sid)
            self.assertIn('Short by 1 EA',self.client.get(page.url).text)
            self.assertIn('evidence changed',self.decide(page,'approve').text)
            book(self.path)
            sources.sync(self.sid)
            self.assertIn('id="confirm"',self.client.get(page.url).text)
            self.path.write_bytes(b'invalid xlsx')
            sources.sync(self.sid)
            page=self.client.get(page.url)
            self.assertNotIn('id="confirm"',page.text)
            self.assertIn('Procurement sync',page.text)

    def test_sql(self):
        db=sqlite3.connect(self.path)
        for name,cols in columns.items():
            db.execute(f"CREATE TABLE {name} ({','.join(cols.split())})")
            db.executemany(f"INSERT INTO {name} VALUES ({','.join('?'*len(cols.split()))})",seed[name])
        db.commit()
        with patch.dict(os.environ,PROCUREMENT_SQL='sqlite:///'+str(self.path),PROCUREMENT_XLSX=''):
            sources.sync(self.sid)
            page=self.flow.upload(42)
            self.assertIn('id="confirm"',page.text)
            db.execute("UPDATE Receipts SET counted_qty=76 WHERE receipt_id='R-A'")
            db.commit()
            sources.sync(self.sid)
            self.assertIn('Short by 4 EA',self.client.get(page.url).text)
        db.close()

    def test_mixed_pages(self):
        pdf=PdfWriter()
        for path in ['INV-42.pdf','INV-46-scan.pdf']: pdf.append('samples/'+path)
        out=io.BytesIO()
        pdf.write(out)
        page=self.client.post('/uploads',data=self.flow.form(),files={'files':('mixed.pdf',out.getvalue())})
        self.assertIn('Unverified PDF pages 2',page.text)
        if reader.find_tesseract(): self.assertIn('Multiple invoice numbers',page.text)
        self.assertNotIn('id="confirm"',page.text)

    def test_currency(self):
        result=reader.verify(({'currency':('USD',1,'USD')},[],[]),[(1,'Currency USD',[0,0,1,1]),(1,'Total USD $250.00',[0,0,1,1])])
        self.assertTrue(result['evidence']['currency']['verified'])
        f=reader.extract_financials([{'text':text} for text in ['Tax (18%) $18.00','Previous Balance 1,200.00','Balance Due $500.00','Parts 2 $10.00 $20.00']])
        self.assertEqual(len(f['account']),2)
        self.assertEqual([x['qty'] for x in f['charges']],['2'])

    def test_checkpoint(self):
        key=Fernet.generate_key()
        raw=message(Path('samples/INV-42.pdf').read_bytes())
        with workspace(self.sid) as (s,_):
            s['gmail']=dict(email='ap@example.test',cursor='100',expires=10**11,refresh=Fernet(key).encrypt(b'demo').decode())
        def api(token,path,**kw):
            if path=='history':
                return dict(historyId='102',history=[dict(messagesAdded=[dict(message=dict(id='m1'))])])
            return dict(threadId='t1',raw=base64.urlsafe_b64encode(raw).decode())
        with patch.object(mailbox_sync,'CENTRAL',self.sid),patch.object(mailbox_sync,'configured',return_value=True),patch.dict(os.environ,GMAIL_ADDRESS='ap@example.test',GMAIL_TOKEN_KEY=key.decode()),patch.object(mailbox_sync,'api',side_effect=api),patch.object(mailbox_sync,'exchange',return_value={'access_token':'fake'}):
            for _ in range(2): mailbox_sync.sync(app.process)
        with workspace(self.sid) as (s,_):
            self.assertEqual(s['gmail']['cursor'],'102')
            self.assertEqual(len(s['runs']),1)
            self.assertEqual(next(iter(s['runs'].values()))['status'],'Ready')


    def test_sample_correspondence(self):
        r=self.client.post('/sample-mail',data=self.flow.form())
        self.assertIn('Vendor clarification',r.text)
        self.assertIn('Contracted net rate',r.text)
        self.assertIn('Independent buyer warehouse count',r.text)
        r=self.decide(r,'reject',reason='Overbilled')
        reply=self.decide(r,'sample-mail')
        self.assertIn('INV-44-R1',reply.text)
        self.assertIn('id="confirm"',reply.text)
        self.assertIn('Previous revision',reply.text)
        self.assertIn('Approved by',self.decide(reply,'approve').text)

    def test_private_workspace(self):
        # Isolated sessions must never read the central operator's documents.
        with patch('zamp_ap.app.central_enabled',return_value=True),patch.dict(os.environ,AP_ACCESS_TOKEN='x'*36):
            from fastapi.testclient import TestClient
            # Exercise the real session binding rather than the test's workspace patch.
            with patch('zamp_ap.app.session',real_session):
                c=TestClient(app.app)
                token=test_flow.field(c.get('/imports'),'csrf')
                res=c.post('/operator',data=dict(key=app.uid(),csrf=token,token='x'*36))
                self.assertIn('Central workspace',res.text)
                self.assertEqual(c.post('/sample-mail',data=dict(key=app.uid(),csrf=test_flow.field(res,'csrf'))).status_code,409)
                self.assertNotIn('Central workspace',TestClient(app.app).get('/imports').text)

    def test_live_model_request_contract(self):
        from unittest.mock import Mock
        import json
        raw=Path('samples/INV-42.pdf').read_bytes()
        response=Mock()
        response.json.return_value={'candidates':[{'content':{'parts':[{'text':json.dumps({'values':[],'lines':[],'other_components':[]})}]}}]}
        with patch.dict(os.environ,GEMINI_API_KEY='test-only'),patch('zamp_ap.reader.httpx.post',return_value=response) as post:
            reader.model(raw,1)
            payload=post.call_args.kwargs['json']
            wire=json.dumps(payload['generationConfig']['responseJsonSchema'])
            self.assertNotIn('$ref',wire)
            self.assertNotIn('$defs',wire)
            parts=payload['contents'][0]['parts']
            self.assertEqual(len(parts),2)
            self.assertNotIn('PO-A',parts[0]['text'])
            # Gemini vision receives compact JPEG page renders for faster extraction.
            self.assertEqual(parts[1]['inline_data']['mime_type'],'image/jpeg')
            self.assertEqual(payload['generationConfig']['responseMimeType'],'application/json')

    def test_oauth_and_notification_auth(self):
        from fastapi.testclient import TestClient
        from urllib.parse import urlparse,parse_qs
        key=Fernet.generate_key()
        config=dict(GMAIL_CLIENT_ID='example',GMAIL_CLIENT_SECRET='secret',GMAIL_ADDRESS='ap@example.test',
                    GMAIL_TOKEN_KEY=key.decode(),GMAIL_TOPIC='projects/example/topics/ap',PUBSUB_SERVICE_ACCOUNT='push@example.test',
                    PUBLIC_URL='https://ap.example.test',AP_ACCESS_TOKEN='x'*36)
        with patch.dict(os.environ,config),patch('zamp_ap.app.session',real_session),patch('zamp_ap.app.central_enabled',return_value=True):
            c=TestClient(app.app)
            token=test_flow.field(c.get('/imports'),'csrf')
            res=c.post('/operator',data=dict(key=app.uid(),csrf=token,token=config['AP_ACCESS_TOKEN']))
            token=test_flow.field(res,'csrf')
            start=c.post('/connect',data=dict(key=app.uid(),csrf=token),follow_redirects=False)
            params=parse_qs(urlparse(start.headers['location']).query)
            self.assertEqual(params['scope'],[mailbox_sync.SCOPE])
            self.assertEqual(c.post('/google/push',json={}).status_code,403)
            import json
            def push(email):
                data=base64.urlsafe_b64encode(json.dumps({'emailAddress':email}).encode()).decode()
                return c.post('/google/push',headers={'Authorization':'Bearer simulated'},json={'message':{'data':data}})
            claims={'email':config['PUBSUB_SERVICE_ACCOUNT'],'email_verified':True}
            with patch.object(mailbox_sync,'verified_sender',return_value=claims) as verify,patch.object(mailbox_sync,'wake') as wake:
                self.assertEqual(push('someone@example.test').status_code,403)
                wake.set.assert_not_called()
                self.assertEqual(push(config['GMAIL_ADDRESS']).status_code,204)
                verify.assert_called_with('simulated','https://ap.example.test/google/push')
                claims['email_verified']=False
                self.assertEqual(push(config['GMAIL_ADDRESS']).status_code,403)
                wake.set.assert_called_once()
            with patch.object(mailbox_sync,'exchange',return_value={'access_token':'access','refresh_token':'test-raw-refresh'}),patch.object(mailbox_sync,'api',return_value={'emailAddress':'ap@example.test','historyId':'55'}),patch.object(mailbox_sync,'watch',return_value={'expiration':'9000000000000'}):
                path='/google/callback?state='+params['state'][0]+'&code=demo'
                self.assertEqual(c.get(path).status_code,200)
                self.assertEqual(c.get(path).status_code,403)
            with workspace(sources.CENTRAL) as (state,_):
                self.assertNotEqual(state['gmail']['refresh'],'test-raw-refresh')
                self.assertEqual(state['gmail']['cursor'],'55')

    def test_oauth_polling_without_pubsub(self):
        # Verify local Gmail OAuth polling works with GMAIL_TOPIC and PUBSUB_SERVICE_ACCOUNT unset.
        from fastapi.testclient import TestClient
        from urllib.parse import urlparse,parse_qs
        key=Fernet.generate_key()
        config=dict(GMAIL_CLIENT_ID='example',GMAIL_CLIENT_SECRET='secret',GMAIL_ADDRESS='ap@example.test',
                    GMAIL_TOKEN_KEY=key.decode(),GMAIL_TOPIC='',PUBSUB_SERVICE_ACCOUNT='',
                    PUBLIC_URL='http://127.0.0.1:8765',AP_ACCESS_TOKEN='x'*36)
        with patch.dict(os.environ,config),patch('zamp_ap.app.session',real_session),patch('zamp_ap.app.central_enabled',return_value=True):
            # Isolate from any prior test that left a gmail connection in the shared central test workspace.
            with workspace(sources.CENTRAL) as (state,_): state.pop('gmail',None)
            self.assertTrue(mailbox_sync.configured())
            self.assertFalse(mailbox_sync.push_configured())
            c=TestClient(app.app)
            token=test_flow.field(c.get('/imports'),'csrf')
            res=c.post('/operator',data=dict(key=app.uid(),csrf=token,token=config['AP_ACCESS_TOKEN']))
            token=test_flow.field(res,'csrf')
            start=c.post('/connect',data=dict(key=app.uid(),csrf=token),follow_redirects=False)
            params=parse_qs(urlparse(start.headers['location']).query)
            # Confirm OAuth callback points to the local redirect URI.
            self.assertEqual(params['redirect_uri'],['http://127.0.0.1:8765/google/callback'])
            # Push webhook endpoint must stay disabled (404) when Pub/Sub is omitted.
            self.assertEqual(c.post('/google/push',json={}).status_code,404)
            with patch.object(mailbox_sync,'exchange',return_value={'access_token':'access','refresh_token':'raw-poll-refresh'}),patch.object(mailbox_sync,'api',return_value={'emailAddress':'ap@example.test','historyId':'88'}),patch.object(mailbox_sync,'watch') as watch:
                path='/google/callback?state='+params['state'][0]+'&code=demo'
                self.assertEqual(c.get(path).status_code,200)
                watch.assert_not_called()
            # Polling sync must skip watch() renewal when push_configured() is False.
            with workspace(sources.CENTRAL) as (state,_):
                self.assertEqual(state['gmail']['expires'],0)
                self.assertEqual(state['gmail']['cursor'],'88')
            with patch.object(mailbox_sync,'exchange',return_value={'access_token':'access'}),patch.object(mailbox_sync,'collect',return_value=([],'89')),patch.object(mailbox_sync,'watch') as watch:
                mailbox_sync.sync(lambda *args: None)
                watch.assert_not_called()
            with workspace(sources.CENTRAL) as (state,_):
                self.assertEqual(state['gmail']['cursor'],'89')
                self.assertEqual(state['gmail']['expires'],0)

    def test_spam_rescue_label_added_auto_sync(self):
        # Verify emails moved from Spam to Inbox ("Not spam") trigger labelAdded auto-pickup and deduplicate on replay.
        calls=[]
        def fake_api(token,path,**params):
            calls.append((path,params))
            if path=='history':
                return {'historyId':'102','history':[
                    {'labelsAdded':[
                        {'message':{'id':'rescued-1'},'labelIds':['INBOX']},
                        {'message':{'id':'ignored-label'},'labelIds':['STARRED']}
                    ]}
                ]}
            raise AssertionError('Unexpected API path: '+path)
        with patch.object(mailbox_sync,'api',side_effect=fake_api):
            ids,cursor=mailbox_sync.collect('tok',{'cursor':'100','since':0})
        self.assertEqual(calls[0][0],'history')
        self.assertEqual(calls[0][1]['historyTypes'],['messageAdded','labelAdded'])
        self.assertEqual(calls[0][1]['labelId'],'INBOX')
        self.assertEqual(ids,['rescued-1'])
        self.assertEqual(cursor,'102')
        # Verify sync() ingests the rescued message once and ignores it on subsequent replay.
        key=Fernet.generate_key()
        config=dict(GMAIL_CLIENT_ID='example',GMAIL_CLIENT_SECRET='secret',GMAIL_ADDRESS='ap@example.test',
                    GMAIL_TOKEN_KEY=key.decode(),GMAIL_TOPIC='',PUBSUB_SERVICE_ACCOUNT='',
                    PUBLIC_URL='http://127.0.0.1:8765',AP_ACCESS_TOKEN='x'*36)
        raw_msg=base64.urlsafe_b64encode(intake.sample_message(False)).decode()
        with workspace(sources.CENTRAL) as (state,_):
            state['gmail']=dict(email='ap@example.test',cursor='100',since=0,expires=0,
                                refresh=Fernet(key).encrypt(b'ref').decode())
            state.pop('mail_seen',None)
        ingested=[]
        with patch.dict(os.environ,config),patch.object(mailbox_sync,'exchange',return_value={'access_token':'tok'}):
            with patch.object(mailbox_sync,'api',side_effect=lambda t,p,**kw: {'historyId':'102','history':[{'labelsAdded':[{'message':{'id':'rescued-1'},'labelIds':['INBOX']}]}]} if p=='history' else {'raw':raw_msg,'threadId':'t-rescue'}):
                mailbox_sync.sync(lambda sid,rid,att: ingested.append(rid))
            # Replay same history result: mail_seen must prevent duplicate ingestion.
            with workspace(sources.CENTRAL) as (state,_): state['gmail']['cursor']='100'
            with patch.object(mailbox_sync,'api',side_effect=lambda t,p,**kw: {'historyId':'102','history':[{'labelsAdded':[{'message':{'id':'rescued-1'},'labelIds':['INBOX']}]}]} if p=='history' else {'raw':raw_msg,'threadId':'t-rescue'}):
                mailbox_sync.sync(lambda sid,rid,att: ingested.append(rid))
        self.assertEqual(len(ingested),1)

    def test_expired_history(self):
        import httpx
        failure=httpx.HTTPStatusError('expired',request=httpx.Request('GET','https://example.test'),response=httpx.Response(404))
        with patch('zamp_ap.mailbox_sync.api',side_effect=[failure,{'historyId':'300'},{'messages':[{'id':'m1'}],'nextPageToken':'p2'},{'messages':[{'id':'m1'},{'id':'m2'}]}]):
            ids,checkpoint=mailbox_sync.collect('test',dict(cursor='100',since=100))
            self.assertEqual(ids,['m1','m2'])
            self.assertEqual(checkpoint,'300')

    def test_simulated_clean_replay(self):
        for _ in range(2):
            page=self.client.post('/sample-mail',data=self.flow.form(scenario='clean'))
            self.assertIn('Synthetic supplier email',page.text)
            self.assertIn('INV-42',page.text)
        with workspace(self.sid) as (s,_):
            self.assertEqual(len(s['runs']),1)
            self.assertFalse(s['posted'])
        self.assertIn('Approved by',self.decide(page,'approve').text)

    def test_multiple_invoice_refs_and_dates(self):
        rows=[(1,'Invoice no: INV-42',[]),(2,'Document number INV-43',[])]
        self.assertTrue(reader.verify(({},[],[]),rows)['components'])
        self.assertEqual(reader._normalize_date('22/12/2026'),'2026-12-22')
        self.assertIsNone(reader._normalize_date('03/04/2026'))
        result=reader.verify(({'date':('2026-12-22',1,'Issued 22 Dec 2026')},[],[]),[(1,'Issued 22 Dec 2026',[])])
        self.assertTrue(result['evidence']['date']['verified'])

    @staticmethod
    def model_response(raw):
        # A known reference transcript in the model wire format. No live inference.
        import httpx, json
        head,lines,other=reader.local(reader.PdfReader(io.BytesIO(raw)))
        def records(group):
            return [dict(field=k,value=v,page=n,quote=q) for k,(v,n,q) in group.items()]
        payload=dict(values=records(head),lines=list(map(records,lines)),other_components=other)
        return httpx.Response(200,request=httpx.Request('POST','https://example.test'),
            json={'candidates':[{'content':{'parts':[{'text':json.dumps(payload)}]}}]})

    def test_scan_reference_against_real_ocr(self):
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        data=self.path.with_suffix('.pdf')
        invoice(data,'INV-46',[('PO-B','R-B',8)])
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self.model_response(data.read_bytes())):
            review=self.flow.upload('46-scan')
            r=self.run_data(review)
            self.assertEqual(r['ocr_source'],'Math + ERP verification')
            self.assertEqual(r['status'],'Ready',r['checks'])
            # Both header fields and every three-way match line field must be independently OCR-confirmed.
            for field in ('invoice','date','supplier','identity','buyer','net','gross',
                          '1.code','1.qty','1.rate','1.gross','1.po','1.receipt','1.unit','1.percent'):
                self.assertTrue(r['evidence'][field]['verified'],field)
                self.assertEqual(r['evidence'][field]['source'],'OCR + Gemini')

    @staticmethod
    def _rasterize(draw_pages):
        """Render synthetic reportlab pages to a lossless PNG-in-PDF raster scan (no text layer) matching samples.scan()."""
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen.canvas import Canvas
        vec=io.BytesIO()
        c=Canvas(vec,pagesize=(595,842),invariant=1)
        for idx,fn in enumerate(draw_pages):
            if idx: c.showPage()
            fn(c)
        c.save()
        raw_vec=vec.getvalue()
        # Embed lossless PNG renders onto A4 pages so Pillow JPEG artifacts never distort synthetic scan typography.
        out=io.BytesIO()
        pdf=Canvas(out,pagesize=(595,842),invariant=1)
        for i in range(len(draw_pages)):
            if i: pdf.showPage()
            png=reader.render(raw_vec,i,scale=2.5,fmt='PNG')
            pdf.drawImage(ImageReader(io.BytesIO(png)),0,0,595,842)
        pdf.save()
        return out.getvalue()

    @staticmethod
    def _mock_model(values,lines,other_components=()):
        import httpx, json
        payload=dict(
            values=[dict(field=k,value=v,page=p,quote=q) for k,(v,p,q) in values.items()],
            lines=[[dict(field=k,value=v,page=p,quote=q) for k,(v,p,q) in row.items()] for row in lines],
            other_components=list(other_components),
        )
        return httpx.Response(200,request=httpx.Request('POST','https://example.test'),
            json={'candidates':[{'content':{'parts':[{'text':json.dumps(payload)}]}}]})

    def test_header_only_scan_without_goods_table_cannot_reach_ready(self):
        """A scan showing supplier, IDs, invoice #, date and totals with NO goods table must be held."""
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        def draw(c):
            c.setFont('Helvetica-Bold',16); c.drawString(40,780,'Meridian Drives Pvt Ltd')
            c.setFont('Helvetica',11)
            c.drawString(40,758,'Supplier ID: SYN-MD01')
            c.drawString(360,775,'TAX INVOICE')
            c.drawString(360,755,'Invoice no: INV-46')
            c.drawString(360,735,'Date: 2026-12-22')
            c.drawString(360,715,'Currency: INR')
            c.drawString(40,680,'BILL TO: Arka Mobility Pvt Ltd')
            c.drawString(40,660,'Buyer ID: B-01')
            # Deliberately NO goods table at all — only summary totals.
            c.drawString(340,260,'Subtotal        8,000.00')
            c.drawString(340,235,'Tax (18%)       1,440.00')
            c.drawString(340,210,'Invoice total   9,440.00')
        scan=self._rasterize([draw])
        ref_pdf=self.path.with_suffix('.pdf')
        invoice(ref_pdf,'INV-46',[('PO-B','R-B',8)])
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self.model_response(ref_pdf.read_bytes())):
            review=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('header-only.pdf',scan)})
            r=self.run_data(review)
            self.assertEqual(r['status'],'Needs review')
            self.assertNotIn('id="confirm"',review.text)
            for hdr in ('invoice','date','supplier','net','gross'):
                self.assertTrue(r['evidence'][hdr]['verified'],hdr)
            for lf in ('1.code','1.qty','1.rate','1.po','1.receipt'):
                self.assertFalse(r['evidence'][lf]['verified'],lf)
            self.assertIn('Model-read',review.text)

    def test_one_row_scan_duplicate_model_line_blocked(self):
        """A one-row scan where the model returns that same line twice must hold the ungrounded duplicate row."""
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        import httpx, json
        ref_pdf=self.path.with_suffix('.pdf')
        invoice(ref_pdf,'INV-46',[('PO-B','R-B',8)])
        base=self.model_response(ref_pdf.read_bytes()).json()
        payload=json.loads(base['candidates'][0]['content']['parts'][0]['text'])
        payload['lines']=[payload['lines'][0],list(payload['lines'][0])]
        mock_resp=httpx.Response(200,request=httpx.Request('POST','https://example.test'),
            json={'candidates':[{'content':{'parts':[{'text':json.dumps(payload)}]}}]})
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=mock_resp):
            review=self.flow.upload('46-scan')
            r=self.run_data(review)
            self.assertEqual(r['status'],'Needs review')
            self.assertTrue(r['evidence']['1.code']['verified'])
            # Second duplicated line cannot claim the already-consumed single physical row.
            self.assertFalse(r['evidence']['2.code']['verified'])
            self.assertFalse(r['evidence']['2.qty']['verified'])

    def test_quantity_cannot_match_serial_number(self):
        """A serial number '# 1' at the left edge must never verify a hallucinated quantity of 1."""
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        def draw(c):
            c.setFont('Helvetica-Bold',15); c.drawString(40,780,'Meridian Drives Pvt Ltd')
            c.setFont('Helvetica',10)
            c.drawString(40,760,'Supplier ID: SYN-MD01   Buyer ID: B-01')
            c.drawString(360,760,'Invoice no: INV-46S   Date: 2026-12-22   Currency: INR')
            c.setFont('Helvetica-Bold',9)
            cols=[(35,'#'),(65,'SKU'),(130,'Description'),(255,'PO'),(300,'GRN'),(345,'UOM'),(385,'Qty'),(425,'Rate'),(480,'Basis'),(515,'GST%'),(545,'Gross')]
            for x,lbl in cols: c.drawString(x,680,lbl)
            c.setFont('Helvetica',9)
            vals=[(35,'1'),(65,'MTR-10'),(130,'Drive motor'),(255,'PO-B'),(300,'R-B'),(345,'EA'),(385,'8'),(425,'1,180.00'),(480,'incl'),(515,'18%'),(545,'9,440.00')]
            for x,val in vals: c.drawString(x,655,val)
            c.drawString(360,560,'Subtotal 8,000.00   Tax 1,440.00   Invoice total 9,440.00')
        scan=self._rasterize([draw])
        head={'supplier':('Meridian Drives Pvt Ltd',1,''),'identity':('SYN-MD01',1,''),'buyer':('B-01',1,''),
              'invoice':('INV-46S',1,''),'date':('2026-12-22',1,''),'currency':('INR',1,''),
              'net':('8000.00',1,''),'tax':('1440.00',1,''),'gross':('9440.00',1,'')}
        line={'code':('MTR-10',1,''),'description':('Drive motor',1,''),'unit':('EA',1,''),
              'po':('PO-B',1,''),'receipt':('R-B',1,''),'qty':('1',1,''),'rate':('1180.00',1,''),
              'basis':('incl',1,''),'percent':('18',1,''),'gross':('9440.00',1,'')}
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self._mock_model(head,[line])):
            review=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('serial.pdf',scan)})
            r=self.run_data(review)
            self.assertEqual(r['status'],'Needs review')
            self.assertFalse(r['evidence']['1.qty']['verified'])

    def test_header_level_po_inherited_when_unique_and_labelled(self):
        """Lines inherit a header PO only when exactly one clearly labelled PO is printed above the table."""
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        def make_scan(po_header_line,inv_no='INV-46H'):
            def draw(c):
                c.setFont('Helvetica-Bold',15); c.drawString(40,785,'Meridian Drives Pvt Ltd')
                c.setFont('Helvetica',10)
                c.drawString(40,765,'Supplier ID: SYN-MD01')
                c.drawString(40,750,'Buyer ID: B-01')
                c.drawString(40,732,po_header_line)
                c.drawString(360,785,'Invoice no: '+inv_no)
                c.drawString(360,768,'Date: 2026-12-22')
                c.drawString(360,751,'Currency: INR')
                c.setFont('Helvetica-Bold',9)
                for x,lbl in [(40,'SKU'),(110,'Description'),(240,'GRN'),(290,'UOM'),(335,'Qty'),(380,'Rate'),(440,'Basis'),(480,'GST%'),(520,'Gross')]:
                    c.drawString(x,670,lbl)
                c.setFont('Helvetica',9)
                for x,val in [(40,'MTR-10'),(110,'Drive motor'),(240,'R-B'),(290,'EA'),(335,'8'),(380,'1,180.00'),(440,'incl'),(480,'18%'),(520,'9,440.00')]:
                    c.drawString(x,645,val)
                c.drawString(360,560,'Subtotal 8,000.00')
                c.drawString(360,542,'Tax 1,440.00')
                c.drawString(360,524,'Invoice total 9,440.00')
            return self._rasterize([draw])
        head={'supplier':('Meridian Drives Pvt Ltd',1,''),'identity':('SYN-MD01',1,''),'buyer':('B-01',1,''),
              'invoice':('INV-46H',1,''),'date':('2026-12-22',1,''),'currency':('INR',1,''),
              'net':('8000.00',1,''),'tax':('1440.00',1,''),'gross':('9440.00',1,'')}
        line={'code':('MTR-10',1,''),'description':('Drive motor',1,''),'unit':('EA',1,''),
              'po':('PO-B',1,''),'receipt':('R-B',1,''),'qty':('8',1,''),'rate':('1180.00',1,''),
              'basis':('incl',1,''),'percent':('18',1,''),'gross':('9440.00',1,'')}
        # Single labelled PO in header -> inherited cleanly -> Ready.
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self._mock_model(head,[line])):
            review=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('hdr-po.pdf',make_scan('PO No: PO-B','INV-46H'))})
            r=self.run_data(review)
            self.assertEqual(r['status'],'Ready',r['checks'])
            self.assertTrue(r['evidence']['1.po']['verified'])
            self.assertEqual(r['evidence']['1.po']['source'],'Header OCR + Gemini')
        # Two labelled POs in header -> ambiguous -> inheritance refused -> Needs review.
        head2={**head,'invoice':('INV-46H2',1,'')}
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self._mock_model(head2,[line])):
            review=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('hdr-po-2.pdf',make_scan('PO No: PO-A   PO No: PO-B','INV-46H2'))})
            r=self.run_data(review)
            self.assertEqual(r['status'],'Needs review')
            self.assertFalse(r['evidence']['1.po']['verified'])

    def test_split_cgst_sgst_percent_decimal_qty_and_wrapped_description_on_scan(self):
        """Decimal qty (8.00==8), split CGST 9% + SGST 9% (==18%), and wrapped 2-line descriptions clear cleanly."""
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        def draw(c):
            c.setFont('Helvetica-Bold',15); c.drawString(40,780,'Meridian Drives Pvt Ltd')
            c.setFont('Helvetica',10)
            c.drawString(40,760,'Supplier ID: SYN-MD01   Buyer ID: B-01')
            c.drawString(360,760,'Invoice no: INV-46C   Date: 2026-12-22   Currency: INR')
            c.setFont('Helvetica-Bold',9)
            for x,lbl in [(35,'SKU'),(95,'Description'),(215,'PO'),(260,'GRN'),(305,'UOM'),(345,'Qty'),(395,'Rate'),(455,'CGST%'),(495,'SGST%'),(535,'Taxable')]:
                c.drawString(x,670,lbl)
            c.setFont('Helvetica',9)
            for x,val in [(35,'MTR-10'),(95,'Industrial electric'),(215,'PO-B'),(260,'R-B'),(305,'EA'),(345,'8.00'),(395,'1,000.00'),(455,'9%'),(495,'9%'),(535,'8,000.00')]:
                c.drawString(x,645,val)
            # Wrapped second line of description below the goods row.
            c.drawString(95,630,'drive motor assembly')
            c.drawString(340,560,'Subtotal 8,000.00')
            c.drawString(340,542,'CGST 720.00')
            c.drawString(340,524,'SGST 720.00')
            c.drawString(340,506,'Invoice total 9,440.00')
        scan=self._rasterize([draw])
        head={'supplier':('Meridian Drives Pvt Ltd',1,''),'identity':('SYN-MD01',1,''),'buyer':('B-01',1,''),
              'invoice':('INV-46C',1,''),'date':('2026-12-22',1,''),'currency':('INR',1,''),
              'net':('8000.00',1,''),'tax':('',1,''),'gross':('9440.00',1,'')}
        line={'code':('MTR-10',1,''),'description':('Industrial electric drive motor assembly',1,''),'unit':('EA',1,''),
              'po':('PO-B',1,''),'receipt':('R-B',1,''),'qty':('8',1,''),'rate':('1000.00',1,''),
              'basis':('excl',1,''),'percent':('18',1,''),'gross':('8000.00',1,'')}
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self._mock_model(head,[line],['CGST 720.00','SGST 720.00'])):
            review=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('split-cgst.pdf',scan)})
            r=self.run_data(review)
            self.assertEqual(r['status'],'Ready',r['checks'])
            self.assertTrue(r['evidence']['1.qty']['verified'])
            self.assertTrue(r['evidence']['1.percent']['verified'])

    def test_multipage_scan_checks_every_page(self):
        """OCR must inspect every page unconditionally: a valid page-2 line passes, while a blank page-2 line holds."""
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        def make_page1(inv_no):
            def page1(c):
                c.setFont('Helvetica-Bold',15); c.drawString(40,785,'Meridian Drives Pvt Ltd')
                c.setFont('Helvetica',10)
                c.drawString(40,765,'Supplier ID: SYN-MD01')
                c.drawString(40,748,'Buyer ID: B-01')
                c.drawString(360,785,'Invoice no: '+inv_no)
                c.drawString(360,768,'Date: 2026-12-22')
                c.drawString(360,751,'Currency: INR')
                c.setFont('Helvetica-Bold',9)
                for x,lbl in [(35,'SKU'),(95,'Description'),(210,'PO'),(255,'GRN'),(300,'UOM'),(340,'Qty'),(380,'Rate'),(440,'Basis'),(475,'GST%'),(515,'Gross')]:
                    c.drawString(x,670,lbl)
                c.setFont('Helvetica',9)
                for x,val in [(35,'MTR-10'),(95,'Drive motor'),(210,'PO-A'),(255,'R-A'),(300,'EA'),(340,'10'),(380,'1,180.00'),(440,'incl'),(475,'18%'),(515,'11,800.00')]:
                    c.drawString(x,645,val)
            return page1
        def page2_goods(c):
            c.setFont('Helvetica',9)
            for x,val in [(35,'MTR-10'),(95,'Drive motor'),(210,'PO-B'),(255,'R-B'),(300,'EA'),(340,'5'),(380,'1,180.00'),(440,'incl'),(475,'18%'),(515,'5,900.00')]:
                c.drawString(x,740,val)
            c.drawString(360,620,'Subtotal 15,000.00')
            c.drawString(360,602,'Tax 2,700.00')
            c.drawString(360,584,'Invoice total 17,700.00')
        def page2_blank(c):
            c.setFont('Helvetica',10)
            c.drawString(360,620,'Subtotal 15,000.00')
            c.drawString(360,602,'Tax 2,700.00')
            c.drawString(360,584,'Invoice total 17,700.00')
        head={'supplier':('Meridian Drives Pvt Ltd',1,''),'identity':('SYN-MD01',1,''),'buyer':('B-01',1,''),
              'invoice':('INV-46MP',1,''),'date':('2026-12-22',1,''),'currency':('INR',1,''),
              'net':('15000.00',2,''),'tax':('2700.00',2,''),'gross':('17700.00',2,'')}
        line1={'code':('MTR-10',1,''),'description':('Drive motor',1,''),'unit':('EA',1,''),
               'po':('PO-A',1,''),'receipt':('R-A',1,''),'qty':('10',1,''),'rate':('1180.00',1,''),
               'basis':('incl',1,''),'percent':('18',1,''),'gross':('11800.00',1,'')}
        line2={'code':('MTR-10',2,''),'description':('Drive motor',2,''),'unit':('EA',2,''),
               'po':('PO-B',2,''),'receipt':('R-B',2,''),'qty':('5',2,''),'rate':('1180.00',2,''),
               'basis':('incl',2,''),'percent':('18',2,''),'gross':('5900.00',2,'')}
        # Valid 2-page scan -> both pages OCR'd -> Ready.
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self._mock_model(head,[line1,line2])):
            review=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('mp-ok.pdf',self._rasterize([make_page1('INV-46MP'),page2_goods]))})
            r=self.run_data(review)
            self.assertEqual(r['status'],'Ready',r['checks'])
            self.assertTrue(r['evidence']['2.code']['verified'])
            self.assertTrue(r['evidence']['2.qty']['verified'])
        # Missing goods line on Page 2 -> held.
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self._mock_model({**head,'invoice':('INV-46MP2',1,'')},[line1,line2])):
            review=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('mp-blank.pdf',self._rasterize([make_page1('INV-46MP2'),page2_blank]))})
            r=self.run_data(review)
            self.assertEqual(r['status'],'Needs review')
            self.assertFalse(r['evidence']['2.code']['verified'])

    def test_id_0o_normalization_collision_and_end_anchors(self):
        """0/O + collapsed-0O matching requires a unique known record, checks collisions before exact match, and anchors both ends."""
        # Unique known vendor accepts verbatim, 0<->O, and collapsed 0O/O0 — and nothing looser.
        pool=['SYN-MD01','SYN-AB02']
        self.assertTrue(reader._id_in_text('SYN-MD01','Supplier ID: SYN-MD01',pool))
        self.assertTrue(reader._id_in_text('SYN-MD01','Supplier ID: SYN-MDO1',pool))
        self.assertTrue(reader._id_in_text('SYN-MD01','Supplier ID: SYN-MD0O1',pool))
        self.assertTrue(reader._id_in_text('SYN-MD01','Supplier ID: SYN-MDO01',pool))
        for bad in ('SYN-MD001','SYN-MDOO1','SYN-MD0I','SYN-MD1','SYN-MD012','SYN-MDO12','XSYN-MD01'):
            self.assertFalse(reader._id_in_text('SYN-MD01',f'Supplier ID: {bad}',pool),bad)
        # Collision check runs BEFORE exact match: when both SYN-MD01 and SYN-MDO1 exist, hold even verbatim SYN-MDO1.
        colliding=['SYN-MD01','SYN-MDO1']
        for printed in ('SYN-MDO1','SYN-MD01','SYN-MD0O1'):
            self.assertFalse(reader._id_in_text('SYN-MDO1',f'Supplier ID: {printed}',colliding),printed)
            self.assertFalse(reader._id_in_text('SYN-MD01',f'Supplier ID: {printed}',colliding),printed)
        # End-to-end check: colliding vendor ID in workspace holds an otherwise-clean scanned invoice.
        if reader.find_tesseract():
            with workspace(self.sid) as (s,_):
                s['data']['Vendors'].append(dict(vendor_id='V99',legal_name='Meridian Drives Clone Pvt Ltd',
                                                 identity_reference='SYN-MDO1',status='Approved',currency='INR'))
            ref_pdf=self.path.with_suffix('.pdf')
            invoice(ref_pdf,'INV-46',[('PO-B','R-B',8)])
            with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self.model_response(ref_pdf.read_bytes())):
                review=self.flow.upload('46-scan')
                r=self.run_data(review)
                self.assertEqual(r['status'],'Needs review')
                self.assertFalse(r['evidence']['identity']['verified'])

    def test_tax_basis_derived_only_when_uniquely_balanced(self):
        """Unverified tax basis clears only when verified qty/rate/tax%/line/net/gross uniquely balance; 0%, conflicts, and round-off hold."""
        from copy import deepcopy
        from tests.test_reliability import fixture
        from zamp_ap import rules
        # 1. Positive: incl uniquely balances (30 * 1180 = 35400; net=30000, gross=35400) even when 1.basis is unverified.
        state,run=deepcopy(fixture())
        run['evidence']['1.basis'].update(value='incl',verified=False)
        rules.refresh(state)
        self.assertEqual(run['status'],'Ready',run['checks'])
        self.assertFalse(run['evidence']['1.basis']['verified'])
        # 2. Positive: excl uniquely balances (rate=1000 excl 18% -> gross=35400) when 1.basis is blank & unverified.
        state_e,run_e=deepcopy(fixture())
        run_e['evidence']['1.rate']['value']='1000'
        run_e['evidence']['1.basis'].update(value='',verified=False)
        rules.refresh(state_e)
        self.assertEqual(run_e['status'],'Ready',run_e['checks'])
        # 3. Negative (conflict): model claims 'excl' while verified math balances only 'incl' -> must hold.
        state_c,run_c=deepcopy(fixture())
        run_c['evidence']['1.basis'].update(value='excl',verified=False)
        rules.refresh(state_c)
        self.assertEqual(run_c['status'],'Needs review')
        # 4. Negative (0% tax): both 'incl' and 'excl' satisfy 30 * 1000 = 30000 -> ambiguous -> must hold.
        state_z,run_z=deepcopy(fixture())
        for p in state_z['data']['PO_Lines']: p['tax_rate']='0'
        run_z['evidence']['1.rate']['value']='1000'
        run_z['evidence']['1.percent']['value']='0'
        run_z['evidence']['1.gross']['value']='30000'
        run_z['evidence']['1.basis'].update(value='',verified=False)
        run_z['evidence']['2.rate']['value']='1000'
        run_z['evidence']['2.percent']['value']='0'
        run_z['evidence']['2.gross']['value']='10000'
        run_z['evidence']['tax']['value']='0'
        run_z['evidence']['gross']['value']='40000'
        rules.refresh(state_z)
        self.assertEqual(run_z['status'],'Needs review')
        # 5. Negative (round-off gap): exact-paisa basis derivation safely holds when invoice gross includes round-off.
        state_r,run_r=deepcopy(fixture())
        run_r['evidence']['1.basis'].update(value='incl',verified=False)
        run_r['evidence']['gross']['value']='47200.30'
        run_r['components'].append('Round Off Rs. +0.30')
        run_r['ocr_rows'].append(dict(page=1,text='Round Off Rs. +0.30'))
        rules.refresh(state_r)
        self.assertEqual(run_r['status'],'Needs review')

    def test_cancelled_not_supplied_prose_scan_cannot_reach_ready(self):
        """A headerless scan where item values appear only inside a 'Cancelled ... NOT SUPPLIED' sentence must hold."""
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        def draw(c):
            c.setFont('Helvetica-Bold',15); c.drawString(40,785,'Meridian Drives Pvt Ltd')
            c.setFont('Helvetica',10)
            c.drawString(40,765,'Supplier ID: SYN-MD01')
            c.drawString(40,748,'Buyer ID: B-01')
            c.drawString(360,785,'Invoice no: INV-46')
            c.drawString(360,768,'Date: 2026-12-22')
            c.drawString(360,751,'Currency: INR')
            # Deliberately NO table header: all values appear inside a prose cancellation note.
            c.setFont('Helvetica',9)
            c.drawString(35,660,'Cancelled: MTR-10 Drive motor assembly PO-B R-B EA 8 1,180.00 18% 9,440.00 - NOT SUPPLIED')
            c.setFont('Helvetica',10)
            c.drawString(360,560,'Subtotal 8,000.00')
            c.drawString(360,542,'Tax 1,440.00')
            c.drawString(360,524,'Invoice total 9,440.00')
        scan=self._rasterize([draw])
        ref_pdf=self.path.with_suffix('.pdf')
        invoice(ref_pdf,'INV-46',[('PO-B','R-B',8)])
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self.model_response(ref_pdf.read_bytes())):
            review=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('cancelled-prose.pdf',scan)})
            r=self.run_data(review)
            self.assertEqual(r['status'],'Needs review')
            self.assertNotIn('id="confirm"',review.text)
            for lf in ('1.code','1.qty','1.rate','1.gross'):
                self.assertFalse(r['evidence'][lf]['verified'],lf)

    def test_blank_white_scan_cannot_reach_ready(self):
        """A blank white scanned PDF must never become Ready even if the model returns exact PO values."""
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        from PIL import Image
        ref_pdf=self.path.with_suffix('.pdf')
        invoice(ref_pdf,'INV-46',[('PO-B','R-B',8)])
        blank_buf=io.BytesIO()
        Image.new('RGB',(1200,1600),'white').save(blank_buf,format='PDF')
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=self.model_response(ref_pdf.read_bytes())):
            review=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('blank.pdf',blank_buf.getvalue())})
            r=self.run_data(review)
            self.assertEqual(r['status'],'Needs review')
            for anchor in ('invoice','date','supplier','net','gross'):
                self.assertFalse(r['evidence'][anchor]['verified'],anchor)
            self.assertIn('Model-read',review.text)

    def test_wrong_invoice_number_and_tampered_total_on_scan_blocked(self):
        """A hallucinated invoice number (INV-99-WRONG) or altered total on a scan must never reach Ready."""
        if not reader.find_tesseract(): self.skipTest('Tesseract required')
        import httpx, json
        ref_pdf=self.path.with_suffix('.pdf')
        invoice(ref_pdf,'INV-46',[('PO-B','R-B',8)])
        base=self.model_response(ref_pdf.read_bytes()).json()
        for field,bad_val in [('invoice','INV-99-WRONG'),('gross','9441.00')]:
            payload=json.loads(base['candidates'][0]['content']['parts'][0]['text'])
            for rec in payload['values']:
                if rec['field']==field: rec['value']=bad_val
            mock_resp=httpx.Response(200,request=httpx.Request('POST','https://example.test'),
                json={'candidates':[{'content':{'parts':[{'text':json.dumps(payload)}]}}]})
            with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',return_value=mock_resp):
                review=self.flow.upload('46-scan')
                r=self.run_data(review)
                self.assertEqual(r['status'],'Needs review',f'{field}={bad_val} should be blocked')
                self.assertFalse(r['evidence'][field]['verified'])

    def test_inbox_to_posting(self):
        import httpx
        key=Fernet.generate_key()
        book(self.path)
        config=dict(GMAIL_ADDRESS='ap@example.test',GMAIL_TOKEN_KEY=key.decode(),GMAIL_TOPIC='projects/example/topics/demo',
                    GMAIL_CLIENT_ID='client',GMAIL_CLIENT_SECRET='secret',PROCUREMENT_XLSX=str(self.path),
                    PROCUREMENT_SQL='',GEMINI_API_KEY='test',OCR_ONLY='0')
        with workspace(self.sid) as (s,_):
            s['gmail']=dict(email=config['GMAIL_ADDRESS'],cursor='100',expires=1,refresh=Fernet(key).encrypt(b'demo').decode())
        def response(data):
            return httpx.Response(200,request=httpx.Request('POST','https://example.test'),json=data)
        def post(url,**kw):
            if url==mailbox_sync.TOKEN: return response({'access_token':'token'})
            return self.model_response(Path('samples/INV-42.pdf').read_bytes())
        def request(method,url,**kw):
            self.assertEqual(kw['headers']['Authorization'],'Bearer token')
            if url.endswith('/watch'): return response({'expiration':'9000000000000'})
            if url.endswith('/history'): return response(dict(historyId='101',history=[dict(messagesAdded=[dict(message=dict(id='new'))])]))
            self.assertTrue(url.endswith('/messages/new'))
            return response(dict(threadId='t',raw=base64.urlsafe_b64encode(intake.sample_message(False,True)).decode()))
        with patch.dict(os.environ,config),patch.object(mailbox_sync,'CENTRAL',self.sid),patch.object(sources,'CENTRAL',self.sid),patch.object(mailbox_sync,'configured',return_value=True),patch('httpx.post',side_effect=post),patch('httpx.request',side_effect=request):
            sources.sync(self.sid)
            mailbox_sync.sync(app.process)
            with workspace(self.sid) as (s,_):
                self.assertFalse(s['posted'])
                rid=s['mail_seen']['new'][0]
                self.assertEqual(s['runs'][rid]['reader'],'Gemini')
            page=self.client.get('/runs/'+rid)
            self.assertIn('id="confirm"',page.text)
            self.assertIn('Approved by',self.decide(page,'approve').text)
            mailbox_sync.sync(app.process)
            with workspace(self.sid) as (s,_):
                self.assertEqual(len(s['runs']),1)
                self.assertEqual(len(s['posted']),2)
                self.assertEqual(s['gmail']['cursor'],'101')
                self.assertEqual(s['dataset'],'Connected Excel')

    def test_mail_outage_does_not_skip_attachment(self):
        import httpx
        key=Fernet.generate_key()
        config=dict(GMAIL_ADDRESS='ap@example.test',GMAIL_TOKEN_KEY=key.decode())
        with workspace(self.sid) as (s,_):
            s['gmail']=dict(email=config['GMAIL_ADDRESS'],cursor='10',expires=10**11,refresh=Fernet(key).encrypt(b'demo').decode())
        history=dict(historyId='20',history=[dict(messagesAdded=[dict(message=dict(id=m)) for m in ('a','b')])])
        def mail(clean):
            return dict(threadId='a' if clean else 'b',raw=base64.urlsafe_b64encode(intake.sample_message(False,clean)).decode())
        responses=[history,mail(True),httpx.ReadTimeout('unavailable'),history,mail(False)]
        with patch.dict(os.environ,config),patch.object(mailbox_sync,'CENTRAL',self.sid),patch.object(mailbox_sync,'configured',return_value=True),patch.object(mailbox_sync,'api',side_effect=responses),patch.object(mailbox_sync,'exchange',return_value={'access_token':'token'}):
            with self.assertRaises(httpx.ReadTimeout):
                mailbox_sync.sync(app.process)
            with workspace(self.sid) as (s,_):
                self.assertEqual(s['gmail']['cursor'],'10')
                self.assertEqual(list(s['mail_seen']),['a'])
            mailbox_sync.sync(app.process)
            with workspace(self.sid) as (s,_):
                self.assertEqual(s['gmail']['cursor'],'20')
                self.assertEqual(len(s['runs']),2)
                self.assertFalse(s['posted'])

    def test_independent_timeout_preserves_model_reading(self):
        result=reader.local(reader.PdfReader('samples/INV-42.pdf'))
        with patch.object(app,'gemini_enabled',return_value=True), patch.object(reader,'independent',side_effect=TimeoutError), patch.object(reader,'model',return_value=result) as model:
            page=self.flow.upload(42)
        model.assert_called_once()
        run=self.run_data(page)
        self.assertEqual(run['status'],'Failed')
        self.assertTrue(run['checks'])
        self.assertIn('Independent PDF reader unavailable',page.text)
        self.assertIn('INV-42',page.text)
        self.assertNotIn('id="confirm"',page.text)
        self.assertEqual(self.run_data(self.decide(page,'retry'))['status'],'Ready')

    def test_model_failure_requires_explicit_retry(self):
        import httpx
        with patch.dict(os.environ,GEMINI_API_KEY='test',OCR_ONLY='0'),patch('zamp_ap.reader.httpx.post',side_effect=httpx.ReadTimeout('secret')):
            page=self.flow.upload(42)
            self.assertEqual(self.run_data(page)['status'],'Failed')
            self.assertNotIn('id="confirm"',page.text)
            self.assertNotIn('secret',page.text)
            self.assertIn('Gemini unavailable',page.text)
            self.assertIn('INV-42',page.text)
        result=self.decide(page,'retry')
        self.assertEqual(self.run_data(result)['status'],'Ready')
        self.assertEqual(self.run_data(result)['attempt'],2)

    def test_advance_fixture_rolls_back(self):
        imported=self.client.post('/imports',data=self.flow.form(),files={'files':('register.xlsx',Path('samples/procurement-advances.xlsx').read_bytes())})
        self.assertEqual(imported.status_code,200)
        page=self.flow.upload('57-advance')
        self.assertIn('Net payable ₹7,800.00',page.text)
        with patch('zamp_ap.worker.balances',side_effect=RuntimeError('injected')):
            with self.assertRaises(RuntimeError): self.decide(page,'approve')
        with workspace(self.sid) as (s,_):
            self.assertFalse(s.get('applied'))
            self.assertFalse(s['posted'])
            self.assertEqual(advances.remaining(s)['ADV-7'],400000)
        self.assertIn('Approved by',self.decide(page,'approve').text)

    def test_hosted_checklist(self):
        book(self.path)
        settings=dict(PROCUREMENT_XLSX=str(self.path),PROCUREMENT_SQL='',GEMINI_API_KEY='test',OCR_ONLY='0')
        def email(name,thread):
            raw=Path(f'samples/INV-{name}.pdf').read_bytes()
            with workspace(self.sid) as (s,q):
                rid,=intake.ingest(self.sid,s,q,message(raw,reply=name=='44-R1'),name,thread)
            with patch('zamp_ap.reader.httpx.post',return_value=self.model_response(raw)):
                app.process(self.sid,rid,1)
            return self.client.get('/runs/'+rid)
        with patch.object(sources,'CENTRAL',self.sid),patch.dict(os.environ,settings):
            sources.sync(self.sid)
            self.assertIn('Hosted demo checks',self.client.get('/imports').text)
            self.decide(email('45-unfamiliar','clean'),'approve')
            self.decide(email('44','replacement'),'reject',reason='Net rate exceeds PO by 20%')
            self.decide(email('44-R1','replacement'),'approve')
            with workspace(self.sid) as (s,_):
                checks=app.release_checks.evidence(s,sources.source_name(),False,True,True)
                self.assertEqual(list(checks.values())[-3:],[True,True,True],checks)
                self.assertFalse(checks['PostgreSQL connected'])
                s['posted'].append(dict(s['posted'][-1]))
                self.assertFalse(list(app.release_checks.evidence(s,sources.source_name(),False,True,True).values())[-1])
                s['posted'].pop()
            with workspace(self.sid) as (s,_):
                s['mail_seen'].clear()
                self.assertEqual(list(app.release_checks.evidence(s,sources.source_name(),False,True,True).values())[-2:],[False,False])

    def test_preloaded_gmail(self):
        key=Fernet.generate_key()
        cfg=dict(GMAIL_ADDRESS='ap@example.test',GMAIL_TOKEN_KEY=key.decode())
        with workspace(self.sid) as (s,_):
            s['gmail']=dict(email=cfg['GMAIL_ADDRESS'],cursor='5',expires=10**11,refresh=Fernet(key).encrypt(b'demo').decode())
        fetched=[]
        def api(token,path,**kwargs):
            if path=='history': return {'historyId':'8','history':[{'messagesAdded':[{'message':{'id':'new'}}]}]}
            if path=='messages':
                self.assertEqual(kwargs['q'],'in:inbox has:attachment filename:pdf')
                if kwargs['pageToken']: return {'messages':[{'id':'old'}]}
                return {'messages':[{'id':'new'}],'nextPageToken':'p2'}
            mid=path.split('/')[-1]
            fetched.append(mid)
            return dict(threadId=mid,raw=base64.urlsafe_b64encode(intake.sample_message(False,mid=='old')).decode())
        self.assertEqual(self.client.post('/backfill',data=self.flow.form()).status_code,403)
        with patch.dict(os.environ,cfg),patch.object(sources,'CENTRAL',self.sid),patch.object(mailbox_sync,'CENTRAL',self.sid),patch.object(mailbox_sync,'configured',return_value=True),patch.object(mailbox_sync,'api',side_effect=api),patch.object(mailbox_sync,'exchange',return_value={'access_token':'token'}):
            for _ in range(2):
                queued=self.client.post('/backfill',data=self.flow.form())
                self.assertIn('Import queued or running',queued.text)
                mailbox_sync.sync(app.process)
                self.assertIn('Last inbox import completed',self.client.get('/imports').text)
            with workspace(self.sid) as (s,_):
                self.assertEqual(fetched,['old','new'])
                self.assertEqual(len(s['runs']),2)
                self.assertFalse(s['posted'])
                self.assertEqual(s['gmail']['cursor'],'8')

    def test_supplier_follow_up(self):
        original=self.deliver(44,'original')
        self.assertEqual(self.decide(original,'follow-up').status_code,409)
        rejected=self.decide(original,'reject',reason='Check contract rate')
        self.assertNotIn('requested',self.run_data(rejected))
        waiting=self.decide(rejected,'follow-up')
        self.assertIn('requested',self.run_data(waiting))
        self.assertIn('data-waiting="yes"',self.client.get('/').text)
        self.assertEqual(self.run_data(waiting)['status'],'Rejected')
        self.deliver('44-R1','reply',reply=True)
        self.assertNotIn('data-waiting="yes"',self.client.get('/').text)

    def test_unfamiliar_digital_layout(self):
        from reportlab.pdfgen.canvas import Canvas
        stream=io.BytesIO()
        pdf=Canvas(stream)
        for i,text in enumerate(['North Wind Ltd','Supplier GSTIN: 27ABCDE1234F1Z5',
            'Bill To GSTIN: 36ABCDE1234F1Z6','Invoice # FY26/INV/031','Due date 2027-01-16',
            'Invoice Date 17 Dec 2026','CGST 9% 90.00','SGST 9% 90.00','Grand Total INR 1,180.00']):
            pdf.drawString(60,775-i*30,text)
        pdf.save()
        page=self.client.post('/uploads',data=self.flow.form(),files={'files':('supplier.pdf',stream.getvalue())})
        r=self.run_data(page)
        self.assertEqual(r['status'],'Needs review')
        self.assertTrue(r['single_reader'])
        for k,v in dict(identity='27ABCDE1234F1Z5',buyer='36ABCDE1234F1Z6',invoice='FY26/INV/031',date='17 Dec 2026',gross='1180.00').items():
            self.assertEqual(r['evidence'][k]['value'],v)
            self.assertTrue(r['evidence'][k]['verified'],k)
        self.assertFalse(r['evidence']['tax']['value'])
        self.assertNotIn('id="confirm"',page.text)

    def test_messy_directory_sheet_agent(self):
        # Verify sheet_agent ingests both a single ugly workbook and a 4-file messy directory (ignoring Office_Budget_Dec.xlsx).
        from zamp_ap import sheet_agent, procurement
        from zamp_ap.paths import ROOT
        messy_dir=ROOT/'demo_sheets'/'realistic_company'
        clean_path=ROOT/'demo_sheets'/'vanzer-procurement-live.xlsx'
        if not messy_dir.exists() or not clean_path.exists():
            self.skipTest('Demo messy sheets not generated')
        clean=procurement.imported({clean_path.name:clean_path.read_bytes()},[])
        # 1. Single messy workbook matches canonical data identically.
        single_path=ROOT/'demo_sheets'/'vanzer-messy-ops-v3.xlsx'
        if single_path.exists():
            single_data,single_report=sheet_agent.ingest({single_path.name:single_path.read_bytes()},[])
            self.assertEqual(single_data,clean)
            self.assertTrue(any(k['label']=='PO-X99' for k in single_report['skipped']))
        # 2. Multi-file messy directory upload through /imports (including junk Office_Budget_Dec.xlsx).
        payload=[('files',(f'realistic_company/{p.name}',p.read_bytes(),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))
                 for p in sorted(messy_dir.glob('*.xlsx'))]
        res=self.client.post('/imports',data=self.flow.form(),files=payload)
        self.assertEqual(res.status_code,200,res.text[:200])
        imports_page=self.client.get('/imports').text
        self.assertIn('Last import report',imports_page)
        self.assertIn('Office_Budget_Dec.xlsx',imports_page)
        self.assertIn('PO-X99',imports_page)
        # 3. Sample INV-57-advance checks PO-B, ADV-7 (Advances_Open), and PO-B packaging cap (Terms_Notes) from the messy directory.
        inv=self.flow.upload('57-advance')
        self.assertIn('ADV-7',inv.text)
        self.assertIn('Line 1 · Terms',inv.text)
