import os
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from scripts.eval_sheets import make_xlsx
from tests import test_flow
from zamp_ap import app
from zamp_ap.storage import workspace


class DataImportUITests(unittest.TestCase):
    def setUp(self):
        self.flow = test_flow.Flow()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)
        self.sid = app.uid()
        sess = patch('zamp_ap.app.session', return_value=self.sid)
        sess.start()
        self.addCleanup(sess.stop)

    def _messy_workbook(self):
        return make_xlsx({
            'Suppliers': [
                ['Vendor Code', 'Legal Name', 'GSTIN', 'Status'],
                ['V1', 'Meridian Drives Pvt Ltd', 'SYN-MD01', 'Approved'],
            ],
            'PO Master': [
                ['PO Number', 'Line #', 'Vendor Code', 'Buyer ID', 'Item Code', 'Description', 'Unit',
                 'Ordered Qty', 'Unit Rate', 'GST %', 'Extended Line Total', 'Currency', 'Version'],
                ['PO-A', '1', 'V1', 'B-01', 'MTR-10', 'Industrial electric motor', 'EA',
                 '100', '1000', '18', '118000', 'INR', '1'],
            ],
            'Dock Receipts': [
                ['GRN #', 'GRN Line', 'PO Number', 'PO Line', 'Gross Received Qty', 'Accepted Qty', 'UOM', 'Received Date'],
                ['R-A', '1', 'PO-A', '1', '95', '80', 'EA', '2026-12-10'],
            ],
        })

    def test_upload_comes_before_operator_login_and_uses_plain_ap_copy(self):
        # Simulate live Render deployment where central_enabled() is True (login=True) for an unauthenticated visitor (central=False).
        with patch.object(app, 'central_enabled', return_value=True):
            html = self.flow.c.get('/imports').text
        drop_pos = html.find('data-import-dropzone="files"')
        disclosure_pos = html.find('class="connections-disclosure')
        login_pos = html.find('Open central workspace')
        self.assertGreater(drop_pos, 0)
        self.assertGreater(disclosure_pos, drop_pos, 'Operator sign-in disclosure must sit below the upload drop zone')
        self.assertGreater(login_pos, disclosure_pos, 'Open central workspace must live inside the collapsible disclosure')
        self.assertIn('Workspace sign-in &amp; connections', html)
        self.assertIn('What your sheets should include', html)
        self.assertIn('<b>Purchase Orders</b>', html)
        self.assertIn('<b>Goods Receipts (GRN)</b>', html)
        self.assertIn('Active dataset:', html)
        self.assertNotIn('Canonical Target Schema', html)
        self.assertNotIn('<b>PO_Lines</b>', html)

    def test_preview_is_read_only_and_returns_column_pairs_and_json_errors(self):
        self.flow.c.get('/imports')
        with workspace(self.sid) as (s, _):
            before_version = s['version']
            before_dataset = s['dataset']

        # 1. Valid messy workbook + desktop.ini junk returns structured dry-run preview without mutating workspace state.
        wb = self._messy_workbook()
        res = self.flow.c.post(
            '/imports/preview',
            data=self.flow.form(),
            headers={'Accept': 'application/json'},
            files=[
                ('files', ('messy_ops.xlsx', wb, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')),
                ('files', ('desktop.ini', b'[.ShellClassInfo]', 'text/plain')),
            ],
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body['ok'])
        self.assertEqual(body['replacing']['dataset'], before_dataset)
        self.assertEqual(body['report']['ignored_count'], 1)
        receipt_map = next(m for m in body['report']['mapped'] if m['target'] == 'Receipts')
        self.assertIn({'raw': 'Accepted Qty', 'target': 'counted_qty'}, receipt_map['column_pairs'])
        with workspace(self.sid) as (s, _):
            self.assertEqual(s['version'], before_version, 'Preview must never mutate workspace version')
            self.assertEqual(s['dataset'], before_dataset, 'Preview must never replace active dataset')

        # 2. Invalid CSV returns clean JSON 422 error without mutating state.
        bad = self.flow.c.post(
            '/imports/preview',
            data=self.flow.form(),
            headers={'Accept': 'application/json'},
            files={'files': ('bad.csv', b'x')},
        )
        self.assertEqual(bad.status_code, 422)
        self.assertIn('detail', bad.json())

    def test_commit_json_and_consecutive_imports_and_redirect(self):
        # 1. JSON commit updates workspace and returns mapped summary.
        self.flow.c.get('/imports')
        wb = self._messy_workbook()
        commit1 = self.flow.c.post(
            '/imports',
            data=self.flow.form(),
            headers={'Accept': 'application/json'},
            files={'files': ('batch_one.xlsx', wb)},
        )
        self.assertEqual(commit1.status_code, 200, commit1.text)
        self.assertEqual(commit1.json()['url'], '/imports')
        self.assertEqual(commit1.json()['mapped'], 3)

        # 2. Standard non-JSON form POST redirects back to /imports so Last import report is immediately visible.
        page2 = self.flow.c.get('/imports')
        self.assertIn('Last import report', page2.text)
        self.assertIn('batch_one.xlsx', page2.text)
        commit2 = self.flow.c.post(
            '/imports',
            data=self.flow.form(),
            files={'files': ('procurement.xlsx', Path('samples/procurement.xlsx').read_bytes())},
        )
        self.assertEqual(commit2.status_code, 200)
        self.assertEqual(commit2.url.path, '/imports')
        self.assertIn('Last import report', commit2.text)
        self.assertIn('procurement.xlsx', commit2.text)

    def test_delegated_folder_drop_and_a11y_hooks(self):
        js = Path('static/app.js').read_text(encoding='utf-8')
        tpl = Path('templates/records.html').read_text(encoding='utf-8')
        self.assertIn('webkitGetAsEntry', js)
        self.assertIn('desktop.ini', js)
        self.assertIn('directImportFiles', js)
        self.assertNotIn('data-import-confirm', js)
        self.assertNotIn('id="import-preview"', tpl)
        self.assertIn('[data-import-dropzone]', js)
        self.assertNotIn("all('.import-form-card[data-import-panel=\"files\"]').forEach", js)
        self.assertIn('tabindex="0"', tpl)
        self.assertIn('aria-live="polite"', tpl)
        self.assertIn('aria-live="assertive"', tpl)

    def test_payproof_brand_shell(self):
        # Verify the shared app shell renders the PayProof brand mark and page title with no stale Zamp title.
        res = self.flow.c.get('/')
        self.assertEqual(res.status_code, 200)
        self.assertIn('<title>Accounts payable · PayProof</title>', res.text)
        self.assertIn('aria-label="PayProof home"', res.text)
        self.assertIn('<span>PayProof</span>', res.text)
        self.assertNotIn('· Zamp</title>', res.text)
