import os
import re
import unittest
from unittest.mock import patch

from tests import test_flow
from zamp_ap import demo_history, worker
from zamp_ap.storage import workspace


class DemoHistory(unittest.TestCase):
    def test_decisions_and_cached_reading_isolation(self):
        with patch('zamp_ap.reader.model') as model, patch('zamp_ap.agent.choose') as choose:
            with workspace(test_flow.uid()) as (state, query):
                self.assertFalse(demo_history.install('central-ap', state, query))
            for _ in range(2):
                sid = test_flow.uid()
                with workspace(sid) as (state, query):
                    self.assertTrue(demo_history.install(sid, state, query))
                    self.assertFalse(demo_history.install(sid, state, query))
                    self.assertTrue(state['policy']['strict'])
                    runs = {r['evidence']['invoice']['value']: r for r in state['runs'].values()}
                    self.assertEqual(len(runs), 5)
                    self.assertEqual(runs['INV-44']['status'], 'Rejected')
                    self.assertIn('20%', runs['INV-44']['decision']['reason'])
                    corrected = runs['INV-44-R1']
                    self.assertEqual(corrected['parent'], runs['INV-44']['id'])
                    self.assertEqual(corrected['status'], 'Approved')
                    self.assertEqual(runs['INV-57']['due_paise'], 780000)
                    self.assertEqual(len(state['posted']), 2)
                    self.assertEqual(len(state['applied']), 1)
                    self.assertEqual(runs['INV-44-R1A']['status'], 'Needs review')
                    self.assertTrue(runs['INV-44-R1A']['duplicate_matches'])
                    self.assertEqual(worker.route(state, runs['INV-53'], 'AP')['bucket'], 'Waiting')
                    self.assertEqual(state['outbox'][0]['channel'], 'Demo outbox')
                    corrected['evidence']['invoice']['value'] = 'changed in this session'
            model.assert_not_called()
            choose.assert_not_called()

    @patch.dict(os.environ, {'AP_DEMO_HISTORY': '1'})
    def test_new_visitor_and_reset(self):
        first = test_flow.TestClient(test_flow.app)
        home = first.get('/')
        def run_ids(page):
            self.assertEqual(page.status_code, 200)
            ids = set(re.findall(r'class="run" data-id="([^"]+)"', page.text))
            self.assertEqual(len(ids), 5)
            return ids
        self.assertIn('href="/static/demo.mp4"',home.text)
        video = first.get('/static/demo.mp4', headers={'Range':'bytes=0-31'})
        self.assertEqual(video.status_code,206)
        self.assertIn(b'ftyp',video.content)
        ids = run_ids(home)
        self.assertEqual(ids, run_ids(first.get('/')))
        for rid in ids:
            page = first.get('/runs/'+rid)
            self.assertEqual(page.status_code, 200)
            self.assertIn('id="pipeline"', page.text)
            self.assertIn('Timeline', page.text)
            self.assertTrue(first.get('/runs/'+rid+'/source').content.startswith(b'%PDF-'))
        other = test_flow.TestClient(test_flow.app)
        self.assertTrue(ids.isdisjoint(run_ids(other.get('/'))))
        self.assertEqual(other.get('/runs/'+rid).status_code, 404)
        blank = first.post('/blank-demo', data=dict(csrf=test_flow.field(home, 'csrf'),key=test_flow.uid()))
        self.assertNotIn('class="run" data-id=', blank.text)
        restored = first.post('/reset', data=dict(csrf=test_flow.field(blank, 'csrf'),key=test_flow.uid()))
        self.assertTrue(ids.isdisjoint(run_ids(restored)))
        self.assertEqual(len(first.get('/erp/json').json()), 2)
