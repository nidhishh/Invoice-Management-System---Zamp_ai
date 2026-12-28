import unittest
from PIL import Image, ImageDraw
from zamp_ap import tax_strip


class StripTests(unittest.TestCase):
    def test_preserve_sign_and_point(self):
        im=Image.new('L',(60,40),255)
        draw=ImageDraw.Draw(im)
        draw.rectangle((0,12,3,15),fill=0)
        draw.rectangle((12,16,19,18),fill=0)
        draw.rectangle((40,24,44,28),fill=0)
        tax_strip.despeckle(im,[20],40)
        self.assertEqual([im.getpixel(pt) for pt in [(1,13),(14,17),(41,26)]],[255,1,1])

    def test_ambiguous_or_missing_cell(self):
        for lines,valid in [(['5 690.00'],True), (['5 690.00-'],False),
                            (['5 69000'],False), (['6 690.00'],False), ([],False)]:
            item=dict(verified=False,value='5',page=1)
            fields=dict(count=1,evidence={'1.percent':item,'1.gross':{}})
            tax_strip._apply(fields,lines,[.5],.02,.6,.7)
            self.assertEqual(item['verified'],valid)
