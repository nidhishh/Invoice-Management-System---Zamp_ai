import io
import time
import unittest
from unittest.mock import patch
from PIL import Image
from zamp_ap import gstin_ocr as gst


class GSTINCrops(unittest.TestCase):
    def setUp(self):
        self.seller = '01ABCDE1234F1Z2'
        self.buyer = '22XYZGH5678L3ZT'
        self.rows = [
            (1, 'GSTIN:', [('GSTIN:', [.1, .1, .15, .11])]),
            (1, 'O1ABCDE1234F1Z2', [('O1ABCDE1234F1Z2', [.16, .1, .3, .11])]),
            (1, 'Bill To:', []),
            (1, 'GSTIN: '+self.buyer, [('GSTIN:', [.1, .2, .15, .21]),
                                       (self.buyer, [.16, .2, .3, .21])])]
        self.field = dict(value=self.seller, page=1, verified=False)
        self.fields = dict(evidence=dict(identity=self.field))

    def test_ambiguous_roles(self):
        self.assertEqual(set(gst._regions(self.rows)), {'identity', 'buyer'})
        for extra in [(1, 'Ship To:', []), self.rows[0], self.rows[2], self.rows[3]]:
            self.assertFalse(gst._regions(self.rows+[extra]))

    def test_exact_crop_only_and_preserve_conflicts(self):
        buf = io.BytesIO()
        Image.new('L', (300, 300)).save(buf, format='PNG')
        with patch.object(gst.reader, 'find_tesseract', return_value='tess'), patch.object(
                gst.reader, 'render'), patch.object(gst.reader, 'preprocess_scan',
                return_value=(buf.getvalue(), 0)), patch.object(gst, '_read') as read:
            read.return_value = self.buyer
            gst.recover(b'', self.fields, self.rows, time.monotonic()+10)
            self.assertFalse(self.field['verified'])
            read.return_value = self.seller
            gst.recover(b'', self.fields, self.rows, time.monotonic()+10)
            self.assertTrue(self.field['verified'])
            self.assertEqual(self.field['original_ocr'], 'O1ABCDE1234F1Z2')
            self.field['verified'] = False
            self.rows[1][2][0] = ('01ABCDE1234F1Z3', [.16, .1, .3, .11])
            gst.recover(b'', self.fields, self.rows, time.monotonic()+10)
            self.assertFalse(self.field['verified'])

    def test_expired_budget(self):
        with patch.object(gst.reader, 'render') as render:
            gst.recover(b'', self.fields, self.rows, time.monotonic()-1)
            render.assert_not_called()
            self.assertFalse(self.field['verified'])
