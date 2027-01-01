import unittest
from zamp_ap.review_ui import comparison_lines, timeline, invoice_date


class ReviewDisplay(unittest.TestCase):
    def test_separate_order_receipt_and_partial_bill(self):
        line = dict(ordered='100', received='40', qty='50')
        comparison = list(comparison_lines(dict(comparison=[line, dict(qty='3')])))
        self.assertEqual(len(comparison), 1)
        self.assertEqual(comparison[0]['quantities'], [('Ordered', 100), ('Received', 40), ('Billed', 50)])

    def test_history_preserves_parent_without_repeating_copied_events(self):
        at = '2026-12-28T10:00:00+00:00'
        parent = dict(id='a', events=[[at, 'PDF received']])
        revision = dict(id='b', parent='a', events=parent['events'] + [[at, 'Approved by AP / ok']])
        labels = [event[1] for event in timeline(revision, {'a': parent})]
        self.assertEqual(labels, ['Approved by AP', 'Invoice received'])

    def test_missing_amount_does_not_render_as_zero(self):
        lines = [dict(ordered='100', received='40', qty=v) for v in ('', None, 'NaN')]
        self.assertEqual(list(comparison_lines(dict(comparison=lines))), [])

    def test_timeline_distinguishes_draft_and_dispatch(self):
        at = '2026-12-28T21:00:00+00:00'
        events = [(at, m) for m in ['PDF received', 'External / Supplier / draft / private',
                  'External / Supplier / dispatched / private', 'Response from Supplier / private']]
        result = timeline(dict(events=events))
        self.assertEqual(result[0], ('29 Dec 2026, 02:30 AM', 'Reply recorded from Supplier'))
        self.assertEqual(result[1][1], 'Request marked sent to Supplier')
        self.assertEqual(result[2][1], 'Draft prepared for Supplier')
        self.assertNotIn('private', str(result))
        self.assertEqual(invoice_date('2026-12-14'), '14 Dec 2026')

    def test_verify_readings_uses_event_delegation_and_current_value_prefill(self):
        # Verify readings button is injected after Processing finishes via poll(), so it must
        # use document-level click delegation rather than a one-time top-level listener.
        from pathlib import Path
        js = Path('static/app.js').read_text(encoding='utf-8')
        tpl = Path('templates/review.html').read_text(encoding='utf-8')
        self.assertNotIn("$('[data-verify-fields]')?.addEventListener", js)
        self.assertIn("b.matches('[data-verify-fields]')", js)
        self.assertIn('data-current="{{e[k].value or \'\'}}"', tpl)

    def test_vendor_matches_detects_one_char_gstin_typo_and_missing_supplier(self):
        from zamp_ap.review_ui import vendor_matches
        vendors = [
            dict(vendor_id='V1', legal_name='Meridian Drives Pvt Ltd', identity_reference='SYN-MD01', status='approved'),
            dict(vendor_id='V2', legal_name='Bharat Stores LLP', identity_reference='29KFCCU4152P9Z0', status='approved'),
        ]
        # Scenario B: 1-character GSTIN OCR typo ('O' instead of '0') bubbles Bharat Stores to top with diff index 14.
        typo_run = dict(evidence=dict(
            supplier=dict(value='BHARAT STORES LLP'),
            identity=dict(value='29KFCCU4152P9ZO'),
        ))
        res_typo = vendor_matches(typo_run, vendors)
        self.assertTrue(res_typo['has_close_match'])
        self.assertEqual(res_typo['candidates'][0]['vendor_id'], 'V2')
        self.assertEqual(res_typo['candidates'][0]['diff_positions'], [14])
        self.assertIn('1 character differs', res_typo['candidates'][0]['hint'])

        # Scenario A: Completely unregistered supplier returns has_close_match=False and lists all loaded vendors.
        missing_run = dict(evidence=dict(
            supplier=dict(value='KRISHNA MARKETING PVT LTD'),
            identity=dict(value='24XKRCB6775B3Z8'),
        ))
        res_missing = vendor_matches(missing_run, vendors[:1])
        self.assertFalse(res_missing['has_close_match'])
        self.assertEqual(res_missing['total_vendors'], 1)
        self.assertEqual(res_missing['candidates'][0]['vendor_id'], 'V1')

    def test_exact_gstin_not_a_typo_until_pdf_is_confirmed(self):
        from tests.test_integrations import Integration
        from zamp_ap import app
        from zamp_ap.review_ui import vendor_matches

        flow = Integration()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        page = flow.flow.upload(42)
        rid = page.url.path.split('/')[-1]
        for pending in ('identity', 'supplier'):
            with self.subTest(pending=pending):
                with app.workspace(flow.sid) as (state, _):
                    run = state['runs'][rid]
                    vendor = state['data']['Vendors'][0]
                    vendor.update(legal_name='Bharat Industries LLP', identity_reference='24KEVCV6781Q1ZJ')
                    run['evidence']['identity'].update(value=vendor['identity_reference'], verified=pending!='identity', page=1)
                    run['evidence']['supplier'].update(value=vendor['legal_name'].upper(), verified=False, page=1)
                    app.refresh(state)
                    vm = vendor_matches(run, state['data']['Vendors'])
                    self.assertTrue(vm['has_exact_unverified'])
                    self.assertEqual(vm['state'], 'exact_unverified')
                    self.assertEqual(vm['exact_unverified_field'], pending)
                    top = vm['candidates'][0]
                    self.assertTrue(top['is_exact_id'])
                    self.assertEqual(top['hint'], 'Matches vendor register · confirm PDF reading')
                html = flow.client.get(page.url).text
                self.assertIn('Confirm supplier identifier on PDF', html)
                self.assertIn('Accept &amp; Verify Supplier', html)
                self.assertIn(f'/claims/{rid}/verify-supplier', html)
                self.assertIn(f'/claims/{rid}/verify-supplier-email', html)
                self.assertIn(f'data-auto-locate="{pending}"', html)
                self.assertNotIn('Supplier could not be matched', html)
                self.assertNotIn('GSTIN differs', html)

        page = flow.client.get(page.url)
        url = flow.flow.route(page, 'verify-supplier')
        self.assertEqual(flow.client.post(url, data=flow.flow.form(page)).status_code, 409)
        response = flow.client.post(url, data=flow.flow.form(page, confirmed='supplier-pdf', value='IGNORE'))
        self.assertEqual(response.status_code, 200)
        with app.workspace(flow.sid) as (state, _):
            prior = state['runs'][rid]
            revised = state['runs'][prior['child']]
            self.assertEqual(prior['status'], 'Superseded')
            self.assertTrue(revised['manual_only'])
            self.assertNotEqual(revised['status'], 'Approved')
            for key in ('identity', 'supplier'):
                self.assertEqual(revised['evidence'][key], dict(prior['evidence'][key], verified=True))

    def test_verify_supplier_verdict_card_uses_delegated_controls(self):
        from pathlib import Path
        js = Path('static/app.js').read_text(encoding='utf-8')
        tpl = Path('templates/review.html').read_text(encoding='utf-8')
        self.assertIn('id="supplier-verdict-card"', tpl)
        self.assertIn('data-auto-locate', tpl)
        self.assertIn('data-sv-toggle', tpl)
        self.assertIn('function autoLocateSupplier()', js)
        self.assertIn('if (d.svToggle)', js)
        self.assertIn('if (d.rejectReason)', js)

    def test_email_supplier_draft_manual_send_duplicate_and_retry_idempotency(self):
        from unittest import mock
        from tests.test_integrations import Integration
        from zamp_ap import app, supplier

        flow = Integration()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        page = flow.flow.upload(42)
        rid = page.url.path.split('/')[-1]
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            run['evidence']['identity'].update(value='24WJJCK9394K1ZO', verified=False, page=1)
            run['evidence']['supplier'].update(value='KAVERI & SONS LLP', verified=False, page=1)
            # Even with an inbound mail sender present, unconfigured delivery must NEVER auto-send to it.
            run['mail'] = dict(sender='untrusted@random.example', subject='Inv', thread='t1', message='m1')
            app.refresh(state)

        # 1) Provider unconfigured -> saves transparent editable draft, does NOT mark Waiting/requested.
        with mock.patch.dict('os.environ', {'RESEND_API_KEY': '', 'AP_FROM_EMAIL': '', 'DEMO_VENDOR_EMAIL': ''}):
            page = flow.client.get(page.url)
            res = flow.client.post(f'/claims/{rid}/verify-supplier-email', data=flow.flow.form(page, message='Custom draft'))
            self.assertEqual(res.status_code, 200)
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            self.assertIsNone(run.get('requested'))
            self.assertEqual(run['followup']['state'], 'draft')
            self.assertEqual(run['followup']['message'], 'Custom draft')
            self.assertNotIn('recipient', run['followup'])

        # 2) Provider configured: timeout/failure saves state='failed' with stable Idempotency-Key token.
        seen_tokens = []
        def fake_fail(job):
            seen_tokens.append(job['token'])
            return False, None

        def fake_ok(job):
            seen_tokens.append(job['token'])
            return True, 're_msg_123'

        env = {
            'RESEND_API_KEY': 'test_key',
            'AP_FROM_EMAIL': 'ap@example.com',
            'GMAIL_ADDRESS': 'inbox@example.com',
            'DEMO_VENDOR_EMAIL': 'verified-vendor@example.com',
        }
        with mock.patch.dict('os.environ', env), mock.patch.object(supplier, 'deliver_with_id', side_effect=fake_fail):
            page = flow.client.get(page.url)
            res = flow.client.post(f'/claims/{rid}/verify-supplier-email', data=flow.flow.form(page, message='Please confirm GSTIN'))
            self.assertEqual(res.status_code, 200)
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            self.assertIsNone(run.get('requested'))
            self.assertEqual(run['followup']['state'], 'failed')
            self.assertEqual(run['followup']['recipient'], 'verified-vendor@example.com')

        # 3) Retry reuses the EXACT same Idempotency-Key token and marks state='accepted' (not confirmed delivered).
        with mock.patch.dict('os.environ', env), mock.patch.object(supplier, 'deliver_with_id', side_effect=fake_ok):
            page = flow.client.get(page.url)
            res = flow.client.post(f'/claims/{rid}/verify-supplier-email', data=flow.flow.form(page, message='Please confirm GSTIN'))
            self.assertEqual(res.status_code, 200)
        self.assertEqual(len(seen_tokens), 2)
        self.assertEqual(seen_tokens[0], seen_tokens[1])
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            self.assertIsNotNone(run.get('requested'))
            self.assertEqual(run['followup']['state'], 'accepted')
            self.assertEqual(run['followup']['provider_id'], 're_msg_123')

        # 4) Duplicate email submission after acceptance is blocked with 409.
        with mock.patch.dict('os.environ', env), mock.patch.object(supplier, 'deliver_with_id', side_effect=fake_ok):
            page = flow.client.get(page.url)
            dup = flow.client.post(f'/claims/{rid}/verify-supplier-email', data=flow.flow.form(page, message='Again'))
            self.assertEqual(dup.status_code, 409)

    def test_mark_supplier_sent_manually_blocks_duplicates(self):
        from tests.test_integrations import Integration
        from zamp_ap import app

        flow = Integration()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        page = flow.flow.upload(42)
        rid = page.url.path.split('/')[-1]
        with app.workspace(flow.sid) as (state, _):
            # Move invoice into Needs review (unverified supplier) before marking manual send.
            state['runs'][rid]['evidence']['supplier'].update(verified=False)
            app.refresh(state)
        page = flow.client.get(page.url)
        res = flow.client.post(f'/claims/{rid}/mark-supplier-sent', data=flow.flow.form(page, message='Sent from Outlook'))
        self.assertEqual(res.status_code, 200)
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            self.assertEqual(run['followup']['state'], 'sent_manually')
            self.assertIsNotNone(run.get('requested'))
        # Refresh page so stamp is current and pass a fresh idempotency key to hit the real duplicate-send 409 guard.
        page = flow.client.get(page.url)
        with app.workspace(flow.sid) as (state, _):
            cur_stamp = app.stamp(state['runs'][rid])
        dup = flow.client.post(f'/claims/{rid}/mark-supplier-sent', data=dict(
            csrf=flow.flow.form(page)['csrf'], key='fresh-dup-key', stamp=cur_stamp, message='Sent again',
        ))
        self.assertEqual(dup.status_code, 409)

    def test_independent_controls_strip_no_auto_reject(self):
        from zamp_ap.review_ui import vendor_matches
        vendors = [
            dict(vendor_id='V2', legal_name='Bharat Stores LLP', identity_reference='29KFCCU4152P9Z0', status='approved'),
        ]
        # Even with GSTIN typo + price mismatch + extension error + short receipt, NEVER trigger auto_reject.
        run = dict(
            evidence=dict(
                supplier=dict(value='BHARAT STORES LLP', verified=True),
                identity=dict(value='29KFCCU4152P9ZZ', verified=True),
            ),
            checks=[
                dict(name='Supplier', ok=False, detail='GSTIN differs'),
                dict(name='Line 1 · Extension', ok=False, detail='Math error'),
                dict(name='Line 1 · Net price', ok=False, detail='₹10 extra'),
                dict(name='Receipt R1 / 1', ok=False, detail='Short by 4 PCS'),
            ],
        )
        res = vendor_matches(run, vendors)
        self.assertEqual(res['state'], 'mismatch')
        self.assertNotIn('auto_reject', res)
        by_id = {c['id']: c['status'] for c in res['controls']}
        self.assertEqual(by_id['identity'], 'fail')
        self.assertEqual(by_id['arithmetic'], 'fail')
        self.assertEqual(by_id['commercial'], 'fail')
        self.assertEqual(by_id['delivery'], 'fail')

    def test_unknown_supplier_stays_unregistered_even_when_verified(self):
        from zamp_ap.review_ui import vendor_matches
        vendors = [dict(vendor_id='V1', legal_name='Meridian Drives Pvt Ltd', identity_reference='SYN-MD01', status='approved')]
        for verified in (False, True):
            with self.subTest(verified=verified):
                run = dict(evidence=dict(
                    supplier=dict(value='KRISHNA MARKETING PVT LTD', verified=verified),
                    identity=dict(value='24XKRCB6775B3Z8', verified=verified),
                ))
                self.assertEqual(vendor_matches(run, vendors)['state'], 'unregistered')

    def test_missing_supplier_identifiers_returns_insufficient_evidence(self):
        from zamp_ap.review_ui import vendor_matches
        vendors = [dict(vendor_id='V1', legal_name='Meridian Drives Pvt Ltd', identity_reference='SYN-MD01', status='approved')]
        run = dict(evidence=dict(
            supplier=dict(value='', verified=False),
            identity=dict(value='', verified=False),
        ))
        self.assertEqual(vendor_matches(run, vendors)['state'], 'insufficient_evidence')

    def test_multiple_similar_vendors_returns_ambiguous(self):
        from zamp_ap.review_ui import vendor_matches
        vendors = [
            dict(vendor_id='V1', legal_name='Bharat Stores LLP', identity_reference='29AAAAA0000A1Z5', status='approved'),
            dict(vendor_id='V2', legal_name='Bharat Stores Pvt Ltd', identity_reference='27BBBBB1111B1Z2', status='approved'),
        ]
        run = dict(evidence=dict(
            supplier=dict(value='BHARAT STORES', verified=False),
            identity=dict(value='24CCCCC2222C1Z9', verified=False),
        ))
        res = vendor_matches(run, vendors)
        self.assertEqual(res['state'], 'ambiguous')
        self.assertEqual(len(res['ambiguous_candidates']), 2)

    def test_suspended_vendor_name_only_or_ambiguous_returns_potential_suspension(self):
        from zamp_ap.review_ui import vendor_matches
        # Name-only match against suspended vendor (different GSTIN) -> potential_suspension, not definitive suspended.
        vendors = [
            dict(vendor_id='V1', legal_name='Krishna Marketing Pvt Ltd', identity_reference='24XKRCB6775B3Z8', status='suspended'),
        ]
        name_only = dict(evidence=dict(
            supplier=dict(value='KRISHNA MARKETING PVT LTD', verified=False),
            identity=dict(value='27DIFFR9999D1Z1', verified=False),
        ))
        res = vendor_matches(name_only, vendors)
        self.assertEqual(res['state'], 'potential_suspension')
        self.assertTrue(res['suspended_scan_unverified'])

        # Ambiguous scan matching both an approved and a suspended vendor -> potential_suspension.
        both = vendors + [dict(vendor_id='V2', legal_name='Krishna Marketing LLP', identity_reference='27DIFFR9999D1Z2', status='approved')]
        ambig = dict(evidence=dict(
            supplier=dict(value='KRISHNA MARKETING', verified=False),
            identity=dict(value='29OTHER1111E1Z5', verified=False),
        ))
        res2 = vendor_matches(ambig, both)
        self.assertEqual(res2['state'], 'potential_suspension')
        self.assertEqual(len(res2['ambiguous_candidates']), 2)

    def test_state3_suspended_vendor_detected_even_unverified(self):
        from tests.test_integrations import Integration
        from zamp_ap import app
        from zamp_ap.review_ui import vendor_matches

        flow = Integration()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        page = flow.flow.upload(42)
        rid = page.url.path.split('/')[-1]
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            state['data']['Vendors'][0].update(
                legal_name='Krishna Marketing Pvt Ltd',
                identity_reference='24XKRCB6775B3Z8',
                status='suspended',
            )
            run['evidence']['identity'].update(value='24XKRCB6775B3Z8', verified=False, page=1)
            run['evidence']['supplier'].update(value='KRISHNA MARKETING PVT LTD', verified=False, page=1)
            app.refresh(state)
            self.assertEqual(run['matched_vendor_status'], 'suspended')
            vm = vendor_matches(run, state['data']['Vendors'])
            self.assertEqual(vm['state'], 'suspended')
            self.assertTrue(vm['suspended_scan_unverified'])
            self.assertIn('Exact GSTIN (unverified scan)', vm['suspended_match_signals'])
            self.assertIn('Legal Name (unverified scan)', vm['suspended_match_signals'])
        page = flow.client.get(page.url)
        html = page.text
        self.assertIn('Suspended Vendor &mdash; KYC Hold', html)
        self.assertIn('Matched on', html)
        self.assertIn('Highlight on PDF', html)
        self.assertIn('Printed on Invoice', html)
        self.assertIn('Reject (Suspended Vendor)', html)
        self.assertIn('Escalate to Procurement', html)
        self.assertNotIn('Fix OCR Glitch', html)
        self.assertNotIn('Accept &amp; Verify Supplier', html)
        esc = flow.client.post(f'/claims/{rid}/escalate-suspended', data=flow.flow.form(page))
        self.assertEqual(esc.status_code, 200)
        with app.workspace(flow.sid) as (state, _):
            follow = state['runs'][rid]['followup']
            self.assertEqual(follow['to'], 'Procurement')
            self.assertEqual(follow['state'], 'dispatched')
            self.assertIn('unverified scan', follow['message'])

    def test_pending_onboarding_survives_refresh_and_reconciles_on_trusted_import(self):
        import copy
        from tests.test_integrations import Integration
        from zamp_ap import app, sources

        flow = Integration()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        page = flow.flow.upload(42)
        rid = page.url.path.split('/')[-1]
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            run['evidence']['identity'].update(value='27NEWCO1234F1Z5', verified=False, page=1)
            run['evidence']['supplier'].update(value='NEWCO SUPPLIES PVT LTD', verified=False, page=1)
            # Clear existing vendor's PO refs so this invoice represents a true unknown vendor (not a PO conflict).
            for i in range(1, int(run.get('count') or 0) + 1):
                if f'{i}.po' in run['evidence']:
                    run['evidence'][f'{i}.po'].update(value='', verified=False)
            start_count = len(state['data']['Vendors'])
            app.refresh(state)
        page = flow.client.get(page.url)
        self.assertIn('State 4 &middot; Unknown Vendor', page.text)
        self.assertIn('Request Onboarding', page.text)

        # Duplicate GSTIN already in Vendor Master must be rejected with 409.
        with app.workspace(flow.sid) as (state, _):
            dup_gst = state['data']['Vendors'][0]['identity_reference']
        dup = flow.client.post(f'/claims/{rid}/add-vendor', data=flow.flow.form(
            page, legal_name='Dup Vendor', identity_reference=dup_gst, page='1',
        ))
        self.assertEqual(dup.status_code, 409)

        # Request onboarding creates a SEPARATE pending record — Vendor Master & invoice stay untouched/blocked.
        res = flow.client.post(f'/claims/{rid}/add-vendor', data=flow.flow.form(
            page, legal_name='NewCo Supplies Pvt Ltd', identity_reference='27NEWCO1234F1Z5', page='1',
        ))
        self.assertEqual(res.status_code, 200)
        with app.workspace(flow.sid) as (state, _):
            self.assertEqual(len(state['data']['Vendors']), start_count)
            self.assertIn('27NEWCO1234F1Z5', state['pending_vendors'])
            run = state['runs'][rid]
            self.assertEqual(run['status'], 'Needs review')
            self.assertFalse(run['evidence']['supplier']['verified'])
            self.assertFalse(run['evidence']['identity']['verified'])

        page = flow.client.get(page.url)
        self.assertIn('Pending Procurement Approval', page.text)

        # Refreshing with a workbook that does NOT include the vendor preserves pending_vendors.
        with app.workspace(flow.sid) as (state, _):
            unchanged = copy.deepcopy(state['data'])
            sources.install(state, unchanged, 'refresh-no-newco.xlsx', trusted=True, provenance='workbook_import')
            self.assertIn('27NEWCO1234F1Z5', state['pending_vendors'])

        # Trusted Vendor Master import approving NewCo reconciles pending_vendors & triggers recheck.
        # Unresolved price/delivery issues MUST still keep the invoice blocked (Needs review).
        with app.workspace(flow.sid) as (state, _):
            updated = copy.deepcopy(state['data'])
            updated['Vendors'].append(dict(
                vendor_id='V-NEW-01', legal_name='NewCo Supplies Pvt Ltd',
                identity_reference='27NEWCO1234F1Z5', status='approved',
            ))
            sources.install(state, updated, 'approved-master.xlsx', trusted=True, provenance='workbook_import')
            app.refresh(state)
            self.assertNotIn('27NEWCO1234F1Z5', state['pending_vendors'])
            self.assertTrue(any(rv['identity_reference'] == '27NEWCO1234F1Z5' for rv in state['reconciled_vendors']))
            # Invoice remains blocked because no approved PO/GRN/verified reading cleared the other controls.
            self.assertEqual(state['runs'][rid]['status'], 'Needs review')

    def test_unit_trailing_period_nos_matches(self):
        from zamp_ap.rules import _norm_unit
        self.assertEqual(_norm_unit('NOS.'), 'NOS')
        self.assertEqual(_norm_unit(' pcs. '), 'PCS')
        self.assertNotEqual(_norm_unit('KG'), _norm_unit('PCS'))


    def test_supplier_pair_requires_unique_approved_same_page_match(self):
        from zamp_ap.review_ui import supplier_confirmation_page
        vendor = dict(legal_name='Bharat Stores LLP', identity_reference='ID1', status='approved')
        run = dict(status='Needs review', pages=2, evidence=dict(
            supplier=dict(value='BHARAT STORES LLP', page=1, verified=False),
            identity=dict(value='ID1', page=1, verified=False)))
        self.assertEqual(supplier_confirmation_page(run, [vendor]), 1)
        for vendors in ([], [vendor, vendor], [dict(vendor, status='suspended')],
                        [dict(vendor, legal_name='Other Ltd')], [dict(vendor, identity_reference='ID2')]):
            self.assertIsNone(supplier_confirmation_page(run, vendors))
        run['evidence']['supplier']['page'] = 2
        self.assertIsNone(supplier_confirmation_page(run, [vendor]))

