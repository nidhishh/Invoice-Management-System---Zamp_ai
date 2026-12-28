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
