import unittest

from zamp_ap.orders import overview
from zamp_ap.procurement import balances, seeded


class Orders(unittest.TestCase):
    def setUp(self):
        self.data = seeded()
        self.p = self.data['PO_Lines'][0]
        self.first = (self.p['po_id'], self.p['line_id'])

    def line(self, posted=(), runs=()):
        items = overview(self.data, posted, runs, balances(self.data, posted)[0])
        return next(item for item in items if item['order'] is self.p)

    def test_arrivals_do_not_consume_approval_capacity(self):
        line = self.line()
        self.assertEqual(line['left'], 20)
        self.assertEqual(line['balance'][0], 50)
        self.assertEqual(line['billed'], 5900000)
        self.assertIsNone(line['links'][0]['rid'])

    def test_multiple_receipts_on_same_line(self):
        self.data['Receipts'].append(dict(self.data['Receipts'][0], receipt_id='delivery2', counted_qty='20'))
        self.assertEqual(self.line()['left'], 0)
        self.assertEqual(self.line()['balance'][0], 50)

    def test_pending_approved_and_rejected_are_distinct(self):
        alloc = dict(self.data['Prior_Approvals'][0], invoice_number='new', claim_id='new',
                     qty='2', gross='2360')
        run = dict(id='run-id', claim='new', alloc=[alloc], status='Needs review')
        pending = self.line(runs=[run])
        self.assertTrue(pending['check'])
        self.assertEqual(pending['pending'], 236000)
        self.assertEqual(pending['balance'], self.line()['balance'])
        self.assertEqual(pending['issue']['rid'], run['id'])
        self.assertEqual(self.line(runs=[dict(run, status='Rejected')])['pending'], 0)
        approved = self.line([alloc], [dict(run, status='Approved')])
        self.assertEqual(approved['balance'][0], 48)
        self.assertEqual(approved['left'], 20)
        self.assertEqual(approved['billed'], 6136000)
        self.assertEqual(approved['pending'], 0)
        self.assertEqual(approved['links'][-1]['rid'], run['id'])

    def test_multiple_lines_same_order_stay_separate(self):
        self.data['PO_Lines'].append(dict(self.p, line_id='extra'))
        items = overview(self.data, [], [], balances(self.data, [])[0])
        extra = next(item for item in items if item['order']['line_id']=='extra')
        self.assertEqual(extra['links'], [])
        self.assertEqual(extra['status'], 'No receipt')
        self.assertEqual(extra['received'], 0)
