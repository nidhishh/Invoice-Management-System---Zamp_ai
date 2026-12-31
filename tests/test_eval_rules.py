import unittest
from unittest.mock import patch

from scripts.eval_rules import build_cases, evaluate, upper_95_bound, READY, HOLD


class RulesEvalTests(unittest.TestCase):
    def test_rules_eval_has_over_300_bad_cases_and_under_1pct_95ci_bound(self):
        cases = build_cases()
        # Verify statistical sample size: >= 300 independent bad cases needed for <1% 95% upper bound.
        summary, results, failures = evaluate(cases)
        self.assertGreaterEqual(summary['bad_cases'], 300)
        self.assertEqual(summary['false_clearance_count'], 0, f'Unexpected false clearances: {failures[:5]}')
        self.assertEqual(summary['false_hold_count'], 0, f'Unexpected false holds: {failures[:5]}')
        self.assertLess(summary['false_clearance_upper_95_pct'], 1.0)
        self.assertEqual(failures, [])

    def test_upper_95_bound_matches_rule_of_three_math(self):
        # 0 / 10 leaves ~25.9% upper bound; 0 / 300 drops below 1.0%.
        self.assertAlmostEqual(upper_95_bound(0, 10), 0.2589, places=3)
        self.assertLess(upper_95_bound(0, 300), 0.01)

    def test_weakened_rule_is_caught_as_false_clearance(self):
        # Prove the harness itself catches a weakened price tolerance rule immediately.
        cases = [c for c in build_cases() if c['name'].startswith('Rate breach +2.01%')][:1]
        self.assertEqual(len(cases), 1)
        from zamp_ap import rules
        with patch.object(rules, 'within', return_value=True):
            summary, _, failures = evaluate(cases)
        self.assertEqual(summary['false_clearance_count'], 1)
        self.assertTrue(failures[0]['false_clear'])

    def test_vendor_split_leakage_and_hold_attribution(self):
        from scripts.eval_gemini import check_vendor_split_leakage
        from scripts.eval_ap import diagnose_hold
        leaked = check_vendor_split_leakage({
            'a.pdf': dict(vendor='V1', split='dev'),
            'b.pdf': dict(vendor='V1', split='test'),
            'c.pdf': dict(vendor='V2', split='test'),
        })
        self.assertEqual(leaked, ['V1'])
        self.assertEqual(diagnose_hold({'status': HOLD, 'checks': [{'name': 'Reading · 1.rate', 'ok': None}],
                                        'evidence': {'1.rate': {'value': '1000'}}}), 'ocr_grounding')
        self.assertEqual(diagnose_hold({'status': HOLD, 'checks': [{'name': 'Line 1 · Taxable value and GST', 'ok': False}]}), 'tax_basis')

    def test_sheet_eval_catches_row_status_cancellation_and_decoy_received_qty(self):
        # Verify offline sheet ingestion eval passes all 6 messy workbooks (including 'Row Status' = Cancelled,
        # decoy received qty, and tricky near-miss competing columns) with zero downstream AP decision flips.
        from scripts.eval_sheets import evaluate as evaluate_sheets
        summary, results = evaluate_sheets(live=False)
        self.assertEqual(summary['workbooks_passed'], '6 / 6', f'Sheet eval failed: {results}')
        self.assertEqual(summary['downstream_flip_count'], 0)

    def test_local_first_rejects_ambiguous_columns_and_skips_gemini_on_standard_or_junk_files(self):
        from scripts.eval_sheets import make_xlsx, make_csv
        from zamp_ap import sheet_agent

        # 1. Two competing Accepted Qty columns MUST raise an ambiguity error offline instead of guessing column 1.
        ambig_wb = make_xlsx({
            'Suppliers': [['Vendor ID', 'Legal Name', 'GSTIN', 'Status'],
                          ['V1', 'Meridian Drives Pvt Ltd', 'SYN-MD01', 'approved']],
            'PO Master': [['PO #', 'Line', 'Vendor', 'Buyer', 'SKU', 'Description', 'Unit',
                           'Ordered Qty', 'Net Rate', 'GST %', 'Gross Limit', 'Currency', 'Version'],
                          ['PO-A', '1', 'V1', 'B-01', 'MTR-10', 'Motor', 'EA', '10', '1000', '18', '11800', 'INR', '1']],
            'Receipts': [['GRN #', 'GRN Line', 'PO #', 'PO Line', 'Accepted Qty', 'Good Qty', 'Unit', 'Received Date'],
                         ['R-A', '1', 'PO-A', '1', '10', '8', 'EA', '2026-12-10']],
        })
        with self.assertRaisesRegex(ValueError, 'Ambiguous columns'):
            sheet_agent.ingest({'ambig.xlsx': ambig_wb}, posted=())

        # 2. Standard messy workbook resolves local-first ($0) with ZERO calls to _gemini_plan even when Gemini is ready.
        clean_messy = make_xlsx({
            'Suppliers': [['Vendor ID', 'Legal Name', 'GSTIN', 'Status'],
                          ['V1', 'Meridian Drives Pvt Ltd', 'SYN-MD01', 'approved']],
            'PO Master': [['PO #', 'Line', 'Vendor', 'Buyer', 'SKU', 'Description', 'Unit',
                           'Ordered Qty', 'Unit Rate', 'GST %', 'Extended Line Total', 'Currency', 'Version'],
                          ['PO-A', '1', 'V1', 'B-01', 'MTR-10', 'Motor', 'EA', '10', '1000', '18', '11800', 'INR', '1']],
            'Receipts': [['GRN #', 'GRN Line', 'PO #', 'PO Line', 'Gross Received Qty', 'Accepted Qty', 'UOM', 'Received Date'],
                         ['R-A', '1', 'PO-A', '1', '12', '10', 'EA', '2026-12-10']],
        })
        with patch.object(sheet_agent, '_gemini_ready', return_value=True), \
             patch.object(sheet_agent, '_gemini_plan', side_effect=AssertionError('Gemini must not run')) as gem:
            data, report = sheet_agent.ingest({'messy.xlsx': clean_messy}, posted=())
            self.assertEqual(data['Receipts'][0]['counted_qty'], '10')
            self.assertEqual(report['engine'], 'Deterministic Sheet Mapper')
            gem.assert_not_called()

        # 3. Header + 1 bad 1-cell row (or bare 1-line CSV) fails locally with ZERO billable Gemini calls.
        junk_csv = make_csv([['ColA', 'ColB', 'ColC'], ['only_one_cell']])
        with patch.object(sheet_agent, '_gemini_ready', return_value=True), \
             patch.object(sheet_agent, '_gemini_plan', side_effect=AssertionError('Gemini must not run')) as gem:
            with self.assertRaises(ValueError):
                sheet_agent.ingest({'bad.csv': junk_csv}, posted=())
            gem.assert_not_called()


