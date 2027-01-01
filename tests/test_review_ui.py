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

    def test_state1_email_supplier_when_unreadable(self):
        from tests.test_integrations import Integration
        from zamp_ap import app

        flow = Integration()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        page = flow.flow.upload(42)
        rid = page.url.path.split('/')[-1]
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            run['evidence']['identity'].update(value='24WJJCK9394K1ZO', verified=False, page=1)
            run['evidence']['supplier'].update(value='KAVERI & SONS LLP', verified=False, page=1)
            app.refresh(state)
        page = flow.client.get(page.url)
        res = flow.client.post(f'/claims/{rid}/verify-supplier-email', data=flow.flow.form(page))
        self.assertEqual(res.status_code, 200)
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            self.assertIsNotNone(run.get('requested'))
            self.assertEqual(run['followup']['to'], 'Supplier')
            self.assertEqual(run['followup']['state'], 'dispatched')

    def test_state2_multi_identifier_diff_and_auto_reject(self):
        from zamp_ap.review_ui import vendor_matches
        vendors = [
            dict(vendor_id='V2', legal_name='Bharat Stores LLP', identity_reference='29KFCCU4152P9Z0', status='approved'),
        ]
        # Blurry unverified scan with mismatch must NOT falsely trigger auto-reject.
        blurry_run = dict(
            evidence=dict(
                supplier=dict(value='BHARAT STORES LLP', verified=False),
                identity=dict(value='29KFCCU4152P9ZO', verified=False),
            ),
            checks=[dict(name='Line 1 · Net price', ok=False, detail='Price mismatch')],
        )
        res_blurry = vendor_matches(blurry_run, vendors)
        self.assertEqual(res_blurry['state'], 'mismatch')
        self.assertFalse(res_blurry['auto_reject'])

        # Strictly verified >2 mismatches (legal name + GSTIN + line price) MUST trigger auto_reject=True.
        bad_run = dict(
            evidence=dict(
                supplier=dict(value='BHARAT TRADERS LLP', verified=True),
                identity=dict(value='29KFCCU4152P9ZZ', verified=True),
            ),
            checks=[
                dict(name='Line 1 · Net price', ok=False, detail='₹5000 extra'),
                dict(name='Receipt R1 / 1', ok=False, detail='Short by 4 PCS'),
            ],
        )
        res_bad = vendor_matches(bad_run, vendors)
        self.assertEqual(res_bad['state'], 'mismatch')
        self.assertGreater(res_bad['mismatch_count'], 2)
        self.assertTrue(res_bad['auto_reject'])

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
        # Escalating sends the match evidence to Procurement instead of forcing a blind rejection.
        esc = flow.client.post(f'/claims/{rid}/escalate-suspended', data=flow.flow.form(page))
        self.assertEqual(esc.status_code, 200)
        with app.workspace(flow.sid) as (state, _):
            follow = state['runs'][rid]['followup']
            self.assertEqual(follow['to'], 'Procurement')
            self.assertEqual(follow['state'], 'dispatched')
            self.assertIn('unverified scan', follow['message'])

    def test_state4_add_to_vendor_master_and_duplicate_guard(self):
        from tests.test_integrations import Integration
        from zamp_ap import app

        flow = Integration()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        page = flow.flow.upload(42)
        rid = page.url.path.split('/')[-1]
        with app.workspace(flow.sid) as (state, _):
            run = state['runs'][rid]
            run['evidence']['identity'].update(value='27NEWCO1234F1Z5', verified=False, page=1)
            run['evidence']['supplier'].update(value='NEWCO SUPPLIES PVT LTD', verified=False, page=1)
            start_ver = state['version']
            start_count = len(state['data']['Vendors'])
            app.refresh(state)
        page = flow.client.get(page.url)
        self.assertIn('State 4 &middot; Unknown Vendor', page.text)
        self.assertIn('Add into Vendor Master', page.text)

        # Duplicate GSTIN already in register must be rejected with 409 (require() conflict guard).
        with app.workspace(flow.sid) as (state, _):
            dup_gst = state['data']['Vendors'][0]['identity_reference']
        dup = flow.client.post(f'/claims/{rid}/add-vendor', data=flow.flow.form(
            page, legal_name='Dup Vendor', identity_reference=dup_gst, page='1',
        ))
        self.assertEqual(dup.status_code, 409)

        # Fresh unknown vendor succeeds, appends to Vendor Master, bumps version, and creates verified child revision.
        res = flow.client.post(f'/claims/{rid}/add-vendor', data=flow.flow.form(
            page, legal_name='NewCo Supplies Pvt Ltd', identity_reference='27NEWCO1234F1Z5', page='1',
        ))
        self.assertEqual(res.status_code, 200)
        with app.workspace(flow.sid) as (state, _):
            self.assertEqual(len(state['data']['Vendors']), start_count + 1)
            self.assertGreater(state['version'], start_ver)
            child_id = state['runs'][rid]['child']
            revised = state['runs'][child_id]
            self.assertTrue(revised['evidence']['supplier']['verified'])
            self.assertTrue(revised['evidence']['identity']['verified'])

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

