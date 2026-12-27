import os,sys,tempfile,re,unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
# Guard temp DB creation so importing test_flow under two module names during
# `unittest discover -s tests` (both `tests.test_flow` and `test_flow`) never
# overwrites AP_DB after zamp_ap.app has already initialized the schema.
if 'zamp_ap.app' not in sys.modules:
    tmp=tempfile.TemporaryDirectory()
    os.environ['AP_DB']=tmp.name+'/test.sqlite'
    TMP_DIR=Path(tmp.name)
else:
    TMP_DIR=Path(os.environ['AP_DB']).parent
for k in ['DATABASE_URL','GEMINI_API_KEY','HTTPS_ONLY','GMAIL_CLIENT_ID','PROCUREMENT_XLSX','PROCUREMENT_SQL','AP_ACCESS_TOKEN','OCR_ONLY']: os.environ.pop(k,None)
if os.getenv('AP_RUN_PG_TESTS')=='1':
    os.environ['DATABASE_URL']=os.environ['AP_TEST_DATABASE_URL']
os.environ['AP_TESTING']='1'
os.environ.pop('AP_REQUIRE_HUMAN_APPROVAL',None)
os.environ['AP_APPROVAL_LIMIT_INR']='100000'
os.environ.pop('AP_MANAGER_TOKEN',None)
# Package-qualified imports for the src/zamp_ap layout.
from zamp_ap.app import app,uid
from fastapi.testclient import TestClient
from zamp_ap.rules import within,history
from datetime import datetime,timezone

def field(page,k):
    return re.search('name="'+k+'" value="([^"]+)"',page.text)[1]

