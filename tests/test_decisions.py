"""Regression tests for the AP queue and delegated sign-off."""
from pathlib import Path
import os, unittest
from unittest.mock import patch
# Package-qualified imports for the src/zamp_ap and tests/ layout.
from tests import test_flow
from zamp_ap import app, sources
from fastapi.testclient import TestClient
from zamp_ap.storage import workspace

class Decisions(unittest.TestCase):
    def test_default_requires_human_and_single_account_route(self):
        # Import worker from zamp_ap so policy checks match the packaged app.
        from zamp_ap import worker
        stale={'policy':{'strict':False,'finance':100000}}
        self.assertTrue(worker.policy(stale)['strict'])
        # Single AP account approves any Ready invoice without needing AP_APPROVAL_LIMIT_INR or a manager token.
        self.assertEqual(app.approval_route({'status':'Ready'},True,stale),'AP executive')
        client=TestClient(app.app)
        csrf=test_flow.field(client.get('/'),'csrf')
        result=client.post('/policy',data=dict(csrf=csrf,key=app.uid(),toggle='1'))
        self.assertEqual(result.status_code,403)

    def test_single_operator_approves_any_ready_invoice(self):
        sid=app.uid()
        config=dict(AP_ACCESS_TOKEN='a'*32,
                    PROCUREMENT_XLSX=str(Path('samples/procurement.xlsx').resolve()),PROCUREMENT_SQL='')
        def login(token):
            client=TestClient(app.app)
            csrf=test_flow.field(client.get('/'),'csrf')
            signed=client.post('/operator',data=dict(csrf=csrf,key=app.uid(),token=token))
            self.assertEqual(signed.status_code,200)
            return client,test_flow.field(signed,'csrf')
        with patch.dict(os.environ,config),patch.object(sources,'CENTRAL',sid),patch.object(app,'central_enabled',return_value=True):
            ap,csrf=login(config['AP_ACCESS_TOKEN'])
            ap.post('/uploads',data=dict(csrf=csrf,key=app.uid()),
                    files={'files':('bill.pdf',Path('samples/INV-42.pdf').read_bytes())})
            with workspace(sid) as (s,_):
                self.assertFalse(s['posted'])
                r=next(iter(s['runs'].values()))
                url='/claims/'+r['id']+'/approve'
                evidence=app.stamp(r)
            # Single AP account sees direct queue approval and posts cleanly without switching roles.
            self.assertIn('data-confirm',ap.get('/').text)
            data=dict(csrf=csrf,key=app.uid(),stamp=evidence,origin='queue')
            for _ in range(2):
                self.assertEqual(ap.post(url,data=data).url.path,'/')
            with workspace(sid) as (s,_):
                self.assertEqual(len(s['posted']),2)
                self.assertFalse(s['runs'][r['id']]['decision']['automatic'])

    def test_pending_clarification(self):
        c=TestClient(app.app)
        csrf=test_flow.field(c.get('/'),'csrf')
        original=c.post('/sample-mail',data=dict(csrf=csrf,key=app.uid()))
        url='/claims/'+original.url.path.split('/')[-1]
        waiting=c.post(url+'/clarify',data=dict(csrf=csrf,key=app.uid(),stamp=test_flow.field(original,'stamp')))
        self.assertIn('Waiting for supplier',waiting.text)
        self.assertNotIn('Rejected by',waiting.text)
        revised=c.post(url+'/sample-mail',data=dict(csrf=csrf,key=app.uid(),stamp=test_flow.field(waiting,'stamp')))
        self.assertIn('INV-44-R1',revised.text)
        self.assertIn('Ready for approval',revised.text)
        self.assertIn('Superseded',c.get(original.url).text)

