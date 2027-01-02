"""Automated unit and integration tests for Live Gmail Text Reply Triage."""
import io
import os
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

from tests import test_flow  # isolated DB and offline settings
from zamp_ap import app, intake, mailbox_sync, reply_triage, samples
from zamp_ap.storage import workspace


def _plain_email(sender, subject, body, thread_in_reply_to='', html_only=False):
    """Build a synthetic RFC-822 email message without PDF attachments."""
    msg = EmailMessage()
    msg['From'] = sender
    msg['Subject'] = subject
    if thread_in_reply_to:
        msg['In-Reply-To'] = thread_in_reply_to
    if html_only:
        msg.add_alternative(body, subtype='html')
    else:
        msg.set_content(body)
    return msg.as_bytes()


class ReplyTriageTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_flow.Flow()
        self.flow.setUp()
        self.sid = app.uid()
        patcher = patch('zamp_ap.app.session', return_value=self.sid)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _upload_missing_po(self, qty=25, ref='INV-900', thread=''):
        """Create an invoice missing PO/GRN references so replies can suggest PO-A / R-A."""
        buf = io.BytesIO()
        samples.invoice(buf, ref, [('', '', qty)])
        raw_pdf = buf.getvalue()
        if thread:
            msg = EmailMessage()
            msg['From'] = 'Meridian Drives <billing@meridian.example>'
            msg['Subject'] = f'Tax invoice {ref}'
            msg.set_content('Attached invoice.')
            msg.add_attachment(raw_pdf, maintype='application', subtype='pdf', filename=f'{ref}.pdf')
            with workspace(self.sid) as (s, q):
                jobs = intake.ingest(self.sid, s, q, msg.as_bytes(), f'orig-{ref}', thread)
            for rid in jobs:
                app.process(self.sid, rid, 1)
            return jobs[0]
        self.flow.c.post('/uploads', data=self.flow.form(), files={'files': (f'{ref}.pdf', raw_pdf)})
        with workspace(self.sid) as (s, _):
            return next(iter(s['runs'].keys()))

    def test_clean_body_quote_stripping_and_html_fallback(self):
        raw = _plain_email(
            'Meridian Billing <billing@meridian.example>',
            'Re: Invoice INV-900',
            'Please use PO-A and R-A.\n\nOn 28 Dec 2026 AP wrote:\n> Please send bank account details.',
            thread_in_reply_to='<orig@test>',
        )
        info = reply_triage.clean_reply_body(raw, 'm-quote', 't1')
        self.assertEqual(info['sender'], 'billing@meridian.example')
        self.assertIn('Please use PO-A and R-A.', info['body'])
        # Quoted history must be stripped so old outbound keywords never trigger false BEC warnings.
        self.assertNotIn('bank account', info['body'])
        self.assertTrue(info['reply'])

        raw_html = _plain_email(
            'vendor@example.test',
            'Update',
            '<html><style>p{color:red}</style><script>alert(1)</script><p>Shipped <b>today</b>.</p><p>-----Original Message-----</p><p>Old IFSC</p></html>',
            html_only=True,
        )
        html_info = reply_triage.clean_reply_body(raw_html, 'm-html', 't2')
        self.assertIn('Shipped', html_info['body'])
        self.assertIn('today', html_info['body'])
        self.assertNotIn('alert(1)', html_info['body'])
        self.assertNotIn('Old IFSC', html_info['body'])

    def test_self_sender_and_idempotency(self):
        rid = self._upload_missing_po(qty=25, ref='INV-900', thread='th-self')
        with patch.dict(os.environ, GMAIL_ADDRESS='ap@vanzer.example'):
            self_raw = _plain_email('ap@vanzer.example', 'Re: INV-900', 'Internal note: PO-A')
            with workspace(self.sid) as (s, q):
                intake.ingest(self.sid, s, q, self_raw, 'm-self', 'th-self')
                self.assertFalse(s['runs'][rid].get('mail_replies'))

            vendor_raw = _plain_email('billing@meridian.example', 'Re: INV-900', 'Use PO-A and R-A.')
            with workspace(self.sid) as (s, q):
                intake.ingest(self.sid, s, q, vendor_raw, 'm-dup', 'th-self')
                intake.ingest(self.sid, s, q, vendor_raw, 'm-dup', 'th-self')
                self.assertEqual(len(s['runs'][rid]['mail_replies']), 1)

    def test_linking_priority_and_ambiguity_safety(self):
        rid = self._upload_missing_po(qty=25, ref='INV-900', thread='th-900')
        # 1. Token match takes priority even on a different thread.
        with workspace(self.sid) as (s, _):
            s['runs'][rid]['followup'] = dict(token='a' * 32, state='dispatched', to='Supplier', recipient='billing@meridian.example')
        tok_raw = _plain_email('billing@meridian.example', f"Re: Clarification [AP-{'a' * 32}]", 'Remaining units arriving tomorrow.')
        with workspace(self.sid) as (s, q):
            intake.ingest(self.sid, s, q, tok_raw, 'm-tok', 'other-thread')
            self.assertEqual(s['runs'][rid]['mail_replies'][-1]['match_basis'], 'token')

        # 2. Thread match links cleanly when threadId matches.
        th_raw = _plain_email('billing@meridian.example', 'Re: follow up', 'Please check receipt R-A.')
        with workspace(self.sid) as (s, q):
            intake.ingest(self.sid, s, q, th_raw, 'm-th', 'th-900')
            self.assertEqual(s['runs'][rid]['mail_replies'][-1]['match_basis'], 'thread')

        # 3. Unique invoice reference links on a brand-new thread.
        inv_raw = _plain_email('billing@meridian.example', 'PO confirmation', 'Regarding INV-900 please reference PO-A.')
        with workspace(self.sid) as (s, q):
            intake.ingest(self.sid, s, q, inv_raw, 'm-inv', 'brand-new-thread')
            self.assertEqual(s['runs'][rid]['mail_replies'][-1]['match_basis'], 'invoice_ref')

        # 4. Ambiguous reply naming TWO active invoices must attach to NEITHER.
        rid2 = self._upload_missing_po(qty=10, ref='INV-901', thread='th-901')
        amb_raw = _plain_email('billing@meridian.example', 'Re: Both bills', 'Check INV-900 and INV-901 together.')
        with workspace(self.sid) as (s, q):
            before1 = len(s['runs'][rid].get('mail_replies', []))
            before2 = len(s['runs'][rid2].get('mail_replies', []))
            intake.ingest(self.sid, s, q, amb_raw, 'm-amb', 'unrelated-thread')
            self.assertEqual(len(s['runs'][rid].get('mail_replies', [])), before1)
            self.assertEqual(len(s['runs'][rid2].get('mail_replies', [])), before2)
            self.assertEqual(s['unmatched_replies'][-1]['reason'], 'ambiguous_invoice_ref')

    def test_sender_mismatch_and_bec_warning_suppress_suggestions(self):
        rid = self._upload_missing_po(qty=25, ref='INV-902', thread='th-902')
        # Different sender naming PO-A must be flagged and MUST NOT attach suggested_link.
        spoof_raw = _plain_email('unknown@other.example', 'Re: INV-902', 'Apply PO-A and R-A immediately.')
        with workspace(self.sid) as (s, q):
            intake.ingest(self.sid, s, q, spoof_raw, 'm-spoof', 'th-902')
            entry = s['runs'][rid]['mail_replies'][-1]
            self.assertTrue(entry['sender_mismatch'])
            self.assertIsNone(entry['suggested_link'])

        # Same sender mentioning bank/IFSC change triggers vermilion BEC warning and suppresses link.
        bec_raw = _plain_email(
            'billing@meridian.example',
            'Re: INV-902',
            'Please apply PO-A and wire payment to our new bank account (IFSC HDFC0001234).',
        )
        with workspace(self.sid) as (s, q):
            intake.ingest(self.sid, s, q, bec_raw, 'm-bec', 'th-902')
            entry = s['runs'][rid]['mail_replies'][-1]
            self.assertTrue(entry['security_warning'])
            self.assertEqual(entry['intent'], 'bank_change_warning')
            self.assertIsNone(entry['suggested_link'])

        # UI surfaces Bank alert pill on Dashboard and advisory warning strip on Review page.
        dash = self.flow.c.get('/').text
        self.assertIn('Bank alert', dash)
        review_page = self.flow.c.get(f'/runs/{rid}').text
        self.assertIn('Bank / payment change warning', review_page)
        self.assertNotIn('apply-reply-link', review_page)

    def test_fail_closed_and_human_confirmed_apply_link_and_ack(self):
        rid = self._upload_missing_po(qty=25, ref='INV-903', thread='th-903')
        # Even if reply says "Approved, pay now" and names PO-A + unknown PO-999, status MUST stay Needs review.
        raw = _plain_email(
            'billing@meridian.example',
            'Re: INV-903',
            'Approved, pay now. Please match PO-A / R-A (ignore PO-999).',
        )
        with workspace(self.sid) as (s, q):
            intake.ingest(self.sid, s, q, raw, 'm-po', 'th-903')
            run = s['runs'][rid]
            self.assertEqual(run['status'], 'Needs review')
            self.assertFalse(s['posted'])
            entry = run['mail_replies'][-1]
            self.assertEqual(entry['intent'], 'po_reference')
            self.assertTrue(entry['advisory_only'])
            refs = {e['ref']: e['exists'] for e in entry['entities']}
            self.assertTrue(refs['PO-A'])
            self.assertTrue(refs['R-A'])
            self.assertFalse(refs['PO-999'])
            self.assertEqual(entry['suggested_link']['po'], 'PO-A')
            self.assertEqual(entry['suggested_link']['receipt'], 'R-A')

        # Dashboard shows New reply pill and surfaces invoice in My inbox.
        self.assertIn('New reply', self.flow.c.get('/').text)

        # HTML-escape check: raw <script> in email body must never render unescaped.
        review = self.flow.c.get(f'/runs/{rid}')
        self.assertIn('Confirm PO-A / R-A &amp; Recheck', review.text)
        self.assertIn('Email context only', review.text)

        # Human clicks Confirm PO-A / R-A & Recheck -> moves to Ready (still NOT posted/approved!).
        applied = self.flow.c.post(
            f'/claims/{rid}/apply-reply-link',
            data=self.flow.form(review, reply_id='m-po'),
        )
        self.assertEqual(applied.status_code, 200)
        with workspace(self.sid) as (s, _):
            self.assertEqual(s['runs'][rid]['status'], 'Ready')
            self.assertFalse(s['posted'])
            self.assertFalse(s['runs'][rid]['mail_replies'][-1]['unread'])
        self.assertNotIn('New reply', self.flow.c.get('/').text)

    def test_apply_reply_link_blocks_stale_insufficient_balance(self):
        rid = self._upload_missing_po(qty=25, ref='INV-904', thread='th-904')
        raw = _plain_email('billing@meridian.example', 'Re: INV-904', 'Use PO-A and R-A.')
        with workspace(self.sid) as (s, q):
            intake.ingest(self.sid, s, q, raw, 'm-stale', 'th-904')
            # Exhaust receipt R-A below the 25-unit requirement after reply arrived.
            s['data']['Receipts'][0]['counted_qty'] = '60'
        page = self.flow.c.get(f'/runs/{rid}')
        res = self.flow.c.post(
            f'/claims/{rid}/apply-reply-link',
            data=self.flow.form(page, reply_id='m-stale'),
        )
        self.assertEqual(res.status_code, 409)

    def test_ack_reply_and_demo_sample_text_reply_xss_safe(self):
        page = self.flow.upload(44)
        rid = page.url.path.split('/')[-1]
        # Trigger demo plain-text reply via exact endpoint.
        res = self.flow.c.post(
            f'/claims/{rid}/sample-text-reply',
            data=self.flow.form(page, scenario='delivery'),
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn('Delivery / receipt update', res.text)
        self.assertIn('New reply', self.flow.c.get('/').text)

        # Acknowledge clears unread badge.
        acked = self.flow.c.post(f'/claims/{rid}/ack-reply', data=self.flow.form(res))
        self.assertEqual(acked.status_code, 200)
        self.assertNotIn('New reply', self.flow.c.get('/').text)

        # Verify XSS payload in email body is HTML-escaped.
        xss_raw = _plain_email('billing@meridian.example', 'INV-44', '<img src=x onerror=alert(1)> hello')
        with workspace(self.sid) as (s, q):
            intake.ingest(self.sid, s, q, xss_raw, 'm-xss', 't-xss')
        rendered = self.flow.c.get(f'/runs/{rid}').text
        self.assertNotIn('<img src=x onerror=alert(1)>', rendered)
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', rendered)

    def test_mailbox_404_fallback_omits_has_attachment(self):
        import httpx
        captured = {}

        def fake_api(token, path, **params):
            if path == 'history':
                raise httpx.HTTPStatusError(
                    'expired',
                    request=httpx.Request('GET', 'https://example.test'),
                    response=httpx.Response(404),
                )
            if path == 'profile':
                return {'historyId': '500'}
            if path == 'messages':
                captured['q'] = params.get('q', '')
                return {'messages': [{'id': 'plain-1'}]}
            raise AssertionError(path)

        with patch('zamp_ap.mailbox_sync.api', side_effect=fake_api):
            ids, cursor = mailbox_sync.collect('tok', dict(cursor='100', since=12345))
        self.assertEqual(ids, ['plain-1'])
        self.assertEqual(cursor, '500')
        self.assertIn('in:inbox after:12345', captured['q'])
        self.assertNotIn('has:attachment', captured['q'])
