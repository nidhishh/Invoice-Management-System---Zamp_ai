import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from zamp_ap import app, intake, mailbox_sync, sources, storage


class GmailDemoUiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / 'gmail_demo.sqlite')
        self.env_patch = patch.dict(
            os.environ,
            {
                'AP_TESTING': '1',
                'AP_DB': self.db_path,
                'AP_ACCESS_TOKEN': 'test-operator-token-24-chars-ok',
                'PUBLIC_URL': 'https://payproof-demo.onrender.com/',
                'GMAIL_ADDRESS': 'ap@vanzer.example',
                'GMAIL_CLIENT_ID': 'cid-demo',
                'GMAIL_CLIENT_SECRET': 'csec-demo',
                'GMAIL_TOKEN_KEY': 'dGVzdC1rZXktMzItYnl0ZXMtZm9yLXVuaXQtdGVzdHM9',
                'OCR_ONLY': '1',
            },
            clear=False,
        )
        self.env_patch.start()
        storage.initialize()
        self.c = TestClient(app.app)

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def _csrf(self, html):
        import re
        m = re.search(r'name="csrf" value="([^"]+)"', html)
        self.assertIsNotNone(m, 'Missing CSRF token in HTML response')
        return m.group(1)

    def _sign_in_central(self):
        # Sign into Central Workspace with central_enabled patched on (AP_TESTING=1 disables it by default).
        page = self.c.get('/imports')
        csrf = self._csrf(page.text)
        res = self.c.post(
            '/operator',
            data={'csrf': csrf, 'key': 'op-login', 'token': os.environ['AP_ACCESS_TOKEN']},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers['location'], '/imports')

    def test_missing_config_and_callback_url(self):
        # Complete config returns zero missing keys and trims trailing slash on callback_url().
        self.assertEqual(mailbox_sync.missing_config(), [])
        self.assertTrue(mailbox_sync.configured())
        self.assertEqual(mailbox_sync.callback_url(), 'https://payproof-demo.onrender.com/google/callback')

        # Missing env vars expose ONLY variable names, never any configured secret values.
        with patch.dict(os.environ, {'PUBLIC_URL': '', 'GMAIL_CLIENT_SECRET': ''}, clear=False):
            missing = mailbox_sync.missing_config()
            self.assertEqual(missing, ['GMAIL_CLIENT_SECRET', 'PUBLIC_URL'])
            self.assertFalse(mailbox_sync.configured())
            self.assertEqual(mailbox_sync.callback_url(), '')

    def test_sync_redirect_allowlist_and_wakeup(self):
        with patch.object(app, 'central_enabled', return_value=True):
            self._sign_in_central()
            dash = self.c.get('/')
            csrf = self._csrf(dash.text)

            # Safe next='/' redirects directly back to Dashboard and wakes mail_loop().
            mailbox_sync.wake.clear()
            res_home = self.c.post(
                '/sync',
                data={'csrf': csrf, 'key': 'sync-home', 'next': '/'},
                follow_redirects=False,
            )
            self.assertEqual(res_home.status_code, 303)
            self.assertEqual(res_home.headers['location'], '/')
            self.assertTrue(mailbox_sync.wake.is_set())

            # External URL in next= must be rejected to prevent open redirects.
            res_evil = self.c.post(
                '/sync',
                data={'csrf': csrf, 'key': 'sync-evil', 'next': 'https://evil.example/phish'},
                follow_redirects=False,
            )
            self.assertEqual(res_evil.status_code, 303)
            self.assertEqual(res_evil.headers['location'], '/imports')

    def test_central_reset_clears_old_data_keeps_gmail_and_persists_new_uploads(self):
        # Non-operators must be blocked from POST /central-reset.
        anon = self.c.get('/')
        anon_csrf = self._csrf(anon.text)
        denied = self.c.post('/central-reset', data={'csrf': anon_csrf, 'key': 'deny-1'})
        self.assertEqual(denied.status_code, 403)

        # Seed Central Workspace with an old approved PO-601 record, a Gmail-ingested run, and a live Gmail token.
        pdf_bytes = Path('samples/INV-45-unfamiliar.pdf').read_bytes()
        with storage.workspace(sources.CENTRAL) as (s, q):
            s['gmail'] = {
                'email': 'ap@vanzer.example',
                'refresh': 'encrypted-refresh-token',
                'cursor': '998877',
                'expires': 0,
                'since': 1700000000,
                'last_sync': '2027-01-01T10:00:00+00:00',
            }
            # Add PO-601 + GRN-601 into current data and record a posted allocation so vanzer-messy-ops-v3.xlsx
            # would be blocked (422) before reset — replicating the exact Render live-workspace state.
            s['data']['PO_Lines'].append({
                'po_id': 'PO-601', 'line_id': '1', 'vendor_id': 'V1', 'buyer_id': 'B-01',
                'item_code': 'OLD-1', 'description': 'Old item', 'unit': 'EA',
                'ordered_qty': '10', 'net_rate': '100', 'tax_rate': '18',
                'gross_limit': '1180', 'currency': 'INR', 'approved_version': '1',
            })
            s['data']['Receipts'].append({
                'receipt_id': 'GRN-601', 'receipt_line_id': '1', 'po_id': 'PO-601', 'line_id': '1',
                'counted_qty': '10', 'unit': 'EA', 'received_on': '2026-12-01',
            })
            s['posted'].append({
                'claim_id': 'old-claim-1', 'vendor_id': 'V1', 'invoice_number': 'DPE/0842',
                'approved_at': '2026-12-15T10:00:00+00:00', 'po_id': 'PO-601', 'line_id': '1',
                'receipt_id': 'GRN-601', 'receipt_line_id': '1', 'qty': '10', 'gross': '1180',
                'positive_variance': '0',
            })
            s['mail_seen'] = {'msg-old-1': ['run-1']}
            rid = intake.create(
                sources.CENTRAL, s, q, 'INV-45-unfamiliar.pdf', pdf_bytes,
                mail={'sender': 'billing@kaveri.example', 'message': 'msg-old-1', 'thread': 'thr-1'},
            )
            s['runs'][rid]['status'] = 'Approved'

        with patch.object(app, 'central_enabled', return_value=True):
            self._sign_in_central()

            # Before reset: Dashboard renders live Gmail pill, Sync Gmail button, Gmail row badge, and Settings reset.
            dash = self.c.get('/')
            self.assertEqual(dash.status_code, 200)
            self.assertIn('ap@vanzer.example', dash.text)
            self.assertIn('Sync Gmail', dash.text)
            self.assertIn('gmail-source-tag', dash.text)
            self.assertIn('Clear workspace data (keep Gmail)', dash.text)

            # Connections card displays the exact OAuth redirect URI and reset button.
            imp = self.c.get('/imports')
            self.assertIn('https://payproof-demo.onrender.com/google/callback', imp.text)
            self.assertIn('Clear workspace data (keep Gmail)', imp.text)

            # Before reset: importing vanzer-messy-ops-v3.xlsx fails (422) because PO-601 is posted.
            csrf_pre = self._csrf(imp.text)
            wb = Path('demo_sheets/vanzer-messy-ops-v3.xlsx').read_bytes()
            blocked = self.c.post(
                '/imports',
                data={'csrf': csrf_pre, 'key': 'imp-before-reset'},
                headers={'Accept': 'application/json'},
                files={'files': ('vanzer-messy-ops-v3.xlsx', wb)},
            )
            self.assertEqual(blocked.status_code, 422)

            # Trigger explicit operator reset -> old runs/postings/docs wiped, Gmail token + cursor preserved!
            csrf = self._csrf(imp.text)
            reset_res = self.c.post(
                '/central-reset',
                data={'csrf': csrf, 'key': 'reset-central-1', 'next': '/imports'},
                follow_redirects=False,
            )
            self.assertEqual(reset_res.status_code, 303)
            self.assertEqual(reset_res.headers['location'], '/imports')

            with storage.workspace(sources.CENTRAL) as (s, q):
                self.assertEqual(s['runs'], {})
                self.assertEqual(s['posted'], [])
                self.assertEqual(s.get('mail_seen'), None)
                self.assertEqual(s['gmail']['email'], 'ap@vanzer.example')
                self.assertEqual(s['gmail']['refresh'], 'encrypted-refresh-token')
                self.assertEqual(s['gmail']['cursor'], '998877')
                doc_count = q('SELECT COUNT(*) FROM documents WHERE space=?', sources.CENTRAL).fetchone()[0]
                self.assertEqual(doc_count, 0)

            # Immediately importing vanzer-messy-ops-v3.xlsx now succeeds cleanly (old PO-601 is gone!)
            # and stays permanently persisted afterward.
            imp2 = self.c.get('/imports')
            csrf2 = self._csrf(imp2.text)
            up = self.c.post(
                '/imports',
                data={'csrf': csrf2, 'key': 'imp-vanzer-after-reset'},
                headers={'Accept': 'application/json'},
                files={'files': ('vanzer-messy-ops-v3.xlsx', wb)},
            )
            self.assertEqual(up.status_code, 200, up.text)

            # Uploading an invoice afterward persists across requests in Central Workspace.
            up_pdf = self.c.post(
                '/uploads',
                data={'csrf': csrf2, 'key': 'pdf-after-reset'},
                files={'files': ('INV-45-unfamiliar.pdf', pdf_bytes)},
                follow_redirects=False,
            )
            self.assertEqual(up_pdf.status_code, 303)
            with storage.workspace(sources.CENTRAL) as (s, _):
                self.assertEqual(s['dataset'], 'vanzer-messy-ops-v3.xlsx')
                self.assertEqual(len(s['runs']), 1)

    def test_connections_shows_missing_env_names_without_leaking_secrets(self):
        with patch.object(app, 'central_enabled', return_value=True), patch.dict(
            os.environ, {'PUBLIC_URL': '', 'GMAIL_TOKEN_KEY': ''}, clear=False
        ):
            self._sign_in_central()
            imp = self.c.get('/imports')
            self.assertEqual(imp.status_code, 200)
            self.assertIn('PUBLIC_URL', imp.text)
            self.assertIn('GMAIL_TOKEN_KEY', imp.text)
            self.assertIn('Pub/Sub is optional', imp.text)
            self.assertNotIn('csec-demo', imp.text)
