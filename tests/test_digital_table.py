import unittest
from types import SimpleNamespace
from zamp_ap import reader


class DigitalTable(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(reader._normalize_date('29-10-2025'), '2025-10-29')
        self.assertIsNone(reader._normalize_date('03-04-2025'))

    def test_repeated_header_and_conflicting_ref(self):
        def page(ref):
            text = f"""Alpha Products Ltd
Supplier GSTIN: ABC
Invoice No: {ref}
HSN Description PO GRN UOM Qty Rate Basis GST % Gross
0123 Red wool PO-X R-X KG 3 20 excl 5% 63
Subtotal 60
Advance AX: 10"""
            return SimpleNamespace(extract_text=lambda: text)
        doc = SimpleNamespace(pages=[page('X1'), page('X2')])
        head, lines, extra = reader.local(doc)
        self.assertEqual(head['identity'][0], 'ABC')
        self.assertEqual(lines[1]['description'][:2], ('Red wool', 2))
        self.assertEqual(lines[0]['code'][0], '0123')
        self.assertIn('Conflicting invoice on page 2', extra)
        self.assertIn('Advance AX: 10', extra)
        self.assertFalse(reader.verify((head, lines, extra), [])['evidence']['1.code']['verified'])

    def test_signed_rounding_requires_one_matching_printed_amount(self):
        from tests.test_reliability import fixture
        from zamp_ap import rules
        for claims, ready in [(['Round Off: -0.36'], True),
                              (['Round Off: +0.36'], False),
                              (['Round Off: -0.36'] * 2, False)]:
            state, run = fixture()
            run['evidence']['gross']['value'] = '47199.64'
            run['components'] = claims
            run['ocr_rows'] = [dict(text='Round Off -0.36', page=1)]
            rules.refresh(state)
            self.assertEqual(run['status']=='Ready', ready)

    def test_billed_party_not_shipping(self):
        rows = [(1, 'GSTIN: 11ABCDE1234H5Z9', []), (1, 'Bill To:', []),
                (1, 'GSTIN: 22ABCDE1234H5Z9', [])]
        head = reader.parse_ocr(rows)[0]
        self.assertEqual(head['buyer'][0], '22ABCDE1234H5Z9')
        self.assertEqual(head['identity'][0], '11ABCDE1234H5Z9')
        rows.insert(2, (1, 'Ship To:', []))
        self.assertNotIn('buyer', reader.parse_ocr(rows)[0])

    def test_literal_quote_in_tesseract_output(self):
        from unittest.mock import patch
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.new('L', (100, 100)).save(buf, format='PNG')
        doc = SimpleNamespace(pages=[SimpleNamespace(extract_words=lambda: [])])
        tsv = b'left\ttop\twidth\theight\ttext\n0\t0\t1\t1\t"\n0\t20\t3\t2\tQty\n'
        with patch.object(reader.pdfplumber, 'open') as pdf, patch.object(
            reader, 'find_tesseract', return_value='tess'), patch.object(
            reader, 'render', return_value=buf.getvalue()), patch.object(
            reader.subprocess, 'run', return_value=SimpleNamespace(stdout=tsv)):
            pdf.return_value.__enter__.return_value = doc
            self.assertEqual(reader.independent(b'')[1][1], 'Qty')
