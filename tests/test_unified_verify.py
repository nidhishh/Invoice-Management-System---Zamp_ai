"""Automated tests for Sprint 2: unified multi-field verification, confirm-vs-edit,
root-cause grouping, above-the-fold supplier actions, and continuous Dashboard approval.
"""
import io
import unittest

from tests import test_flow  # isolated DB and offline settings
from zamp_ap import app, review_ui, samples
from zamp_ap.storage import workspace


class UnifiedVerificationTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_flow.Flow()
        self.flow.setUp()
        self.sid = app.uid()
        from unittest.mock import patch
        patcher = patch('zamp_ap.app.session', return_value=self.sid)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _upload_clean(self, ref='INV-2048', qty=10, po='PO-A', grn='R-A'):
        buf = io.BytesIO()
        samples.invoice(buf, ref, [(po, grn, qty)])
        page = self.flow.c.post('/uploads', data=self.flow.form(), files={'files': (f'{ref}.pdf', buf.getvalue())})
        return page, page.url.path.split('/')[-1]

    def test_three_uncertain_fields_resolved_in_single_submission_without_reason(self):
        page, rid = self._upload_clean(ref='INV-2048', qty=10)
        with workspace(self.sid) as (s, _):
            r = s['runs'][rid]
            for k in ('invoice', 'date', '1.qty'):
                r['evidence'][k]['verified'] = False
            app.refresh(s)
            plan = review_ui.verification_plan(r, s['data']['Vendors'])
            keys = [item['key'] for item in plan['fields']]
            self.assertEqual(keys, ['invoice', 'date', '1.qty'])
            self.assertEqual(plan['root_count'], 3)
            self.assertGreater(plan['cascading_count'], 0)

        page = self.flow.c.get(f'/runs/{rid}')
        self.assertIn('id="unified-verify"', page.text)
        self.assertIn('3 verifications required', page.text)
        # Confirm all 3 unchanged readings with ZERO typed reason in ONE POST.
        data = self.flow.form(
            page,
            verify_keys=['invoice', 'date', '1.qty'],
            mode__invoice='confirm', checked__invoice='1', page__invoice='1',
            mode__date='confirm', checked__date='1', page__date='1',
            **{'mode__1.qty': 'confirm', 'checked__1.qty': '1', 'page__1.qty': '1'},
        )
        res = self.flow.c.post(f'/claims/{rid}/verify-fields', data=data)
        self.assertEqual(res.status_code, 200)
        new_rid = res.url.path.split('/')[-1]
        with workspace(self.sid) as (s, _):
            prior = s['runs'][rid]
            revised = s['runs'][new_rid]
            # Exactly ONE revision created and invoice moved straight to Ready.
            self.assertEqual(prior['status'], 'Superseded')
            self.assertEqual(prior['child'], new_rid)
            self.assertEqual(revised['status'], 'Ready')
            self.assertTrue(revised['manual_only'])
            for k in ('invoice', 'date', '1.qty'):
                self.assertTrue(revised['evidence'][k]['verified'])
            # Confirmations auto-logged without demanding typed reasons.
            joined = '\n'.join(msg for _, msg in revised['events'])
            self.assertIn('confirmed invoice', joined)
            self.assertIn('confirmed date', joined)
            self.assertIn('confirmed 1.qty', joined)

    def test_edit_mode_requires_reason_and_logs_old_to_new(self):
        _, rid = self._upload_clean(ref='INV-2050', qty=10)
        with workspace(self.sid) as (s, _):
            s['runs'][rid]['evidence']['date'].update(value='2026-12-01', verified=False)
            app.refresh(s)
        page = self.flow.c.get(f'/runs/{rid}')
        f = self.flow.form(page)
        # Missing reason on an edited field MUST be rejected (409).
        bad = self.flow.c.post(
            f'/claims/{rid}/verify-fields',
            data=dict(
                csrf=f['csrf'], key=f['key'], stamp=f['stamp'],
                verify_keys='date', mode__date='edit',
                checked__date='1', page__date='1',
                value__date='2026-12-22', reason__date='',
            ),
        )
        self.assertEqual(bad.status_code, 409)

        # Providing a reason succeeds and logs old -> new.
        ok = self.flow.c.post(
            f'/claims/{rid}/verify-fields',
            data=dict(
                csrf=f['csrf'], key='fresh-edit-key', stamp=f['stamp'],
                verify_keys='date', mode__date='edit',
                checked__date='1', page__date='1',
                value__date='2026-12-22', reason__date='Fixed month digit from scan',
            ),
        )
        self.assertEqual(ok.status_code, 200)
        new_rid = ok.url.path.split('/')[-1]
        with workspace(self.sid) as (s, _):
            rev = s['runs'][new_rid]
            self.assertEqual(rev['evidence']['date']['value'], '2026-12-22')
            self.assertEqual(rev['status'], 'Ready')
            self.assertTrue(any('corrected date from 2026-12-01 to 2026-12-22' in msg for _, msg in rev['events']))

    def test_scenario3_supplier_pair_and_date_in_one_submission(self):
        _, rid = self._upload_clean(ref='INV-2060', qty=10)
        with workspace(self.sid) as (s, _):
            r = s['runs'][rid]
            for k in ('supplier', 'identity', 'date'):
                r['evidence'][k].update(verified=False, page=1)
            app.refresh(s)
            plan = review_ui.verification_plan(r, s['data']['Vendors'])
            self.assertEqual(plan['supplier_pair_page'], 1)
            self.assertEqual([f['key'] for f in plan['non_supplier_fields']], ['date'])
            self.assertEqual(plan['root_count'], 2)

        page = self.flow.c.get(f'/runs/{rid}')
        self.assertIn('Confirm supplier &amp; 1 reading', page.text)
        # Redundant tall .review-proof box must be suppressed when #supplier-check is active.
        self.assertNotIn('<div class="review-proof', page.text)
        f = self.flow.form(page)
        res = self.flow.c.post(
            f'/claims/{rid}/verify-fields',
            data=dict(
                csrf=f['csrf'], key=f['key'], stamp=f['stamp'],
                confirm_supplier_pair='1',
                verify_keys='date', mode__date='confirm',
                checked__date='1', page__date='1',
            ),
        )
        self.assertEqual(res.status_code, 200)
        new_rid = res.url.path.split('/')[-1]
        with workspace(self.sid) as (s, _):
            self.assertEqual(s['runs'][new_rid]['status'], 'Ready')
            for k in ('supplier', 'identity', 'date'):
                self.assertTrue(s['runs'][new_rid]['evidence'][k]['verified'])

    def test_verify_fields_rejects_suspended_vendor(self):
        _, rid = self._upload_clean(ref='INV-2070', qty=5)
        with workspace(self.sid) as (s, _):
            s['data']['Vendors'][0]['status'] = 'suspended'
            s['runs'][rid]['evidence']['date']['verified'] = False
            app.refresh(s)
        page = self.flow.c.get(f'/runs/{rid}')
        f = self.flow.form(page)
        res = self.flow.c.post(
            f'/claims/{rid}/verify-fields',
            data=dict(
                csrf=f['csrf'], key=f['key'], stamp=f['stamp'],
                verify_keys='date', mode__date='confirm',
                checked__date='1', page__date='1',
            ),
        )
        self.assertEqual(res.status_code, 409)

    def test_continuous_dashboard_approval_and_filter_preservation(self):
        _, rid1 = self._upload_clean(ref='INV-3001', qty=5, po='PO-A', grn='R-A')
        _, rid2 = self._upload_clean(ref='INV-3002', qty=5, po='PO-B', grn='R-B')
        dash = self.flow.c.get('/?filter=Ready')
        self.assertIn('Approve &amp; open next', dash.text)
        self.assertIn('data-skip-next', dash.text)

        # Approve Invoice 1 with next_action='next' -> MUST NOT approve Invoice 2; redirects with next_approve=1.
        with workspace(self.sid) as (s, _):
            st1 = app.stamp(s['runs'][rid1])
            st2 = app.stamp(s['runs'][rid2])
        csrf = self.flow.form(dash)['csrf']
        r1 = self.flow.c.post(
            f'/claims/{rid1}/approve',
            data=dict(csrf=csrf, key='k-app-1', stamp=st1, origin='queue', return_filter='Ready', next_action='next'),
            follow_redirects=False,
        )
        self.assertEqual(r1.status_code, 303)
        self.assertEqual(r1.headers['location'], '/?filter=Ready&next_approve=1')
        with workspace(self.sid) as (s, _):
            self.assertEqual(s['runs'][rid1]['status'], 'Approved')
            self.assertEqual(s['runs'][rid2]['status'], 'Ready')

        # Approve Invoice 2 (last Ready invoice) -> preserves filter=Ready and sets all_approved=1.
        r2 = self.flow.c.post(
            f'/claims/{rid2}/approve',
            data=dict(csrf=csrf, key='k-app-2', stamp=st2, origin='queue', return_filter='Ready', next_action='next'),
            follow_redirects=False,
        )
        self.assertEqual(r2.status_code, 303)
        self.assertEqual(r2.headers['location'], '/?filter=Ready&all_approved=1')
        with workspace(self.sid) as (s, _):
            self.assertEqual(s['runs'][rid2]['status'], 'Approved')

    def test_buyer_gstin_one_char_typo_quick_fix_and_no_false_alarm(self):
        _, rid = self._upload_clean(ref='INV-4001', qty=5)
        with workspace(self.sid) as (s, _):
            for p in s['data']['PO_Lines']:
                p['buyer_id'] = '24JYKFN8764J9ZV'
            r = s['runs'][rid]
            r['evidence']['buyer'].update(value='24JYKFN8764J92V', verified=False, page=1)
            r['verification_mode'] = 'math_erp'
            app.refresh(s)
            plan = review_ui.verification_plan(r, s['data']['Vendors'], s['data']['PO_Lines'])
            buyer_item = next(x for x in plan['fields'] if x['key'] == 'buyer')
            self.assertEqual(buyer_item['suggestion']['value'], '24JYKFN8764J9ZV')
            self.assertEqual(buyer_item['suggestion']['dist'], 1)
            self.assertEqual(buyer_item['suggestion']['diff_positions'], [13])
            # Unverified buyer MUST NOT trigger false "did not match any purchase order" alarm.
            issues = review_ui.diagnostic_issues(r)
            self.assertFalse(any('did not match any purchase order' in m for m in issues))

        page = self.flow.c.get(f'/runs/{rid}')
        self.assertIn('Use 24JYKFN8764J9ZV &amp; Recheck', page.text)
        f = self.flow.form(page)
        res = self.flow.c.post(
            f'/claims/{rid}/verify-fields',
            data=dict(
                csrf=f['csrf'], key=f['key'], stamp=f['stamp'],
                verify_keys='buyer', mode__buyer='edit', checked__buyer='1',
                page__buyer='1', value__buyer='24JYKFN8764J9ZV',
                reason__buyer='Corrected OCR typo against PDF and PO buyer',
            ),
        )
        self.assertEqual(res.status_code, 200)
        new_rid = res.url.path.split('/')[-1]
        with workspace(self.sid) as (s, _):
            self.assertEqual(s['runs'][new_rid]['status'], 'Ready')
            self.assertEqual(s['runs'][new_rid]['evidence']['buyer']['value'], '24JYKFN8764J9ZV')

    def test_unreadable_scan_collapses_bullets_and_hides_checkbox_wall(self):
        _, rid = self._upload_clean(ref='INV-4002', qty=5)
        with workspace(self.sid) as (s, _):
            r = s['runs'][rid]
            r['verification_mode'] = 'math_erp'
            # Include supplier + identity unverified to mirror the real KAVERI & SONS 492 blurry scan.
            for k in ('supplier', 'identity', 'buyer', 'invoice', 'date', 'net', 'gross', '1.code', '1.qty', '1.rate'):
                r['evidence'][k]['verified'] = False
            app.refresh(s)
            plan = review_ui.verification_plan(r, s['data']['Vendors'], s['data']['PO_Lines'])
            self.assertEqual(plan['bucket'], 'unreadable_scan')
            issues = review_ui.diagnostic_issues(r)
            self.assertEqual(len(issues), 1)
            self.assertIn('OCR could not verify', issues[0])
            # False GST mismatch MUST NOT fire when net/gross are unverified.
            self.assertFalse(any('GST summary mismatch' in m for m in issues))
            # Line-level gross label must not say Invoice Grand Total.
            self.assertEqual(review_ui.field_label('1.gross'), 'Line 1 · Line Amount')
            self.assertEqual(review_ui.field_label('gross'), 'Invoice Grand Total')

        page = self.flow.c.get(f'/runs/{rid}')
        html = page.text
        self.assertIn('Scan unreadable', html)
        self.assertIn('>Accept</button>', html)
        self.assertIn('>Mail</button>', html)
        self.assertIn('>Reject</button>', html)
        self.assertNotIn('id="supplier-check"', html)
        self.assertNotIn('id="unified-verify"', html)
        self.assertNotIn('sv-combo-table', html)

        # Single-click Accept confirms all non-empty unverified readings in ONE revision and moves to Ready (never Approved).
        f = self.flow.form(page)
        res = self.flow.c.post(
            f'/claims/{rid}/verify-fields',
            data=dict(csrf=f['csrf'], key=f['key'], stamp=f['stamp'], confirm_all_readings='1'),
        )
        self.assertEqual(res.status_code, 200)
        new_rid = res.url.path.split('/')[-1]
        with workspace(self.sid) as (s, _):
            prior = s['runs'][rid]
            revised = s['runs'][new_rid]
            self.assertEqual(prior['status'], 'Superseded')
            self.assertEqual(revised['status'], 'Ready')
            for k in ('supplier', 'identity', 'buyer', 'invoice', 'date', 'net', 'gross', '1.code', '1.qty', '1.rate'):
                self.assertTrue(revised['evidence'][k]['verified'])

        # Suspended KYC stop MUST still override blurry-scan Accept.
        _, rid_sus = self._upload_clean(ref='INV-4002S', qty=5, po='PO-B', grn='R-B')
        with workspace(self.sid) as (s, _):
            s['data']['Vendors'][0]['status'] = 'suspended'
            r2 = s['runs'][rid_sus]
            r2['verification_mode'] = 'math_erp'
            for k in ('supplier', 'identity', 'buyer', 'invoice', 'date', 'net', 'gross', '1.code', '1.qty', '1.rate'):
                r2['evidence'][k]['verified'] = False
            app.refresh(s)
        sus_page = self.flow.c.get(f'/runs/{rid_sus}')
        self.assertIn('id="supplier-check"', sus_page.text)
        self.assertIn('Suspended supplier', sus_page.text)
        fs = self.flow.form(sus_page)
        blocked = self.flow.c.post(
            f'/claims/{rid_sus}/verify-fields',
            data=dict(csrf=fs['csrf'], key=fs['key'], stamp=fs['stamp'], confirm_all_readings='1'),
        )
        self.assertEqual(blocked.status_code, 409)

    def test_ocr_timeout_shows_retry_and_accepts_retry_from_needs_review(self):
        _, rid = self._upload_clean(ref='INV-4003', qty=5)
        with workspace(self.sid) as (s, _):
            r = s['runs'][rid]
            r['verification_mode'] = 'math_erp'
            r['ocr_timed_out'] = True
            r['ocr_rows'] = []
            r['evidence']['invoice']['verified'] = False
            app.refresh(s)
            plan = review_ui.verification_plan(r, s['data']['Vendors'], s['data']['PO_Lines'])
            self.assertEqual(plan['bucket'], 'ocr_timeout')

        page = self.flow.c.get(f'/runs/{rid}')
        self.assertIn('OCR timed out', page.text)
        self.assertIn('Retry reading', page.text)
        self.assertNotIn('id="supplier-check"', page.text)
        res = self.flow.c.post(f'/claims/{rid}/retry', data=self.flow.form(page), follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        with workspace(self.sid) as (s, _):
            self.assertFalse(s['runs'][rid].get('ocr_timed_out'))

    def test_duplicate_priority_stop_suppresses_supplier_verdict_card(self):
        _, rid = self._upload_clean(ref='INV-4004', qty=5)
        with workspace(self.sid) as (s, _):
            r = s['runs'][rid]
            # Seed a real prior approved claim with the same invoice number so refresh() sets control_hold.
            s['data']['Prior_Approvals'].append(dict(
                claim_id='prior-4004', vendor_id='V1', invoice_number='INV-4004',
                approved_at='2026-12-20T09:00:00+00:00', po_id='PO-A', line_id='1',
                receipt_id='R-A', receipt_line_id='1', qty='5', gross='5900', positive_variance='0',
            ))
            # Leave supplier legal name unverified while identity matches prior claim (exact duplicate + verify case).
            r['evidence']['supplier']['verified'] = False
            r['evidence']['identity']['verified'] = True
            app.refresh(s)
            self.assertEqual(r.get('control_hold', {}).get('name'), 'Possible duplicate')
        html = self.flow.c.get(f'/runs/{rid}').text
        self.assertIn('Duplicate blocked', html)
        self.assertNotIn('id="supplier-check"', html)

    def test_scan_ocr_pages_retries_lighter_scale_on_timeout(self):
        import subprocess
        from unittest.mock import patch
        from zamp_ap import reader

        buf = io.BytesIO()
        samples.invoice(buf, 'INV-OCR', [('PO-A', 'R-A', 5)])
        raw = buf.getvalue()
        tsv_ok = (
            'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
            '5\t1\t1\t1\t1\t1\t10\t20\t40\t12\t95\tINV-OCR\n'
        ).encode()

        class _Done:
            stdout = tsv_ok

        calls = {'n': 0}

        def fake_run(*args, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                raise subprocess.TimeoutExpired(cmd='tesseract', timeout=1)
            return _Done()

        with patch.object(reader, 'find_tesseract', return_value='tesseract'), \
             patch.object(reader, 'subprocess') as mock_sub:
            mock_sub.TimeoutExpired = subprocess.TimeoutExpired
            mock_sub.SubprocessError = subprocess.SubprocessError
            mock_sub.run.side_effect = fake_run
            out = reader.scan_ocr_pages(raw, 1, deadline=None)
        self.assertEqual(calls['n'], 2)
        self.assertFalse(out['timed_out'])
        self.assertEqual(len(out['rows']), 1)

        with patch.object(reader, 'find_tesseract', return_value='tesseract'), \
             patch.object(reader, 'subprocess') as mock_sub:
            mock_sub.TimeoutExpired = subprocess.TimeoutExpired
            mock_sub.SubprocessError = subprocess.SubprocessError
            mock_sub.run.side_effect = subprocess.TimeoutExpired(cmd='tesseract', timeout=1)
            out2 = reader.scan_ocr_pages(raw, 1, deadline=None)
        self.assertTrue(out2['timed_out'])
        self.assertEqual(out2['rows'], [])

    def test_ti103_smudged_taxable_line_clears_without_math_loop(self):
        # Regression: on a 3-line Taxable+GST invoice (like TI-103), if line 1 was smudged during OCR
        # and therefore lacked amount_kind='taxable' while lines 2 & 3 were tagged, verifying line 1
        # must infer taxable mode and clear to Ready instead of looping on post-GST Gross math.
        buf = io.BytesIO()
        samples.invoice(buf, 'TI-103', [('PO-A', 'R-A', 12), ('PO-B', 'R-B', 1), ('PO-C', 'R-C', 3)])
        page = self.flow.c.post('/uploads', data=self.flow.form(), files={'files': ('TI-103.pdf', buf.getvalue())})
        rid = page.url.path.split('/')[-1]
        with workspace(self.sid) as (s, _):
            r = s['runs'][rid]
            r['evidence']['net'].update(value='236165.96', verified=True)
            r['evidence']['gross'].update(value='275637.00', verified=True)
            r['evidence']['tax'].update(value='', verified=False)
            # Use dedicated PO/GRN IDs and append (do not clear) so seeded Prior_Approvals stay valid.
            specs = [
                ('PO-T103-1', 'R-T103-1', '1006', 'BAG', '12', '1947.83', '23373.96', '5'),
                ('PO-T103-2', 'R-T103-2', '998533', 'MONTH', '1', '36026.00', '36026.00', '18'),
                ('PO-T103-3', 'R-T103-3', '8471', 'PCS', '3', '58922.00', '176766.00', '18'),
            ]
            # Seed synthetic OCR GST summary rows so tax_evidence() produces summary={'CGST':..., 'SGST':...}.
            r['ocr_rows'] = [
                dict(page=1, text='CGST 19735.63', tax_column='CGST 19735.63'),
                dict(page=1, text='SGST 19735.63', tax_column='SGST 19735.63'),
                dict(page=1, text='Round Off -0.22', tax_column='Round Off -0.22'),
            ]
            r['components'] = ['CGST 19735.63', 'SGST 19735.63', 'Round Off -0.22']
            for idx, (po_id, rec_id, code, unit, qty, rate, taxable_amt, pct) in enumerate(specs, 1):
                s['data']['PO_Lines'].append(dict(
                    po_id=po_id, line_id='1', vendor_id='V1', buyer_id=r['evidence']['buyer']['value'],
                    item_code=code, description=f'Item {idx}', unit=unit, ordered_qty=qty,
                    net_rate=rate, tax_rate=pct, gross_limit='500000.00', currency='INR', approved_version='1',
                ))
                s['data']['Receipts'].append(dict(
                    receipt_id=rec_id, receipt_line_id='1', po_id=po_id, line_id='1',
                    counted_qty=qty, unit=unit, received_on='2026-12-01',
                ))
                r['evidence'][f'{idx}.po'].update(value=po_id, verified=True)
                r['evidence'][f'{idx}.receipt'].update(value=rec_id, verified=True)
                r['evidence'][f'{idx}.code'].update(value=code, verified=True)
                r['evidence'][f'{idx}.unit'].update(value=unit, verified=True)
                r['evidence'][f'{idx}.qty'].update(value=qty, verified=True)
                r['evidence'][f'{idx}.rate'].update(value=rate, verified=True)
                r['evidence'][f'{idx}.percent'].update(value=pct, verified=True)
                r['evidence'][f'{idx}.basis'].update(value='excl', verified=True)
                gross_ev = r['evidence'][f'{idx}.gross']
                gross_ev.update(value=taxable_amt, verified=True)
                if idx == 1:
                    # Simulate legacy/smudged line 1 missing amount_kind='taxable'.
                    gross_ev.pop('amount_kind', None)
                    gross_ev.pop('line_taxes', None)
                else:
                    gross_ev['amount_kind'] = 'taxable'
                    gross_ev['line_taxes'] = {}
            app.refresh(s)
            issues = review_ui.diagnostic_issues(r)
            self.assertEqual(r['status'], 'Ready', f"Unexpected checks: {[c for c in r['checks'] if not c['ok']]}")
            self.assertFalse(any('math mismatch' in m.lower() for m in issues), f"Unexpected issues: {issues}")

    def test_procurement_blocker_keeps_action_bar_when_scan_has_unverified_fields(self):
        # Regression: when a Procurement PO confirmation overrides the blurry-scan stop in .review-proof,
        # the bottom audit-lock-bar MUST still render Ask procurement to confirm + Reject.
        from zamp_ap import agent
        _, rid = self._upload_clean(ref='INV-PROC-401', qty=10)
        with workspace(self.sid) as (s, _):
            r = s['runs'][rid]
            r['verification_mode'] = 'math_erp'
            for k in ('date', 'net', 'gross', '1.qty', '1.rate'):
                r['evidence'][k]['verified'] = False
            app.refresh(s)
            ctx_token, _ = agent.context(s, r)
            r['case'] = dict(
                context=ctx_token,
                mode='local',
                state='needs_input',
                target='Procurement',
                reason='2 matches cover 20 units on line 1. Please confirm the order and receipt for this delivery.',
                steps=[dict(tool='search_pos', input=dict(line=1), found='2 matches')],
            )
        html = self.flow.c.get(f'/runs/{rid}').text
        self.assertIn('Confirm the purchase order', html)
        self.assertIn('audit-lock-bar', html)
        self.assertIn('Ask procurement to confirm', html)
        self.assertIn('>Reject</button>', html)
