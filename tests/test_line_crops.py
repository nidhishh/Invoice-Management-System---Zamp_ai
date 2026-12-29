import unittest

from PIL import Image, ImageDraw

from zamp_ap import line_crops


class TableCells(unittest.TestCase):
    def setUp(self):
        self.rows = [
            ['Description', 'HSN', 'Qty', 'UOM', 'Rate', 'Taxable', 'GST%', 'IGST'],
            ['Red cloth', '0101', '10', 'KG', '150.00', '1,500.00', '5', '75.00'],
        ]
        values = dict(description='Red cloth', code='0101', qty='10', unit='KG',
                      rate='150.00', gross='1500.00', percent='5')
        self.evidence = {'1.'+k: dict(value=v, page=1, verified=False) for k, v in values.items()}
        self.fields = dict(evidence=self.evidence, components=[])

    def apply(self):
        line_crops._apply(self.fields, self.rows, range(0, 900, 100), [0, 50, 100], 800, 100)

    def test_projection(self):
        img = Image.new('L', (900, 200), 255)
        draw = ImageDraw.Draw(img)
        for x in range(50, 900, 100):
            draw.line((x, 40, x, 140), fill=50)
        for y in (40, 90, 140):
            draw.line((50, y, 850, y), fill=50)
        self.assertEqual(line_crops._grid(img, 65, 1), (list(range(50, 900, 100)), [40, 90, 140]))
        self.assertIsNone(line_crops._grid(img, 65, 2))

    def test_exact_values_and_conflicting_taxes(self):
        self.apply()
        self.assertTrue(all(v['verified'] for v in self.evidence.values()))
        gross = self.evidence['1.gross']
        self.assertEqual(gross['amount_kind'], 'taxable')
        self.assertEqual(gross['line_taxes'], {'IGST': '75.00'})
        self.rows[1][-1] = '70.00'
        self.apply()
        self.assertTrue(self.fields['components'])
        self.assertEqual(gross['line_taxes'], {'IGST': '75.00'})

    def test_wrong_row_or_header(self):
        for i, j, value in [(1, 1, '0102'), (0, 5, 'Total'), (0, 7, 'SGST')]:
            previous = self.rows[i][j]
            self.rows[i][j] = value
            self.apply()
            self.assertFalse(any(v['verified'] for v in self.evidence.values()))
            self.rows[i][j] = previous

    def test_no_tax_guessing(self):
        self.rows[1][-1] = '7S.00'
        self.apply()
        self.assertEqual(self.evidence['1.gross']['line_taxes'], {})

    def test_indian_lakh_comma_space_amounts(self):
        # Tesseract frequently inserts one space after a comma in Indian lakh amounts ("1,76, 766.00").
        self.assertEqual(line_crops._amount('1,76, 766.00'), '176766.00')
        self.assertEqual(line_crops._amount('15, 908.94'), '15908.94')
        # Malformed internal spaces, colons, or letter speckles must still be rejected.
        self.assertIsNone(line_crops._amount('1,7 6.00'))
        self.assertIsNone(line_crops._amount('0:31'))
        self.assertIsNone(line_crops._amount('7S.00'))
        self.rows = [
            ['Description', 'HSN', 'Qty', 'UOM', 'Rate', 'Taxable', 'GST%', 'CGST', 'SGST'],
            ['Server rack', '8471', '3', 'PCS', '58,922.00', '1,76, 766.00', '18', '15, 908.94', '15, 908.94'],
        ]
        values = dict(description='Server rack', code='8471', qty='3', unit='PCS',
                      rate='58922.00', gross='176766.00', percent='18')
        self.evidence = {'1.'+k: dict(value=v, page=1, verified=False) for k, v in values.items()}
        self.fields = dict(evidence=self.evidence, components=[])
        line_crops._apply(self.fields, self.rows, range(0, 1000, 100), [0, 50, 100], 900, 100)
        self.assertTrue(self.evidence['1.gross']['verified'])
        self.assertEqual(self.evidence['1.gross']['line_taxes'], {'CGST': '15908.94', 'SGST': '15908.94'})
