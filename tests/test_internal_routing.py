import unittest
from unittest.mock import patch
from scripts.eval_rules import base_state, make_run
from tests.test_reliability import fixture
from zamp_ap import agent, rules, supplier, worker


class InternalRouting(unittest.TestCase):
    def test_verified_discrepancies_precede_unrelated_readings(self):
        for config, fields, action, target, evidence in (
            ({}, dict(rate='1200'), 'Verify rate', 'Supplier', '₹2,000.00'),
            (dict(received='9'), {}, 'Ask receiving', 'Receiving', 'Short by 1 EA'),
            (dict(extra_po=True), dict(po='',grn=''), 'Confirm order', 'Procurement', '2 matches'),
        ):
            with self.subTest(action=action):
                state=base_state(**config)
                run=make_run(unverify=('date',), **fields)
                run['evidence']['date']['box']=[0.1,0.1,0.3,0.13]
                state['runs'][run['id']]=run
                rules.refresh(state)
                issue=worker.issue(run)
                self.assertEqual(issue[:2],(action,target))
                self.assertIn(evidence,issue[2])
                self.assertEqual(run['status'],'Needs review')
                self.assertFalse(worker.eligible(state,run))
                self.assertIsNone(supplier.prepare(state,run))
                self.assertFalse(state['posted'])
                with patch.object(agent,'reread',side_effect=TimeoutError) as reread:
                    case=agent.investigate(run,'snapshot',[],b'',issue)
                if target!='Receiving':
                    reread.assert_called_once()
                self.assertEqual(case['target'],target)
                self.assertNotIn('Investigation incomplete',case['reason'])
                self.assertIn('draft',case)

    def test_hold_business_routing_on_missing_trust(self):
        for flag in ('identity','buyer','invoice','1.po','single_reader'):
            with self.subTest(flag=flag):
                state=base_state()
                run=make_run(rate='1200',unverify=(flag,),single_reader=flag=='single_reader')
                state['runs'][run['id']]=run
                rules.refresh(state)
                self.assertEqual(worker.issue(run)[:2],('Verify reading','AP'))
                self.assertNotIn('internal_assignment',run)
                self.assertIsNone(supplier.prepare(state,run))

    def test_open_orders_are_not_claimed_to_fit_an_unverified_quantity(self):
        state=base_state(extra_po=True)
        run=make_run(po='',grn='',unverify=('1.qty',))
        state['runs'][run['id']]=run
        rules.refresh(state)
        issue=worker.issue(run)
        self.assertEqual(issue[:2],('Confirm order','Procurement'))
        self.assertIn('PO-A/R-A, PO-A2/R-A2',issue[2])
        self.assertIn('verify the printed quantity',issue[2])
        self.assertNotIn('proposal',agent.investigate(run,'snapshot',[],b'',issue))
        self.assertEqual(run['status'],'Needs review')
        self.assertFalse(run['alloc'])
        self.assertFalse(run['evidence']['1.qty']['verified'])
        run['evidence']['1.code']['verified']=False
        rules.refresh(state)
        self.assertEqual(worker.issue(run)[1],'AP')
        self.assertNotIn('followup',run)

    def test_partial_receipt_routes_only_order_facts_when_invoice_unit_is_uncertain(self):
        state=base_state(ordered='10',received='7')
        data=state['data']
        data['PO_Lines'].append(dict(data['PO_Lines'][0],line_id='2',item_code='AX',description='Axle'))
        data['Receipts'].append(dict(data['Receipts'][0],line_id='2',receipt_line_id='2',counted_qty='10'))
        extra=dict(code='AX',desc='Axle',unit='EA',qty=1,rate=1000,tax=rules.D(18),basis='excl',po='PO-A',grn='R-A')
        run=make_run(po='',grn='',unverify=('1.unit',),extra_lines=[extra])
        state['runs'][run['id']]=run
        rules.refresh(state)
        issue=worker.issue(run)
        self.assertEqual(issue[:2],('Ask receiving','Receiving'))
        self.assertIn('Short by 3 EA against the order',issue[2])
        self.assertIn('verify the printed unit',issue[2])
        self.assertEqual(run['status'],'Needs review')
        self.assertEqual([a['line_id'] for a in run['alloc']],['2'])
        self.assertFalse(run['evidence']['1.unit']['verified'])
        self.assertIsNone(supplier.prepare(state,run))
        data['Receipts'].append(dict(data['Receipts'][0],receipt_id='R-C',counted_qty='3'))
        rules.refresh(state)
        self.assertEqual(worker.issue(run)[1],'AP')
        self.assertNotIn('followup',run)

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
