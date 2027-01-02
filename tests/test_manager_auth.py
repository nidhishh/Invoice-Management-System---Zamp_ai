"""Tests for zero-token role-picker /auth page and AP Executive <-> Finance Manager Maker-Checker flow."""
import io
import unittest
from unittest.mock import patch

from tests import test_flow  # isolated DB and offline settings
from zamp_ap import app, samples
from zamp_ap.storage import workspace


class ManagerAuthTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_flow.Flow()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)
        self.sid = app.uid()
        patcher = patch('zamp_ap.app.session', return_value=self.sid)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _upload_invoice(self, ref, qty, po='PO-A', grn='R-A'):
        buf = io.BytesIO()
        samples.invoice(buf, ref, [(po, grn, qty)])
        page = self.flow.c.post('/uploads', data=self.flow.form(), files={'files': (f'{ref}.pdf', buf.getvalue())})
        return page, page.url.path.split('/')[-1]

    def _switch_role(self, target_role, next_url='/'):
        auth = self.flow.c.get('/auth?next=' + next_url)
        self.assertEqual(auth.status_code, 200)
        return self.flow.c.post(
            '/auth-login',
            data=dict(csrf=test_flow.field(auth, 'csrf'), key=app.uid(), role=target_role, next=next_url),
            follow_redirects=False,
        )

    def test_auth_page_has_both_roles_and_no_password_or_token_input(self):
        res = self.flow.c.get('/auth')
        self.assertEqual(res.status_code, 200)
        self.assertIn('AP Executive', res.text)
        self.assertIn('Finance Manager', res.text)
        self.assertNotIn('type="password"', res.text)
        self.assertNotIn('name="token"', res.text)

        # Open-redirect guard: external next= must fall back safely to '/'.
        evil = self.flow.c.post(
            '/auth-login',
            data=dict(csrf=test_flow.field(res, 'csrf'), key=app.uid(), role='Finance Manager', next='https://evil.example/phish'),
            follow_redirects=False,
        )
        self.assertEqual(evil.status_code, 303)
        self.assertEqual(evil.headers['location'], '/')

    def test_maker_checker_blocks_ap_above_cap_and_allows_manager(self):
        # Expand PO-A / R-A capacity so a 100-unit bill (₹1,18,000 > ₹1,00,000 default AP cap) passes Ready.
        with workspace(self.sid) as (s, _):
            s['data']['PO_Lines'][0].update(ordered_qty='200', gross_limit=236000)
            s['data']['Receipts'][0].update(counted_qty='200')
        _, rid = self._upload_invoice('INV-BIG', 100, po='PO-A', grn='R-A')

        # As AP Executive: sees Requires Finance Manager approval + Switch link; server-side POST /approve blocked (409).
        ap_page = self.flow.c.get(f'/runs/{rid}')
        self.assertIn('Requires Finance Manager approval', ap_page.text)
        self.assertIn('Switch to Finance Manager', ap_page.text)
        with workspace(self.sid) as (s, _):
            cur_stamp = app.stamp(s['runs'][rid])
        denied = self.flow.c.post(
            f'/claims/{rid}/approve',
            data=dict(csrf=self.flow.form(ap_page)['csrf'], key='ap-try-big', stamp=cur_stamp),
        )
        self.assertEqual(denied.status_code, 409)

        # Switch to Finance Manager via 1-click /auth-login -> redirects back to the invoice and approves cleanly.
        sw = self._switch_role('Finance Manager', f'/runs/{rid}')
        self.assertEqual(sw.status_code, 303)
        self.assertEqual(sw.headers['location'], f'/runs/{rid}')
        mgr_page = self.flow.c.get(f'/runs/{rid}')
        self.assertIn('data-open="approve"', mgr_page.text)
        ok = self.flow.c.post(
            f'/claims/{rid}/approve',
            data=dict(csrf=self.flow.form(mgr_page)['csrf'], key='mgr-ok-big', stamp=cur_stamp),
        )
        self.assertEqual(ok.status_code, 200)
        with workspace(self.sid) as (s, _):
            r = s['runs'][rid]
            self.assertEqual(r['status'], 'Approved')
            self.assertTrue(r['decision']['actor'].startswith('Finance Manager'))

    def test_manager_can_update_ap_limit_and_ap_can_escalate_exception(self):
        # Upload a held invoice (short receipt: 100 units on PO-B which only has 20).
        page, rid = self._upload_invoice('INV-ESC', 100, po='PO-B', grn='R-B')
        esc = self.flow.c.post(
            f'/claims/{rid}/escalate-manager',
            data=self.flow.form(page, reason='Urgent vendor request'),
        )
        self.assertEqual(esc.status_code, 200)
        with workspace(self.sid) as (s, _):
            self.assertEqual(s['runs'][rid]['manager_escalated']['reason'], 'Urgent vendor request')

        # AP cannot change the AP approval limit (403).
        dash = self.flow.c.get('/')
        ap_cap = self.flow.c.post('/policy', data=dict(csrf=test_flow.field(dash, 'csrf'), key=app.uid(), finance='50000'))
        self.assertEqual(ap_cap.status_code, 403)

        # Finance Manager sees the escalated invoice in the dedicated console and updates the AP approval limit cleanly.
        self._switch_role('Finance Manager', '/')
        mgr_dash = self.flow.c.get('/')
        self.assertIn('INV-ESC', mgr_dash.text)
        self.assertIn('Escalated', mgr_dash.text)
        set_cap = self.flow.c.post('/policy', data=dict(csrf=test_flow.field(mgr_dash, 'csrf'), key=app.uid(), finance='50000'))
        self.assertEqual(set_cap.status_code, 200)
        with workspace(self.sid) as (s, _):
            self.assertEqual(s['policy']['finance'], 50000)

    def test_manager_gets_dedicated_console_and_can_return_escalation_to_ap(self):
        # AP Executive sees the operational desk with PDF upload dropzone, NOT the Manager console.
        ap_dash = self.flow.c.get('/')
        self.assertIn('Drop invoice PDFs here', ap_dash.text)
        self.assertNotIn('Approval &amp; Risk Console', ap_dash.text)

        # Upload and escalate an exception from AP to Finance Manager.
        page, rid = self._upload_invoice('INV-RET', 100, po='PO-B', grn='R-B')
        self.flow.c.post(
            f'/claims/{rid}/escalate-manager',
            data=self.flow.form(page, reason='Need controller call'),
        )

        # AP cannot invoke return-to-ap (403 server-side).
        with workspace(self.sid) as (s, _):
            cur_stamp = app.stamp(s['runs'][rid])
        ap_ret = self.flow.c.post(
            f'/claims/{rid}/return-to-ap',
            data=dict(csrf=self.flow.form(page)['csrf'], key=app.uid(), stamp=cur_stamp, reason='Nope'),
        )
        self.assertEqual(ap_ret.status_code, 403)

        # Switch to Finance Manager: dedicated console renders without AP upload dropzone.
        self._switch_role('Finance Manager', '/')
        mgr_dash = self.flow.c.get('/')
        self.assertIn('Approval &amp; Risk Console', mgr_dash.text)
        self.assertIn('Needs Your Sign-off', mgr_dash.text)
        self.assertIn('Vendor Exposure &amp; Risk Watch', mgr_dash.text)
        self.assertIn('Update limit', mgr_dash.text)
        self.assertNotIn('Drop invoice PDFs here', mgr_dash.text)
        # Only the global left navigation sidebar should use <aside> (avoid fixed-sidebar CSS collision).
        self.assertEqual(mgr_dash.text.count('<aside'), 1)

        # Manager returns the escalated bill back to AP with guidance note.
        ret = self.flow.c.post(
            f'/claims/{rid}/return-to-ap',
            data=dict(
                csrf=test_flow.field(mgr_dash, 'csrf'),
                key=app.uid(),
                stamp=cur_stamp,
                origin='manager',
                reason='Ask warehouse for signed GRN copy',
            ),
        )
        self.assertEqual(ret.status_code, 200)
        with workspace(self.sid) as (s, _):
            r = s['runs'][rid]
            self.assertNotIn('manager_escalated', r)
            self.assertEqual(r['manager_note']['note'], 'Ask warehouse for signed GRN copy')

        # Switch back to AP and verify the Manager guidance note appears on the invoice review page.
        self._switch_role('AP executive', f'/runs/{rid}')
        ap_review = self.flow.c.get(f'/runs/{rid}')
        self.assertIn('Finance Manager guidance:', ap_review.text)
        self.assertIn('Ask warehouse for signed GRN copy', ap_review.text)