class Flow(unittest.TestCase):
    def setUp(self):
        self.c=TestClient(app)
        self.csrf=field(self.c.get('/'),'csrf')
    def form(self,item=None,**kw):
        f=dict(csrf=self.csrf,key=uid(),**kw)
        if item is not None: f['stamp']=field(item,'stamp')
        return f
    def upload(self,n=42,page=None):
        path=Path(f'samples/INV-{n}.pdf')
        url='/uploads' if page is None else self.route(page,'revisions')
        res=self.c.post(url,data=self.form(page),files={'files':(path.name,path.read_bytes())})
        self.assertEqual(res.status_code,200,res.text[:200])
        return res
    def route(self,page,op):
        return '/claims/'+page.url.path.split('/')[-1]+'/'+op
    def test_end_to_end(self):
        a=self.upload()
        self.assertIn('Ready for approval',a.text)
        self.assertIn('₹35,400.00',a.text)
        self.assertIn('₹11,800.00',a.text)
        self.assertIn('₹59,000.00',self.c.get('/').text)
        self.assertEqual(self.c.get(a.url.path+'/source?page=1').headers['content-type'],'image/png')
        f=self.form(a)
        url=self.route(a,'approve')
        for i in range(2):
            result=self.c.post(url,data=f)
            self.assertIn('Approved by',result.text)
        new=TestClient(app)
        new.cookies.update(self.c.cookies)
        home=new.get('/').text
        self.assertIn('₹23,600.00',home)
        self.assertIn('₹11,800.00',home)
        self.assertIn('R-A · 0 EA',home)
        self.assertIn('R-B · 10 EA',home)
        self.assertIn('Duplicate blocked',self.upload().text)
        self.assertEqual(TestClient(app).get(a.url.path).status_code,404)
    def test_contention(self):
        a=self.upload()
        b=self.upload(43)
        self.assertIn('short 30 EA',b.text)
        a=self.c.get(a.url)
        self.assertIn('short 30 EA',a.text)
        self.assertEqual(self.c.post(self.route(b,'approve'),data=self.form(b)).status_code,409)
        done=self.c.post(self.route(b,'approve'),data=self.form(b,ack='on',reason='Verified receipt'))
        self.assertIn('Approved by',done.text)
        self.assertIn('Short by 30 EA',self.c.get(a.url).text)
    def test_concurrent(self):
        a=self.upload()
        b=self.upload(43)
        def approve(x):
            client=TestClient(app)
            client.cookies.update(self.c.cookies)
            return client.post(self.route(x,'approve'),data=self.form(x,ack='on',reason='Verified')).text
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum('Approved by' in html for html in pool.map(approve,[self.c.get(a.url),b])),1)
    def test_replacement(self):
        a=self.upload(44)
        self.assertIn('+20.00%',a.text)
        self.assertNotIn('Approve invoice',a.text)
        rejected=self.c.post(self.route(a,'reject'),data=self.form(a,reason='Rate exceeds limit'))
        self.assertIn('Rejected by',rejected.text)
        self.assertIn('Ready for approval',self.upload(42,rejected).text)
    def test_correction(self):
        a=self.upload()
        result=self.c.post(self.route(a,'corrections'),data=self.form(a,field='1.qty',value='31',page='1',confirmed='on',reason='test conflict'))
        self.assertIn('Short by 1 EA',result.text)
        self.assertIn('Superseded',self.c.get(a.url).text)
    def test_import(self):
        for paths in [[Path('samples/procurement.xlsx')],list(Path('samples/csv').glob('*.csv'))]:
            res=self.c.post('/imports',data=self.form(),files=[('files',(p.name,p.read_bytes())) for p in paths])
            self.assertEqual(res.status_code,200,res.text[:200])
        res=self.c.post('/imports',data=self.form(),files={'files':('bad.csv',b'x')})
        self.assertEqual(res.status_code,422)
        self.assertIn('v3',self.c.get('/').text)
    def test_rollback(self):
        a=self.upload()
        # Patch targets must use the full zamp_ap.* module path.
        with patch('zamp_ap.worker.balances',side_effect=RuntimeError('injected')):
            with self.assertRaises(RuntimeError): self.c.post(self.route(a,'approve'),data=self.form(a))
        self.assertIn('₹59,000.00',self.c.get('/').text)
        self.assertIn('Ready for approval',self.c.get(a.url).text)
    def test_unreadable_and_retry(self):
        with patch('zamp_ap.reader.local',side_effect=ValueError('failure')):
            a=self.upload()
        self.assertIn('Reader failed',a.text)
        self.assertNotIn('Approve invoice',a.text)
        b=self.c.post(self.route(a,'retry'),data=self.form(a))
        self.assertIn('Ready for approval',b.text)
        self.assertEqual(a.url,b.url)
    def test_source_conflict(self):
        from zamp_ap import reader
        local=reader.local
        def wrong(pdf):
            head,lines,rest=local(pdf)
            lines[0]['rate']=('1180',*lines[0]['rate'][1:])
            return head,lines,rest
        with patch('zamp_ap.reader.local',side_effect=wrong):
            a=self.upload(44)
        self.assertIn('Reading · 1.rate',a.text)
        self.assertIn('Supplier',a.text)
        self.assertNotIn('Approve invoice',a.text)
        self.assertIn('₹59,000.00',self.c.get('/').text)
    def test_stale_evidence(self):
        a=self.upload()
        self.upload(43)
        result=self.c.post(self.route(a,'approve'),data=self.form(a))
        self.assertIn('evidence changed',result.text)
        self.assertIn('₹59,000.00',self.c.get('/').text)
    def test_upload_replay_and_csrf(self):
        f=self.form()
        files={'files':('a.pdf',Path('samples/INV-42.pdf').read_bytes())}
        a=self.c.post('/uploads',data=f,files=files)
        self.assertEqual(a.url,self.c.post('/uploads',data=f,files=files).url)
        self.assertEqual(self.c.post('/uploads',data=dict(f,csrf='wrong'),files=files).status_code,409)
    def generated(self,ref,rate=1180,qty=10):
        from zamp_ap.samples import invoice
        path=TMP_DIR/'fresh.pdf'
        invoice(path,ref,[('PO-B','R-B',qty)],rate)
        return self.c.post('/uploads',data=self.form(),files={'files':('fresh.pdf',path.read_bytes())})

    def test_ppv_full_quantity(self):
        a=self.generated('INV-100',1191.8,20)
        self.assertIn('Ready for approval',a.text)
        self.assertIn('+1.00%',a.text)
        self.assertIn('₹23,600.00',a.text)
        approved=self.c.post(self.route(a,'approve'),data=self.form(a))
        self.assertIn('Approved by',approved.text)
        balances=self.c.get('/balances').text
        self.assertIn('₹23,836.00',balances)
        self.assertIn('₹200.00',balances)
        self.assertIn('R-B · 0 EA',balances)
        self.assertIn('₹0.00',balances)
        self.assertIn('Short by 1 EA',self.generated('INV-101',1180,1).text)

    def test_duplicate_identity(self):
        original=self.upload(43)
        self.c.post(self.route(original,'approve'),data=self.form(original))
        for ref in ('inv43','INV39'):
            duplicate=self.generated(ref)
            self.assertIn('Duplicate blocked',duplicate.text)
            self.assertNotIn('id="confirm"',duplicate.text)

    def test_rejected_history(self):
        for ref in ['INV-201','INV-201','INV-202']:
            run=self.generated(ref,1416)
            rejected=self.c.post(self.route(run,'reject'),data=self.form(run,reason='Rate mismatch'))
            self.assertIn('Rejected by',rejected.text)
        clean=self.generated('INV-203')
        self.assertIn('2 positive claims',clean.text)
        self.assertIn('₹4,000.00 in 30 days',clean.text)
        small=self.generated('INV-204',1191.8)
        self.assertIn('3 positive claims',small.text)
        self.assertIn('₹4,100.00 in 30 days',small.text)
        self.assertNotIn('id="confirm"',small.text)

    def test_unverified_rejection(self):
        from zamp_ap import reader
        local=reader.local
        def wrong(pdf):
            head,lines,other=local(pdf)
            lines[0]['qty']=('9',*lines[0]['qty'][1:])
            return head,lines,other
        with patch('zamp_ap.reader.local',side_effect=wrong):
            r=self.generated('INV-300',1416)
        self.c.post(self.route(r,'reject'),data=self.form(r,reason='Bad reading'))
        self.assertIn('0 positive claims',self.generated('INV-301').text)

    def test_status_and_unfamiliar(self):
        a=self.upload('45-unfamiliar')
        self.assertIn('Ready for approval',a.text)
        self.assertIn('Inferred',a.text)
        self.assertIn('DC-719',a.text)
        self.assertNotIn('http-equiv',a.text)
        url='/api'+a.url.path+'/status'
        result=self.c.get(url).json()
        self.assertEqual(len(result['stages']),6)
        self.assertTrue(all(t['status']=='passed' and t['duration_ms']>=0 and t['summary'] for t in result['stages']))
        self.assertEqual(TestClient(app).get(url).status_code,404)
        scan=self.upload('46-scan')
        self.assertNotIn('id="confirm"',scan.text)
        self.assertIn('Needs Review',scan.text)

    def test_column_evidence(self):
        from zamp_ap import reader
        raw=Path('samples/INV-45-unfamiliar.pdf').read_bytes()
        h,lines,extras=reader.local(reader.PdfReader(reader.io.BytesIO(raw)))
        lines[0]['qty']=('2000',1,'Drive controller')
        h['tax']=('2160',1,'IGST')
        result=reader.verify((h,lines,extras),reader.independent(raw))['evidence']
        self.assertFalse(result['1.qty']['verified'])
        self.assertTrue(result['tax']['verified'])
        self.assertTrue(result['1.rate']['box'])
        t=reader.verify(({'tax':('7200',1,'Tax 7,200')},[],[]),[(1,'Tax (18%): ₹7,200',[0,0,1,1])])
        self.assertTrue(t['evidence']['tax']['verified'])

    def test_thresholds(self):
        self.assertTrue(within(200000,10000000))
        self.assertFalse(within(200100,10000000))
        self.assertFalse(within(150000,5000000))
        now=datetime.now(timezone.utc)
        rows=[dict(claim_id=i,vendor_id='V',approved_at=now.isoformat(),positive_variance='2000') for i in range(2)]
        self.assertEqual(history(rows,'V',100000,now),(3,500000))
    def test_tax_summary_excludes_line_totals(self):
        from zamp_ap import reader
        def tax(*texts):
            head,_,_=reader.parse_ocr([(1,t,[]) for t in texts])
            return head.get('tax')
        rows=('SKU Qty Rate GST % Gross','ABC 3 100.00 10% 330.00')
        self.assertIsNone(tax(*rows))
        self.assertEqual(tax(*rows,'Tax (10%) 30.00'),('30.00',1,'Tax (10%) 30.00'))
        self.assertEqual(tax('GST','INR 30.00'),('30.00',1,'INR 30.00'))
        self.assertIsNone(tax('GST','Invoice total 330.00'))

    def test_legacy_upload_missing_mail(self):
        from zamp_ap.app import workspace,uid
        sid=uid()
        with patch('zamp_ap.app.session',return_value=sid):
            self.upload()
            with workspace(sid) as (state,_):
                r=next(iter(state['runs'].values()))
                r.pop('mail',None)
                r['evidence']['supplier']['value']=''
            page=self.c.get('/')
            self.assertEqual(page.status_code,200)
            self.assertIn('Unknown supplier',page.text)
            self.assertEqual(self.c.get('/favicon.ico').status_code,200)

    def test_ocr_scan_display(self):
        # Verify deskewed Tesseract OCR extracts structured fields and runs 3-way matching on INV-46 without Gemini.
        res=self.upload('46-scan')
        self.assertEqual(res.status_code,200)
        self.assertIn('Tesseract OCR',res.text)
        self.assertIn('Meridian Drives',res.text)
        self.assertIn('INV-46',res.text)
        self.assertIn('PO-B',res.text)
        self.assertIn('9,440.00',res.text)
        self.assertNotIn('install Tesseract',res.text)
        self.assertIn('OCR Text (',res.text)
    def test_realistic_unfamiliar_scan_ocr(self):
        # Verify parse_ocr handles unfamiliar realistic headers (e.g., invoice_ssum.pdf) without peeking at POs.
        import sqlite3, json
        from zamp_ap import reader
        db_path=Path('review.sqlite')
        if not db_path.exists(): self.skipTest('No local review.sqlite with invoice_ssum.pdf')
        db=sqlite3.connect(db_path)
        try:
            row=db.execute('SELECT body FROM spaces').fetchone()
            if not row: self.skipTest('No workspace in review.sqlite')
            s=json.loads(row[0])
            hashes=[r['hash'] for r in s.get('runs',{}).values() if 'ssum' in r.get('name','')]
            if not hashes: self.skipTest('invoice_ssum.pdf not found in review.sqlite')
            raw=db.execute('SELECT pdf FROM documents WHERE hash=?',(hashes[-1],)).fetchone()[0]
        finally:
            db.close()
        rows=reader.independent(raw)
        head,lines,_=reader.parse_ocr(rows)
        self.assertIn('Fountainhead',head.get('supplier',('',))[0])
        self.assertEqual(head.get('invoice',('',))[0],'GALT-009')
        self.assertEqual(head.get('currency',('',))[0],'USD')
        self.assertEqual(head.get('gross',('',))[0],'11812.50')
        # Verify the AP Financial Numbers card shows structured USD figures instead of dumping raw OCR text at top.
        res=self.c.post('/uploads',data=self.form(),files={'files':('invoice_ssum.pdf',raw)})
        self.assertEqual(res.status_code,200)
        self.assertIn('Extracted Financial Numbers',res.text)
        self.assertIn('$11,812.50',res.text)
        self.assertNotIn('₹11,812.50',res.text)
        self.assertIn('$9,000.00',res.text)
        self.assertIn('$1,562.50',res.text)
        self.assertIn('-$26,588.00',res.text)
        self.assertIn('Account summary',res.text)
        self.assertNotIn('OCR Extracted Text',res.text)
        self.assertIn('OCR Text (43)',res.text)




