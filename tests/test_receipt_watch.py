import io
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from fastapi import BackgroundTasks, HTTPException, Request
from starlette.datastructures import FormData, UploadFile
from tests.test_integrations import book
from scripts.eval_ap import document, golden
from zamp_ap import app, worker


class ReceiptWatch(unittest.TestCase):
    def setUp(self):
        self.sid = app.uid()
        self.session = dict(space=self.sid, csrf=app.uid())
        case = next(c for c in golden() if c['name']=='Partial A x 31')
        with app.workspace(self.sid) as (state, query):
            self.rid = app.intake.create(self.sid, state, query, 'partial.pdf', document(case))
        app.process(self.sid, self.rid, 1)

    def request(self, path='/'):
        return Request(dict(type='http', method='GET', path=path, scheme='http',
                            headers=[], query_string=b'', session=self.session))

    def post(self, action, **fields):
        rid = '' if action=='imports' else self.rid
        if rid:
            with app.workspace(self.sid) as (state, _):
                fields['stamp'] = app.stamp(state['runs'][rid])
        form = FormData(dict(csrf=self.session['csrf'], key=app.uid(), **fields))
        return app.change(action, self.request(), BackgroundTasks(), rid, form)

    def upload(self, quantity):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'procurement.xlsx'
            book(path, received=quantity)
            self.post('imports', files=UploadFile(io.BytesIO(path.read_bytes()), filename=path.name))

    def check_queue(self, bucket):
        with app.workspace(self.sid) as (state, _):
            run = state['runs'][self.rid]
            self.assertEqual(worker.route(state,run,'AP')['bucket'], bucket)
            self.assertFalse(state['posted'])
            self.assertFalse(run.get('requested'))
            return run

    def test_receipt_import(self):
        self.check_queue('Exceptions')
        page = app.view(self.request('/runs/'+self.rid), self.rid).body
        self.assertIn(b'Monitor receipt for 24 hours', page)
        self.assertIn(b'INV-39 previously claimed 50', page)
        self.assertIn(b'1,000.00 before GST', page)
        self.assertIn(b'No other receipt was found', page)
        self.assertIn('Short by 1 EA', self.check_queue('Exceptions')['followup']['message'])
        self.post('monitor-receipt')
        self.check_queue('Waiting')
        self.assertIn(b'Monitoring receipt', app.view(self.request()).body)
        with self.assertRaises(HTTPException):
            self.post('approve')
        self.upload(80)
        self.check_queue('Waiting')
        self.upload(81)
        run = self.check_queue('Ready')
        self.assertNotIn('receipt_watch', run)
        self.assertEqual(run['receipt_resolution']['previous'], '30')
        self.assertEqual(run['receipt_resolution']['available'], '31')
        page = app.view(self.request('/runs/'+self.rid), self.rid).body
        self.assertIn(b'up from 30', page)
        self.assertIn(b'No duplicate claim found', page)
        self.assertIn(b'It does not send payment', page)
        self.assertIn('Receipt confirmed', str(run['events']))
        self.assertIn(b'Review &amp; approve', app.view(self.request()).body)

    def test_followup_due(self):
        self.post('monitor-receipt')
        with app.workspace(self.sid) as (state, _):
            run = state['runs'][self.rid]
            run['receipt_watch']['next_check'] = (datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat()
            app.refresh(state)
        self.assertNotIn('receipt_watch', self.check_queue('Exceptions'))
