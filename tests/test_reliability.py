import io, json, os, unittest, httpx
from unittest.mock import patch, Mock, call
from pathlib import Path
from tests import test_flow
from zamp_ap import reader, rules, worker, procurement, app
from zamp_ap.storage import workspace

def fixture(raw=None):
    raw=raw or Path('samples/INV-42.pdf').read_bytes()
    rows=reader.independent(raw)
    r=reader.verify(reader.local(reader.PdfReader(io.BytesIO(raw))),rows)
    r.update(id='test',claim='test',hash='hash',events=[],status='Needs review',ocr_rows=reader.ocr_lines(rows))
    s=dict(runs={'test':r},version=1,data=procurement.seeded(),posted=[])
    rules.refresh(s)
    return s,r

class Reliability(unittest.TestCase):
    def test_scan_round_review(self):
        for printed,expected in [('Round Off Rs.0.31','Ready'),(': : a oe Round Off Rs.0:31','review'),
                                 ('Round Off Rs.0.32','conflict')]:
            with self.subTest(printed=printed):
                s,r=fixture()
                r.update(verification_mode='math_erp',components=['Round Off Rs. 0:31'])
                r['evidence']['gross']['value']='47200.31'
                r['ocr_rows'].append(dict(text=printed,page=1,box=None))
                rules.refresh(s)
                self.assertEqual(r['status'],'Ready' if expected=='Ready' else 'Needs review')
                self.assertEqual(bool(r.get('round_review')),expected=='review')
                if expected=='review':
                    r['round_verified']=dict(proof=r['round_review'],actor='AP',amount=31)
                    rules.refresh(s)
                    self.assertEqual(r['status'],'Ready')
                self.assertFalse(s['posted'])

    def test_round_review(self):
        flow=test_flow.Flow()
        sid=app.uid()
        flow.setUp()
        with patch('zamp_ap.app.session',return_value=sid):
            page=flow.upload()
            rid=page.url.path.split('/')[-1]
            with workspace(sid) as (s,_):
                r=s['runs'][rid]
                r['evidence']['gross']['value']='47200.31'
                r['components'].append('Round Off: Rs. 0:31 (page 1)')
                r['ocr_rows'].append(dict(text='Round Off: Rs. 0:31',page=1,box=None))
            page=flow.c.get(page.url)
            self.assertIn('id="verify-round"',page.text)
            for amount in ('1.01','-0.30','0.30'):
                result=flow.c.post(flow.route(page,'verify-round'),data=flow.form(page,confirmed='yes',amount=amount))
                if amount!='0.30': self.assertGreaterEqual(result.status_code,400)
            self.assertIn('Ready for approval',result.text)
            self.assertIn('data-open="approve"',result.text)
            self.assertIn('Difference \u20b90.01',result.text)
            with workspace(sid) as (s,_):
                r=s['runs'][rid]
                self.assertEqual(r['round_verified']['amount'],30)
                self.assertEqual(r['round_off_paise'],31)
                self.assertFalse(s['posted'])
                r['components'].append('Unknown charge')
                rules.refresh(s)
                self.assertEqual(r['status'],'Needs review')

    def test_split(self):
        for text,ok in [('CGST 9%: 3600.00|SGST (9%) 3,600.00',True),('CGST 3600|UTGST 3600',True),
                        ('IGST 7200',True),('CGST 3600',False),('CGST 3600|SGST 3000',False),
                        ('CGST 3600|IGST 3600',False),('IGST 7199.99',False),('IGST 7200|Total tax 7201',False)]:
            with self.subTest(text=text):
                s,r=fixture()
                r['evidence']['tax'].update(value='',verified=False)
                r['components']=text.split('|')
                r['ocr_rows']=[dict(text=x,page=1) for x in r['components']]
                rules.refresh(s)
                self.assertEqual(r['status']=='Ready',ok)
                r['evidence']['tax'].update(value='7200',verified=True)
                rules.refresh(s)
                self.assertEqual(r['status']=='Ready',ok)
                r['ocr_rows']=[]
                rules.refresh(s)
                self.assertEqual(r['status'],'Needs review')

    def test_rounding_and_export(self):
        for total in (47201,47199,47202):
            s,r=fixture()
            before=r['usage']
            r['evidence']['gross']['value']=str(total)
            rules.refresh(s)
            self.assertEqual(r['usage'],before)
            if total==47202:
                self.assertEqual(r['status'],'Needs review')
                continue
            self.assertEqual(r['due_paise'],total*100)
            worker.post(s,r,'AP','key')
            row=json.loads(worker.export(s,'json'))[0]
            self.assertEqual(row['round_off'],f'{total-47200}.00')
            self.assertEqual(row['net_payable'],f'{total}.00')
        s,r=fixture()
        r['evidence']['1.gross']['value']='35400.01'
        rules.refresh(s)
        self.assertEqual(r['status'],'Needs review')

    def test_exact_id(self):
        s,r=fixture()
        r['evidence']['supplier']['value']='Meridian Drives Private Limited'
        rules.refresh(s)
        self.assertEqual(r['status'],'Ready')
        self.assertNotEqual(rules.normalise_name('Drives LLP'),rules.normalise_name('Drives Ltd'))
        r['evidence']['identity']['value']='other'
        rules.refresh(s)
        self.assertEqual(r['status'],'Needs review')

    def test_headers(self):
        for ref,warning in [('46',False),('47',True)]:
            rows=[(1,"Invoice ' no: INV-46",[]),(2,"Invoice 7 no: INV-"+ref,[])]
            self.assertEqual(bool(reader.verify(({},[],[]),rows)['components']),warning)

    @patch.dict(os.environ,GEMINI_API_KEY='mock')
    @patch('time.sleep')
    @patch('zamp_ap.reader.httpx.post')
    def test_retries(self,post,sleep):
        ok=Mock()
        ok.json.return_value={'candidates':[{'content':{'parts':[{'text':'{"values":[],"lines":[],"other_components":[]}'}]}}]}
        post.side_effect=[httpx.Response(429,request=httpx.Request('POST','https://example.test')),httpx.ReadTimeout('retry'),ok]
        reader.model(b'',0)
        # Verify 2 jittered in-flight backoff sleeps (1.5s and 4.0s +/- 20%) without hardcoding exact floats.
        self.assertEqual(len(sleep.call_args_list),2)
        self.assertTrue(1.0<=sleep.call_args_list[0].args[0]<=2.0)
        self.assertTrue(3.0<=sleep.call_args_list[1].args[0]<=5.0)
        self.assertEqual(post.call_args.kwargs['timeout'],45)
        with self.assertRaises(TimeoutError): reader.model(b'',0,deadline=0)
        self.assertEqual(post.call_count,3)

    def test_failure_and_retry(self):
        flow=test_flow.Flow()
        flow.setUp()
        with patch.dict(os.environ,GEMINI_API_KEY='mock'),patch('time.sleep'),patch('zamp_ap.reader.httpx.post',side_effect=httpx.ReadTimeout('offline')) as p:
            page=flow.upload()
            self.assertEqual(p.call_count,3)
            self.assertIn('Retry',page.text)
        self.assertIn('Ready for approval',flow.c.post(flow.route(page,'retry'),data=flow.form(page)).text)

    def test_mapping_releases_lock_and_rechecks(self):
        flow=test_flow.Flow()
        flow.setUp()
        sid=app.uid()
        def map_files(files,posted):
            with workspace(sid) as (s,_): s['version']+=1
            return procurement.seeded(),{}
        with patch('zamp_ap.app.session',return_value=sid),patch('zamp_ap.sheet_agent.ingest',side_effect=map_files):
            res=flow.c.post('/imports',data=flow.form(),files={'files':('data.csv',b'data')})
            self.assertEqual(res.status_code,409)
            self.assertIn('Balances changed',res.text)

    def test_sheet_plan_validation(self):
        from zamp_ap.sheet_agent import _apply_and_validate
        tab=dict(file='file',tab='tab',rows=[['a','b']],strike=[False])
        entry=dict(file='file',tab='tab',target='Vendors',header_row=1,columns={'vendor_id':0,'legal_name':0})
        for plan in ([],[entry,entry],[entry],[dict(entry,columns={'vendor_id':-1})]):
            with self.assertRaises(ValueError): _apply_and_validate([tab],plan,[],[],'mock')

    def test_rounding_evidence_conflict(self):
        s,r=fixture()
        r['evidence']['gross']['value']='47201'
        r['ocr_rows'].append(dict(page=1,text='Round off: -1.00'))
        rules.refresh(s)
        self.assertEqual(r['status'],'Needs review')
        r['ocr_rows'][-1]['text']='Round off: +1.00'
        rules.refresh(s)
        self.assertEqual(r['status'],'Ready')

    def test_gst_prefixes(self):
        for text,expected in [('CGST 9%: Rs. 3,600.00',('CGST',360000)),
                              ('Add: SGST (9%) Rs.3600',('SGST',360000)),
                              ('Output IGST Rs. 7200',('IGST',720000)),
                              ('Add: Output UTGST 9%: Rs. 3600',('UTGST',360000)),
                              ('Output IGST Rs. -7200',None)]:
            self.assertEqual(rules.parse_gst(text),expected)
        s,r=fixture()
        r['components']=['Add: CGST 9% Rs. 3600','Output SGST 9% Rs. 3600']
        r['ocr_rows']=[dict(text=t,page=1) for t in r['components']]
        rules.refresh(s)
        self.assertEqual(r['status'],'Ready')

    def test_repeated_id_and_separate_tax_column(self):
        rows=[(1,'Invoice no: INV-33',[])]*2
        result=reader.verify(({'invoice':('INV-33',1,'Invoice no: INV-33')},[],[]),rows)
        self.assertTrue(result['evidence']['invoice']['verified'])
        cells=[('Notes',[0,0,.2,.1]),('IGST',[.6,0,.7,.1]),('7200',[.8,0,.9,.1])]
        rows=reader.ocr_lines([(1,'Notes IGST 7200',cells)])
        self.assertEqual(rules.tax_evidence(dict(ocr_rows=rows,components=[],validated_components=[])),720000)
