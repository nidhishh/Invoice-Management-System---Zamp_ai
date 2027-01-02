import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from jinja2 import Environment, FileSystemLoader
from zamp_ap.paths import TEMPLATES_DIR

from tests import test_flow  # isolated database and offline settings
from scripts.eval_ap import document, golden
from zamp_ap import app, rules


class VarianceProof(unittest.TestCase):
    def test_windows_and_supplier(self):
        now = datetime.now(timezone.utc)
        rows = [dict(claim_id=i, vendor_id='A', approved_at=(now-timedelta(days=i)).isoformat(),
                     positive_variance='100') for i in range(1, 6)]
        rows += [dict(rows[0]), dict(rows[0], vendor_id='B'), dict(rows[0], claim_id=99,
                 approved_at=(now-timedelta(days=31)).isoformat())]
        proof = []
        self.assertEqual(rules.history(rows, 'A', 0, now, evidence=proof), (4, 60000))
        self.assertEqual(len(proof), 5)
        self.assertEqual(proof[0]['excess'], rules.cash(20000))
        self.assertFalse(proof[-1]['last_five'])

    def test_hold_and_clear(self):
        sid = app.uid()
        case = next(c for c in golden() if c['name'] == 'Rate 1203.6')
        with app.workspace(sid) as (state, query):
            rid = app.intake.create(sid, state, query, 'price.pdf', document(case))
        app.process(sid, rid, 1)
        with app.workspace(sid) as (state, _):
            r = state['runs'][rid]
            now = datetime.now(timezone.utc)
            self.assertEqual(r['status'], 'Ready')
            previous = [dict(claim_id=str(i), invoice_number='OLD-'+str(i),
                             vendor_id=r['vendor'], approved_at=now.isoformat(),
                             positive_variance='100', rejected=True) for i in range(2)]
            with patch.object(rules, 'rejected_history', return_value=previous):
                rules.review(state, r, now)
            self.assertEqual(r['status'], 'Needs review')
            proof = r['variance_proof']
            self.assertEqual(proof['count'], 3)
            self.assertFalse(proof['amount_hit'])
            self.assertEqual(proof['rows'][0]['status'], 'Rejected')
            template = Environment(loader=FileSystemLoader(TEMPLATES_DIR), autoescape=True)
            html = template.get_template('variance_proof.html').render(r=r, title='Current')
            self.assertIn('3 of the latest 4', html)
            self.assertIn('OLD-1', html)
            self.assertIn('Rejected', html)
            self.assertNotIn('Review starts at ₹5,000', html)
            rules.review(state, r, now)
            self.assertNotIn('variance_proof', r)
            self.assertEqual(r['status'], 'Ready')
