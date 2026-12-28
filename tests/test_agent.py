import io,unittest
from unittest.mock import patch,Mock
from tests import test_flow
from zamp_ap import app,agent,samples
from zamp_ap.storage import workspace

class Cases(unittest.TestCase):
    def setUp(self):
        self.flow=test_flow.Flow()
        self.flow.setUp()
        self.sid=app.uid()
        session=patch('zamp_ap.app.session',return_value=self.sid)
        session.start()
        self.addCleanup(session.stop)

    def upload(self,q):
        buf=io.BytesIO()
        samples.invoice(buf,'INV-900',[('','',q)])
        page=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('test.pdf',buf.getvalue())})
        with workspace(self.sid) as (s,_):
            self.r=next(iter(s['runs'].values()))
        self.assertIn('case',self.r,str(self.r.get('components')))
        return page

    def accept(self,page):
        return self.flow.c.post(self.flow.route(page,'accept-link'),data=self.flow.form(page,reason='Delivery reviewed'))

    def test_unique(self):
        page=self.upload(25)
        self.assertEqual(self.r['case']['proposal']['po'],'PO-A')
        self.assertIn('Ready for approval',self.accept(page).text)
        with workspace(self.sid) as (s,_):
            r=s['runs'][self.r['id']]
            self.assertEqual(r['links']['1']['receipt'],'R-A')
            self.assertFalse(r['evidence']['1.po']['value'])
            self.assertFalse(s['posted'])

    def test_ambiguous(self):
        page=self.upload(10)
        self.assertNotIn('proposal',self.r['case'])
        self.assertEqual(self.r['case']['target'],'Procurement')
        self.assertIn('2 matches',self.r['case']['draft'])
        self.assertEqual(self.accept(page).status_code,409)

    def test_stale(self):
        page=self.upload(25)
        with workspace(self.sid) as (s,_):
            s['data']['Receipts'][0]['counted_qty']='60'
        self.assertIn('evidence changed',self.accept(page).text)
        with workspace(self.sid) as (s,_):
            self.assertNotIn('links',s['runs'][self.r['id']])

    def test_tool_allowlist(self):
        response=Mock()
        response.json.return_value={'candidates':[{'content':{'parts':[{'functionCall':{'name':'approve','args':{}}}]}}]}
        with patch.dict('os.environ',GEMINI_API_KEY='fake'),patch('zamp_ap.agent.httpx.post',return_value=response):
            with self.assertRaises(ValueError): agent.choose(['search_pos'],[],10**12)

    def test_demo_and_interventions(self):
        page=self.flow.c.post('/example-link',data=self.flow.form(qty='25'))
        self.assertIn('Confirm PO-A / R-A and recheck',page.text)
        ready=self.accept(page)
        self.assertIn('Ready for approval',ready.text)
        approved=self.flow.c.post(self.flow.route(ready,'approve'),data=self.flow.form(ready))
        self.assertIn('Approved by',approved.text)
        with workspace(self.sid) as (s,_):
            self.assertEqual([x['action'] for x in s['interventions']],['accept-link','approve'])
            self.assertEqual(len(s['posted']),1)

    def test_supplier_response(self):
        page=self.flow.upload(44)
        self.assertIn('2,360.00 too much',page.text)
        self.assertIn('2,000.00 extra before GST',page.text)
        self.assertEqual(page.text.count('id="vendor-draft"'),1)
        for action,data,expected in [('draft',dict(to='Supplier',message='Please correct'),'Draft saved'),
                                     ('dispatch',dict(to='Supplier',confirmed='yes',message='Please correct'),'Waiting for Supplier'),
                                     ('responded',dict(reason='Rate confirmed'),'Responded'),
                                     ('resume',{},'Follow-up resolved')]:
            page=self.flow.c.post(self.flow.route(page,action),data=self.flow.form(page,**data))
            self.assertIn(expected,page.text)
        with workspace(self.sid) as (s,_):
            self.assertFalse(s['posted'])
            self.assertEqual(next(iter(s['runs'].values()))['status'],'Needs review')

    def test_limits_and_health(self):
        self.assertEqual(self.flow.c.get('/healthz').json(),{'status':'ok'})
        response=self.flow.c.post('/uploads',data=self.flow.form(),files={'files':('big.pdf',b'%PDF-'+bytes(8000000))})
        self.assertEqual(response.status_code,409)
        self.assertEqual(self.flow.c.post('/uploads',content=bytes(12000001)).status_code,413)

    def test_model_selection_no_payment_tools(self):
        self.upload(25)
        with patch('zamp_ap.agent.choose',side_effect=['search_pos','resolve_vendor','stop']):
            case=agent.investigate(self.r,'snapshot',[],b'',('Review','AP','Verify order'),True)
        self.assertEqual(case['steps'][0]['tool'],'search_pos')
        self.assertLessEqual(len(case['steps']),6)
        self.assertEqual(case['proposal']['po'],'PO-A')
        with patch('zamp_ap.agent.choose',side_effect=['search_pos',TimeoutError()]):
            failed=agent.investigate(self.r,'snapshot',[],b'',('Review','AP','Verify order'),True)
        self.assertEqual(len(failed['steps']),1)
        self.assertNotIn('proposal',failed)
        self.assertEqual(failed['state'],'needs human')

    def test_results_control_tool_paths(self):
        def decide(options,signals,deadline):
            self.assertIn('stop',options)
            if 'qualified_matches' not in signals: return 'search_pos'
            if signals['qualified_matches']==1 or signals.get('draft_created'): return 'stop'
            return 'draft_message'
        for q,path in [(25,['search_pos']),(10,['search_pos','draft_message'])]:
            self.sid=app.uid()
            with patch('zamp_ap.app.session',return_value=self.sid):
                self.upload(q)
            with patch('zamp_ap.agent.choose',side_effect=decide) as chooser:
                case=agent.investigate(self.r,'snapshot',[],b'',('Review','AP','Verify order'),True)
            self.assertEqual([x['tool'] for x in case['steps']],path)
            self.assertEqual(chooser.call_count,len(path)+1)
            self.assertEqual('proposal' in case,q==25)
            self.assertEqual('draft' in case,q==10)

    def test_price_proof_with_contention(self):
        self.flow.upload(43)
        page=self.flow.upload(44)
        self.assertIn('billed ₹1,200.00',page.text)
        self.assertIn('Before GST, the supplier billed ₹1,200.00 per unit instead of the agreed ₹1,000.00',page.text)
        self.assertIn('Review correction request',page.text)
        self.assertIn('2,360.00 overcharge including GST · Claims exceed available balance',self.flow.c.get('/').text)

    def test_condensed_review(self):
        for page,action in [(self.flow.upload(44),'Review correction request'),
                            (self.flow.c.post('/example-link',data=self.flow.form(qty='25')),'Review match with PO-A')]:
            panel=page.text.split('<section class="card review-choice">')[1].split('<details id="more"')[0]
            self.assertIn(action,panel)
            self.assertIn('class="quiet-reject"',panel)
            self.assertIn('<details id="more" class="review-details"><summary>Details</summary>',page.text)
            self.assertNotRegex(panel.lower(),r'finding|variance|offline rules|gross')

    def test_waiting_inbox(self):
        page=self.flow.upload(44)
        for op,fields in [('draft',dict(to='Supplier',message='Check <rate>')),
                          ('dispatch',dict(to='Supplier',message='Check <rate>',confirmed='yes')),
                          ('responded',dict(reason='Corrected rate'))]:
            page=self.flow.c.post(self.flow.route(page,op),data=self.flow.form(page,**fields))
            self.assertEqual(page.status_code,200)
            table=self.flow.c.get('/?filter=Waiting').text.split('id="waiting-list"')[1].split('</table>')[0]
            self.assertEqual('waiting-row' in table,op=='dispatch')
            if op=='dispatch':
                for label in ('INV-44','Supplier','Check &lt;rate&gt;','Sent externally','Check for reply','datetime='):
                    self.assertIn(label,table)

    def test_waiting_chase_and_assignment(self):
        from datetime import datetime,timezone
        now=datetime(2026,12,28,tzinfo=timezone.utc)
        request=app.worker.waiting_item(dict(requested='2026-12-26T12:00:00Z'),'AP',now)
        self.assertEqual(request['action'],'Follow up now')
        self.assertEqual(request['when_ist'],'26 Dec 2026, 05:30 PM IST')
        self.assertEqual(request['due_ist'],'27 Dec 2026, 05:30 PM IST')
        assigned=app.worker.waiting_item(dict(followup=dict(state='draft',message='unsent')),'Finance Approver',now)
        self.assertEqual(assigned['channel'],'Assigned')
        self.assertFalse(assigned['when'])
        self.assertEqual(assigned['message'],'No message sent')
