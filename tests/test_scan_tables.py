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
