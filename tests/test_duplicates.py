import io
import unittest
from unittest.mock import patch

from tests import test_flow
from zamp_ap import samples
from zamp_ap.storage import workspace


class DuplicateClaims(unittest.TestCase):
    def setUp(self):
        self.flow = test_flow.Flow()
        self.flow.setUp()
        self.sid = test_flow.uid()
        session = patch('zamp_ap.app.session', return_value=self.sid)
        session.start()
        self.addCleanup(session.stop)

    def upload(self, ref, receipt='R-A', rate=1180):
        pdf = io.BytesIO()
        samples.invoice(pdf, ref, [('PO-A', receipt, 10)], rate=rate)
        response = self.flow.c.post('/uploads', data=self.flow.form(),
                                    files={'files':(ref+'.pdf',pdf.getvalue())})
        self.assertEqual(response.status_code,200)
        return response

    def action(self, page, op, **fields):
        return self.flow.c.post(self.flow.route(page,op), data=self.flow.form(page,**fields))

    def test_renumbered_invoice_cannot_post_twice(self):
        original = self.upload('INV-44-R1')
        result = self.action(original,'approve')
        self.assertIn('Approved by',result.text)
        copy = self.upload('INV-44-R1A')
        self.assertIn('Matching claim',copy.text)
        self.assertIn('INV-44-R1',copy.text)
        self.assertNotIn('id="confirm"',copy.text)
        self.assertEqual(self.action(copy,'approve').status_code,409)
        exported = self.flow.c.get('/erp/json').json()
        self.assertEqual([(r['invoice_id'],r['net_payable']) for r in exported],
                         [('INV-44-R1','11800.00')])
        other = test_flow.field(copy,'other')
        self.assertEqual(self.action(copy,'resolve-duplicate',other=other,reason='  ').status_code,409)
        distinct = self.action(copy,'resolve-duplicate',other=other,reason='Separate service tickets')
        self.assertIn('Ready for approval',distinct.text)
        self.assertIn('Separate service tickets',distinct.text)
        self.assertEqual(len(self.flow.c.get('/erp/json').json()),1)
        exact = self.upload('INV-44-R1')
        self.assertEqual(self.action(exact,'resolve-duplicate',other=other,reason='Test').status_code,409)

    def test_pending_pair_and_new_receipt(self):
        original = self.upload('INV-44-R1')
        copy = self.upload('INV-44-R1A')
        original = self.flow.c.get(original.url)
        for page in (original,copy):
            self.assertIn('Matching claim',page.text)
            self.assertEqual(self.action(page,'approve').status_code,409)
        self.assertEqual(self.flow.c.get('/erp/json').json(),[])
        self.action(copy,'reject',reason='Duplicate')
        original = self.flow.c.get(original.url)
        self.assertIn('Ready for approval',original.text)
        self.action(original,'approve')
        with workspace(self.sid) as (state,_):
            receipts = state['data']['Receipts']
            receipts.append(dict(receipts[0], receipt_id='R-NEW', counted_qty='10'))
        recurring = self.upload('INV-44-R1B','R-NEW')
        self.assertNotIn('Matching claim',recurring.text)
        self.assertIn('Ready for approval',recurring.text)

    def test_renumbered_invoice_one_rupee_difference_blocked(self):
        """A ₹1 higher or lower renumbered copy (still inside price tolerance) must still be caught as a duplicate."""
        original = self.upload('INV-44-R1', rate=1180)
        self.assertIn('Approved by', self.action(original, 'approve').text)
        for ref, rate in [('INV-44-R1-PLUS1', '1180.10'), ('INV-44-R1-MINUS1', '1179.90')]:
            copy = self.upload(ref, rate=rate)
            self.assertIn('Matching claim', copy.text)
            self.assertNotIn('id="confirm"', copy.text)
            self.assertEqual(self.action(copy, 'approve').status_code, 409)
        exported = self.flow.c.get('/erp/json').json()
        self.assertEqual([(r['invoice_id'], r['net_payable']) for r in exported],
                         [('INV-44-R1', '11800.00')])
