import unittest
from PIL import Image, ImageDraw
from zamp_ap import reader


class TableEvidence(unittest.TestCase):
    def test_grid_filter(self):
        image = Image.new("L", (300, 180), "white")
        draw = ImageDraw.Draw(image)
        draw.line((5, 50, 290, 50), fill=0)
        draw.rectangle((20, 80, 26, 95), fill=0)
        clean = reader.remove_grid(image)
        self.assertEqual(clean.getpixel((100, 50)), 255)
        self.assertEqual(clean.getpixel((23, 85)), 0)

    def read_line(self, tax):
        def row(y, words):
            return (1, " ".join(words), [(word, [i/10, y, i/10+.04, y+.01])
                                        for i, word in enumerate(words)])
        rows = [row(.2, "Description Qty Unit Rate Taxable GST% IGST".split()),
                row(.3, ["Bag", "4", "BAG", "50", "200", "5", tax])]
        line = {k: (v, 1, rows[1][1]) for k, v in
                dict(qty="4", unit="BAG", rate="50", gross="200", percent="5").items()}
        return reader.verify(({}, [line], []), rows)["evidence"]

    def test_taxable_column(self):
        e = self.read_line("10.00")
        self.assertEqual(e["1.unit"]["box"][0], .2)
        self.assertEqual(e["1.gross"]["amount_kind"], "taxable")
        self.assertEqual(e["1.gross"]["line_taxes"], {"IGST": "10.00"})
        self.assertFalse(self.read_line("10:00")["1.gross"]["line_taxes"])

    def test_comma_split_lakh_amount_and_tax_cells(self):
        # Verify reader.locate() and taxable_evidence() reassemble tight comma-split OCR boxes
        # (e.g. "1,76," + "766.00" and "15," + "908.94") while rejecting noisy or unrelated splits.
        header = (1, "Description Qty Unit Rate Taxable GST% CGST SGST", [
            ("Description", [0.05, 0.2, 0.20, 0.21]),
            ("Qty",         [0.25, 0.2, 0.29, 0.21]),
            ("Unit",        [0.32, 0.2, 0.37, 0.21]),
            ("Rate",        [0.42, 0.2, 0.50, 0.21]),
            ("Taxable",     [0.54, 0.2, 0.66, 0.21]),
            ("GST%",        [0.69, 0.2, 0.74, 0.21]),
            ("CGST",        [0.77, 0.2, 0.85, 0.21]),
            ("SGST",        [0.88, 0.2, 0.96, 0.21]),
        ])
        good_row = (1, "Server 3 PCS 58,922.00] 1,76, 766.00 18 |15, 908.94 |15, 908.94", [
            ("Server",     [0.05, 0.3, 0.16, 0.31]),
            ("3",          [0.26, 0.3, 0.28, 0.31]),
            ("PCS",        [0.33, 0.3, 0.37, 0.31]),
            ("58,922.00]", [0.42, 0.3, 0.50, 0.31]),
            ("1,76,",      [0.54, 0.3, 0.59, 0.31]),
            ("766.00",     [0.595, 0.3, 0.655, 0.31]),
            ("18",         [0.70, 0.3, 0.73, 0.31]),
            ("|15,",       [0.77, 0.3, 0.80, 0.31]),
            ("908.94",     [0.805, 0.3, 0.85, 0.31]),
            ("|15,",       [0.88, 0.3, 0.91, 0.31]),
            ("908.94",     [0.915, 0.3, 0.96, 0.31]),
        ])
        line = {k: (v, 1, good_row[1]) for k, v in dict(
            description="Server", qty="3", unit="PCS", rate="58922.00", gross="176766.00", percent="18"
        ).items()}
        e = reader.verify(({}, [line], []), [header, good_row])["evidence"]
        self.assertTrue(e["1.rate"]["verified"])
        self.assertTrue(e["1.gross"]["verified"])
        self.assertEqual(e["1.gross"]["amount_kind"], "taxable")
        self.assertEqual(e["1.gross"]["line_taxes"], {"CGST": "15908.94", "SGST": "15908.94"})
        # Corrupted speckle ("$08.94") inside a split tax column must still fail safely.
        bad_cells = list(good_row[2])
        bad_cells[8] = ("$08.94", bad_cells[8][1])
        bad_row = (1, good_row[1], bad_cells)
        e_bad = reader.verify(({}, [line], []), [header, bad_row])["evidence"]
        self.assertEqual(e_bad["1.gross"]["line_taxes"], {})
