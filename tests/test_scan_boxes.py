import unittest
from unittest.mock import patch
from zamp_ap import reader


def row(page, y, text):
    return page, text, [(word, [i/10, y, i/10+.07, y+.01])
                        for i, word in enumerate(text.split())]


def fields(page, **values):
    return {k: (v, page, '') for k, v in values.items()}


class ScanBoxes(unittest.TestCase):
    def setUp(self):
        self.header = fields(1, supplier='Star Steel Ltd', identity='SYN-MD01', buyer='BUY-11',
                             invoice='INV-55', date='2026-04-19', net='200', gross='210', tax='10')
        self.line = fields(2, code='3300', description='Steel Rods', qty='4', unit='PCS',
                           rate='50', gross='200', percent='5', po='PO-32', receipt='GRN-32')
        self.rows = [
            row(1, .1, 'Star Steel Ltd'),
            row(1, .2, 'Supplier SYN-MD01'),
            row(1, .3, 'Buyer BUY-11'),
            row(1, .4, 'Invoice INV-55 Date 19/04/2026'),
            row(1, .5, 'PO: PO-32 GRN: GRN-32'),
            row(2, .1, '# Description . HSN Qty Unit Rate Taxable GST%'),
            row(2, .2, '1 Steel Rods 3300 4 PCS 50 200 5%'),
            row(2, .3, 'Taxable Value 200'),
            row(2, .4, 'Tax 10'),
            row(2, .5, 'Grand Total 210'),
        ]

    def read(self, **kwargs):
        return reader.verify_scan((self.header, [self.line], []), 2,
                                  scan_ocr={'rows': self.rows}, **kwargs)

    def test_physical_page_and_precise_cells(self):
        evidence = self.read()['evidence']
        for key, r, start, end in [
            ('supplier', 0, 0, 2), ('identity', 1, 1, 1), ('buyer', 2, 1, 1),
            ('invoice', 3, 1, 1), ('date', 3, 3, 3), ('1.po', 4, 1, 1), ('1.receipt', 4, 3, 3),
            ('1.description', 6, 1, 2), ('1.code', 6, 3, 3), ('1.qty', 6, 4, 4),
            ('1.unit', 6, 5, 5), ('1.rate', 6, 6, 6), ('1.gross', 6, 7, 7),
            ('1.percent', 6, 8, 8), ('net', 7, 2, 2), ('tax', 8, 1, 1), ('gross', 9, 2, 2)
        ]:
            with self.subTest(key=key):
                page, _, cells = self.rows[r]
                self.assertTrue(evidence[key]['verified'])
                self.assertEqual(evidence[key]['page'], page)
                self.assertEqual(evidence[key]['box'], cells[start][1][:2]+cells[end][1][2:])

    def test_unverified_or_synthetic_text_never_produces_boxes(self):
        ev = self.read(known_vendors=('SYN-MD01', 'SYN-MDO1'))['evidence']
        self.assertFalse(ev['identity']['verified'])
        self.assertIsNone(ev['identity']['box'])
        legacy = reader.verify_scan((self.header, [], []), 1, header_ocr='Supplier SYN-MD01')
        self.assertIsNone(legacy['evidence']['identity']['box'])
        blank = reader.verify_scan((self.header, [self.line], []), 2, scan_ocr={'rows': []})
        self.assertFalse(any(f['verified'] or f['box'] for f in blank['evidence'].values()))

    def test_grid_only_fallback_anchors_the_physical_cell(self):
        grid = [['HSN', 'Qty', 'Rate', 'Gross'], ['3300', '4', '50', '200']]
        self.rows[6] = row(2, .2, '1 Steel Rods 3300 4 PCS unreadable 200 5%')
        with patch.object(reader, '_ruled_table_cells',
                          return_value=(grid, [.2, .3, .4, .5, .6], [.1, .15, .25])):
            result = reader.verify_scan((self.header, [self.line], []), 2,
                                        scan_ocr={'rows': self.rows, 'clean_pages': {2: b'grid'}})
        rate = result['evidence']['1.rate']
        self.assertEqual(rate['source'], 'Ruled cell OCR + Gemini')
        self.assertEqual(rate['page'], 2)
        self.assertEqual(rate['box'], [.4, .15, .5, .25])

    def test_retag_after_blind_recovery_preserves_tax_cells(self):
        self.rows[6] = row(2, .2, '1 Steel Rods 3300 4 PCS unreadable 200 5%')
        result = self.read()
        gross = result['evidence']['1.gross']
        self.assertNotIn('amount_kind', gross)
        result['evidence']['1.rate']['verified'] = True
        gross['line_taxes'] = {'IGST': '10.00'}
        reader.tag_scan_taxable(result, self.rows)
        self.assertEqual(gross['amount_kind'], 'taxable')
        self.assertEqual(gross['line_taxes'], {'IGST': '10.00'})