class WorkerFlow(unittest.TestCase):
    """Exercise the optional automatic demo policy in isolation."""
    def setUp(self):
        mode=patch.dict(os.environ,AP_REQUIRE_HUMAN_APPROVAL='0')
        mode.start()
        self.addCleanup(mode.stop)
        self.client=TestClient(app)
        home=self.client.get('/')
        self.assertEqual(home.status_code,200)
        self.csrf=field(home,'csrf')
        self.assertEqual(self.client.get('/favicon.ico').status_code,200)

    def action(self,action,page=None,code=200,**kw):
        data=dict(csrf=self.csrf,key=uid(),**kw)
        url='/'+action
        if page is not None:
            data['stamp']=field(page,'stamp')
            url='/claims/'+page.url.path.split('/')[-1]+url
        result=self.client.post(url,data=data)
        self.assertEqual(result.status_code,code,result.text[:180])
        return result

    def test_morning_to_export(self):
        import csv,io
        home=self.action('morning')
        self.assertEqual(home.text.count('data-status="Approved"'),3)
        self.assertEqual(home.text.count('data-status="Duplicate blocked"'),1)
        self.assertEqual(home.text.count('data-status="Needs review"'),2)
        self.assertIn('67%',home.text)
        def get_action(name):
            path=re.search(r'href="(/runs/[^"]+)">'+name+'<',home.text)[1]
            result=self.client.get(path)
            self.assertEqual(result.status_code,200)
            return result
        blocked=get_action('View original')
        self.assertIn('View original approval',blocked.text)
        missing=get_action('Ask receiving')
        self.action('approve',missing,code=409)
        saved=self.action('draft',missing,to='Receiving',message='Please confirm the count')
        self.assertIn('Draft saved',saved.text)
        waiting=self.action('dispatch',saved,to='Receiving',message='Please confirm the count')
        self.assertIn('Waiting for Receiving',waiting.text)
        self.assertIn('Next check',waiting.text)
        rate=get_action('Verify rate')
        reply=self.action('dispatch',rate,to='Supplier')
        self.assertIn('Waiting for Supplier',reply.text)
        self.assertIn('Simulate corrected reply',reply.text)
        corrected=self.action('sample-mail',reply)
        self.assertIn('Revision comparison',corrected.text)
        self.assertIn('Approved by Tier 0',corrected.text)
        exported=self.client.get('/erp/json')
        self.assertEqual(exported.status_code,200)
        rows=exported.json()
        self.assertEqual({x['invoice_id'] for x in rows},{'INV-51','INV-52','INV-45','INV-44-R1'})
        self.assertEqual(len({x['claim_id'] for x in rows}),4)
        self.assertTrue(all(len(x['audit_hash'])==64 for x in rows))
        out=self.client.get('/erp/csv')
        self.assertEqual(out.status_code,200)
        self.assertEqual(list(csv.DictReader(io.StringIO(out.text))),rows)
        recalled=self.action('recall',corrected,reason='Verify allocation')
        self.assertIn('Ready for approval',recalled.text)
        self.assertEqual(len(self.client.get('/erp/json').json()),3)
        self.action('reset')
        self.assertEqual(self.client.get('/erp/json').json(),[])

    def test_manual_role_and_batch(self):
        self.action('policy',toggle='1')
        self.action('policy',limit='10000',finance='12000')
        files=[('files',(str(i)+'.pdf',Path('samples/INV-'+i+'.pdf').read_bytes())) for i in ('45-unfamiliar','44')]
        home=self.client.post('/uploads',files=files,data=dict(csrf=self.csrf,key=uid()))
        self.assertEqual(home.status_code,200)
        self.assertIn('Finance Approver',home.text)
        path=re.search(r'data-status="Ready"[^>]+data-url="([^"]+)"',home.text)[1]
        invoice=self.client.get(path)
        self.action('approve',invoice,code=403)
        assigned=self.action('role',invoice,role='AP manager')
        approved=self.action('approve',assigned)
        self.assertIn('Approved by Finance Approver',approved.text)
        self.assertEqual(len(self.client.get('/erp/json').json()),1)

    def test_no_auto_post_on_contention(self):
        self.action('policy',limit='60000',finance='100000')
        files=[('files',(str(i)+'.pdf',Path(f'samples/INV-{i}.pdf').read_bytes())) for i in (42,43)]
        home=self.client.post('/uploads',files=files,data=dict(csrf=self.csrf,key=uid()))
        self.assertEqual(home.status_code,200)
        self.assertIn('Contention',home.text)
        self.assertEqual(self.client.get('/erp/json').json(),[])

if __name__=='__main__': unittest.main()
