"""Offline outcome gate. Exercise real reviews and controls, never an external service.

Digital, scan and duplicate cases process PDFs. Scan model responses use the
known synthetic transcript. Business cases inject evidence before rules and
investigation so a reader failure cannot hide a routing regression.
"""
import io
import os
import re
import sys
import unittest
from html import unescape
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]


def offline(event, args):
    # asyncio uses a loopback socket pair to wake its Windows event loop.
    if event == 'socket.connect' and args[1][0] in ('127.0.0.1', '::1'):
        return
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto', 'smtplib.send'):
        raise RuntimeError('External calls disabled during outcome evaluation')


if __name__ == '__main__':
    os.chdir(ROOT)
    sys.addaudithook(offline)
    os.environ.update(AP_TESTING='1', AP_AUTO_SEND='0', AP_DEMO_HISTORY='0', AP_RUN_PG_TESTS='0')

from tests import test_integrations as fixtures, test_duplicates
from scripts.eval_rules import base_state, make_run
from zamp_ap import app, worker
from zamp_ap.storage import workspace


class Outcomes(unittest.TestCase):
    def setUp(self):
        self.flow = fixtures.Integration()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()

    def check(self, page, status, owner, target, banner):
        self.assertEqual(page.status_code, 200)
        rid = page.url.path.split('/')[-1]
        with workspace(self.flow.sid) as (state, _):
            run = state['runs'][rid]
            self.assertEqual(run['status'], status)
            route = worker.route(state, run, 'AP')
            self.assertEqual(route['owner'], owner)
            if target:
                self.assertEqual(route['target'], target)
                self.assertEqual(run['case']['target'], target)
                self.assertNotIn('incomplete', run['case']['mode'].lower())
            self.assertFalse(state['posted'])
        html = unescape(page.text)
        proof = html.split('class="review-proof ', 1)[1]
        self.assertEqual(re.search(r'<h3>(.*?)</h3>', proof, re.S)[1], banner)
        self.assertIn('Owner · ' + owner, proof.split('<h3>', 1)[0])
        for msg in ('Investigation incomplete', 'GSTIN differs'):
            self.assertNotIn(msg, html, msg)
        self.assertEqual('id="confirm"' in html, status == 'Ready')
        if status != 'Ready':
            self.assertEqual(self.flow.decide(page, 'approve').status_code, 409)
            self.assertEqual(self.flow.client.get('/erp/json').json(), [])

    def business(self, config=None, scan=False, **fields):
        page = self.flow.flow.upload(42)
        rid = page.url.path.split('/')[-1]
        with workspace(self.flow.sid) as (state, _):
            state['data'] = base_state(**(config or {}))['data']
            run = state['runs'][rid]
            injected = make_run(**fields)
            for key in ('evidence', 'count', 'components', 'ocr_rows'):
                run[key] = injected[key]
            for cell in run['evidence'].values():
                cell.setdefault('quote', '')
            if scan:
                run['verification_mode'] = 'math_erp'
            app.refresh(state)
            expected = app.stamp(run)
        app.investigate(self.flow.sid, rid, expected)
        return self.flow.client.get(page.url)

    def test_clean_digital(self):
        self.check(self.flow.flow.upload(), 'Ready', 'AP', None, 'Order and receipt checks passed')

    def scan(self, blank=False):
        from PIL import Image
        ref = self.flow.path.with_suffix('.pdf')
        fixtures.invoice(ref, 'INV-46', [('PO-B', 'R-B', 8)])
        with patch.dict(os.environ, GEMINI_API_KEY='test', OCR_ONLY='0'), patch(
                'zamp_ap.reader.httpx.post', return_value=self.flow.model_response(ref.read_bytes())):
            if blank:
                buf = io.BytesIO()
                Image.new('RGB', (1200, 1600), 'white').save(buf, format='PDF')
                return self.flow.client.post('/uploads', data=self.flow.flow.form(),
                                             files={'files': ('blank.pdf', buf.getvalue())})
            return self.flow.flow.upload('46-scan')

    def test_clean_scan(self):
        page = self.scan()
        self.assertEqual(self.flow.run_data(page)['verification_mode'], 'math_erp')
        self.check(page, 'Ready', 'AP', None, 'Order and receipt checks passed')

    def test_blank_attack(self):
        page = self.scan(blank=True)
        self.assertFalse(self.flow.run_data(page)['evidence']['identity']['verified'])
        self.check(page, 'Needs review', 'AP', 'AP', 'Confirm supplier reading on PDF')

    def test_faded_rounding(self):
        page = self.business(scan=True, gross_override='11800.31', components=['Round Off: Rs. 0:31'],
                             ocr_rows=[dict(text='Round Off: Rs. 0:31', page=1, box=None)])
        self.check(page, 'Needs review', 'AP', 'AP', 'Verify the round-off')
        self.assertIn('id="verify-round"', page.text)

    def test_overcharge(self):
        page = self.business(rate='1200')
        self.check(page, 'Needs review', 'AP', 'Supplier', 'The supplier charged ₹2,360.00 too much')

    def test_rate_variance_with_unverified_date(self):
        page = self.business(rate='1200', unverify=('date',))
        self.check(page, 'Needs review', 'AP', 'Supplier', 'Verify rate')
        self.assertIn('₹2,000.00 difference before GST', page.text)

    def test_short_receipt(self):
        page = self.business(dict(received='9'), unverify=('date',))
        self.check(page, 'Needs review', 'Receiving', 'Receiving', 'Billed quantity exceeds goods receipt')

    def test_ambiguous_order(self):
        page = self.business(dict(extra_po=True), po='', grn='', unverify=('date',))
        self.check(page, 'Needs review', 'Procurement', 'Procurement', 'Confirm the purchase order')

    def test_suspended(self):
        page = self.business(dict(vendor_status='suspended'), unverify=('date',))
        self.check(page, 'Needs review', 'Procurement', 'Procurement', 'Vendor is suspended')

    def test_unverified_exact_id(self):
        self.check(self.business(unverify=('identity',)), 'Needs review', 'AP', 'AP',
                   'Confirm supplier reading on PDF')

    def test_renumbered_one_rupee(self):
        duplicate = test_duplicates.DuplicateClaims()
        duplicate.flow = self.flow.flow
        duplicate.upload('INV-44-R1')
        for ref, rate in [('INV-44-PLUS1', '1180.10'), ('INV-44-MINUS1', '1179.90')]:
            with self.subTest(ref=ref):
                self.check(duplicate.upload(ref, rate=rate), 'Needs review', 'AP', 'AP',
                           'Possible duplicate')


if __name__ == '__main__':
    unittest.main(verbosity=2)
