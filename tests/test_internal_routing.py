import unittest
from tests.test_reliability import fixture
from zamp_ap import rules, worker


class InternalRouting(unittest.TestCase):
    def test_shortage_refresh(self):
        state, run = fixture()
        receipt = next(h for h in state['data']['Receipts'] if h['receipt_id']=='R-A')
        original = receipt['counted_qty']
        receipt['counted_qty'] = '79'
        rules.refresh(state)
        self.assertEqual(worker.issue(run)[1], 'Receiving')
        self.assertIn('Short by 1',worker.issue(run)[2])
        self.assertEqual(run['followup']['state'],'draft')
        self.assertEqual(run['followup']['to'],'Receiving')
        before = list(run['events'])
        rules.refresh(state)
        self.assertEqual(run['events'],before)
        receipt['counted_qty'] = original
        rules.refresh(state)
        self.assertNotIn('internal_assignment',run)
        self.assertNotIn('followup',run)
        self.assertEqual(run['status'],'Ready')
        self.assertFalse(state['posted'])
        self.assertFalse(state.get('outbox'))

    def test_suspended_and_stale(self):
        state, run = fixture()
        vendor = next(v for v in state['data']['Vendors'] if v['vendor_id']==run['vendor'])
        vendor['status'] = 'suspended'
        rules.refresh(state)
        self.assertEqual(worker.issue(run)[1], 'Procurement')
        self.assertIn('suspended',worker.issue(run)[2])
        run['followup']=dict(state='draft',message='Manual edit')
        state['sync_error']='offline'
        rules.refresh(state)
        self.assertEqual(run['followup']['message'],'Manual edit')
        rules.refresh(state)
        self.assertNotIn('internal_assignment',run)
        self.assertEqual(run['status'],'Needs review')
