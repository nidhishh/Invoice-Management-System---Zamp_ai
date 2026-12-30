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
        # Verify offline sheet ingestion eval passes all 5 messy workbooks (including 'Row Status' = Cancelled)
        # with zero downstream AP decision flips.
        from scripts.eval_sheets import evaluate as evaluate_sheets
        summary, results = evaluate_sheets(live=False)
        self.assertEqual(summary['workbooks_passed'], '5 / 5', f'Sheet eval failed: {results}')
        self.assertEqual(summary['downstream_flip_count'], 0)


