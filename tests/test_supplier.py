import os
import unittest
from email.message import EmailMessage
from unittest.mock import patch,Mock
from pathlib import Path
from tests.test_reliability import fixture
from zamp_ap import supplier,app,intake
from zamp_ap.storage import workspace


class Supplier(unittest.TestCase):
    def test_request_reply(self):
        sid=app.uid()
        data,r=fixture()
        r['checks'].append(dict(name='Reading date',ok=False))
        r['status']='Needs review'
        r['competition']={'a':1}
        self.assertIsNone(supplier.prepare(data,r))
        r['competition']={}
        with workspace(sid) as (s,q):
            s.update(data)
            s['gmail']={'email':'ap@example.org'}
            with patch.dict(os.environ,AP_AUTO_SEND='1',AP_TESTING='0',DEMO_VENDOR_EMAIL='vendor@example.org',
                            AP_FROM_EMAIL='sender@example.org',GMAIL_ADDRESS='ap@example.org',RESEND_API_KEY='fake'), \
                    patch.object(supplier.httpx,'post',return_value=Mock(is_success=True,json=lambda:{'id':'sent'})) as send:
                job=supplier.reserve(s,r)
                self.assertTrue(supplier.deliver(job))
                self.assertEqual(send.call_args.kwargs['json']['to'],['vendor@example.org'])
                self.assertIsNone(supplier.reserve(s,r))
            self.assertTrue(job['next_check'])
            job['state']='dispatched'
            msg=EmailMessage()
            msg['From']='vendor@example.org'
            msg['In-Reply-To']='<request@example.org>'
            msg['Subject']=send.call_args.kwargs['json']['subject']
            msg.set_content('Attached')
            msg.add_attachment(Path('samples/INV-42.pdf').read_bytes(),maintype='application',subtype='pdf',filename='copy.pdf')
            msg.replace_header('From','different@example.org')
            wrong,=intake.ingest(sid,s,q,msg.as_bytes(),'wrong','newthread')
            self.assertTrue(s['runs'][wrong]['link_hold'])
            self.assertFalse(s['runs'][wrong]['parent'])
            msg.replace_header('From','vendor@example.org')
            rid,=intake.ingest(sid,s,q,msg.as_bytes(),'reply','newthread')
            self.assertEqual(s['runs'][rid]['parent'],r['id'])
            self.assertEqual(intake.ingest(sid,s,q,msg.as_bytes(),'reply','newthread'),[])
        app.process(sid,rid,1)
        with workspace(sid) as (s,_):
            self.assertEqual(s['runs'][rid]['status'],'Ready')
            self.assertFalse(s['posted'])
