import unittest

from zamp_ap.summary_crops import _accept


class SummaryCrops(unittest.TestCase):
    def test_independent_labels_and_amounts(self):
        self.assertTrue(_accept('cost Rs. 1,700.98', 'CGST Rs. 1,700.98'))
        self.assertTrue(_accept(', Round Off Rs. -0.20', 'Round Off Rs. -0.20'))
        self.assertTrue(_accept('IGST oe Rs. 8,000.00', 'IGST Rs. 8000.00'))

    def test_conflicts_and_invalid_money(self):
        for original, candidate in [
            ('CGST 200.00', 'SGST 200.00'),
            ('CGST 200.00', 'CGST 200.01'),
            ('CGST 200.00', 'CGST 200:00'),
            ('Round Off 0:31', 'Round Off 0.31'),
            ('Round Off -0.31', 'Round Off 0.31'),
            ('Freight Rs. 900.00', 'IGST Rs. 900.00'),
            ('SGST 100.00', 'SGST 100.00 GP'),
        ]:
            with self.subTest(original=original, candidate=candidate):
                self.assertFalse(_accept(original, candidate))
