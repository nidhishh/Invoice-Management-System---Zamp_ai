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
                    self.assertEqual(vm['exact_unverified_field'], pending)
                    top = vm['candidates'][0]
                    self.assertTrue(top['is_exact_id'])
                    self.assertEqual(top['hint'], 'Matches vendor register · confirm PDF reading')
                html = flow.client.get(page.url).text
                self.assertIn('Confirm supplier reading on PDF', html)
                label = 'GSTIN' if pending == 'identity' else 'supplier name'
                self.assertIn(f'I verified the {label} on the PDF', html)
                self.assertIn(f'name="field" value="{pending}"', html)
                self.assertNotIn('Supplier could not be matched', html)
                self.assertNotIn('GSTIN differs', html)
                self.assertNotIn('Possible GSTIN or name typo detected', html)
                self.assertIn(f'data-pick-field="{pending}" data-pick-exact="1"', html)
                self.assertRegex(html, f'<option value="{pending}"[^>]* selected>')
                self.assertIn('name="confirmed" required data-sv-confirm>', html)

    def test_verify_supplier_panel_uses_delegated_toggle(self):
        from pathlib import Path
        js = Path('static/app.js').read_text(encoding='utf-8')
        tpl = Path('templates/review.html').read_text(encoding='utf-8')
        self.assertIn('id="supplier-verify-panel"', tpl)
        self.assertIn('data-supplier-panel', tpl)
        self.assertIn("b.matches('[data-supplier-panel]')", js)
        self.assertIn("b.matches('[data-pick-gstin]')", js)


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
