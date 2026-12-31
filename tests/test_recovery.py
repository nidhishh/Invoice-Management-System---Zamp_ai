from copy import deepcopy
from time import monotonic
from unittest import TestCase
from unittest.mock import patch
from tests.test_reliability import fixture
from zamp_ap import recovery, rules


class RecoveryTests(TestCase):
    def setUp(self):
        self.state, self.run = fixture()
        self.run.update(reader='Gemini',status='Processing')
        self.fields = {k:deepcopy(self.run[k]) for k in ('count','evidence','components')}
        self.fields['evidence']['1.description']['verified']=False

    def resolve(self):
        recovery.resolve(self.state,self.run,b'',self.fields,[],self.run['ocr_rows'],monotonic()+30)
        self.assertFalse(self.state['posted'])
        self.assertFalse(self.state.get('outbox'))

    def test_rescan_then_stop(self):
        def crop(raw,fields,rows,deadline,**kwargs):
            if kwargs.get('render_scale'):
                fields['evidence']['1.description']['verified']=True
        with patch.object(recovery.line_crops,'recover',side_effect=crop) as tool, patch.object(
                recovery.tax_strip,'recover'):
            self.resolve()
        self.assertEqual(tool.call_count,2)
        self.assertFalse(self.fields['recovery_steps'][-1]['remaining'])
        self.assertEqual(self.run['status'],'Processing')

    def test_conflict_stays_open(self):
        def crop(raw,fields,rows,deadline,**kwargs):
            fields['evidence']['1.description']['verified']=True
            fields['components'].append('Conflicting GST readings')
        with patch.object(recovery.line_crops,'recover',side_effect=crop), patch.object(
                recovery.summary_crops,'recover'):
            self.resolve()
        self.assertIn('Additional component',self.fields['recovery_steps'][-1]['remaining'])

    def test_timeout_stays_open(self):
        with patch.object(recovery.line_crops,'recover',side_effect=TimeoutError):
            self.resolve()
        self.run.update(self.fields,status='Needs review')
        rules.refresh(self.state)
        self.assertEqual(self.run['status'],'Needs review')
        self.assertEqual(self.fields['recovery_steps'][0]['result'],'unavailable')

    def test_crop_cannot_clear_register_collision(self):
        self.run['id_pools']={'identity':['SYN-MD01','SYN-MDO1']}
        self.fields['evidence']['identity'].update(value='SYN-MD01',verified=False)
        def read(raw,fields,rows,deadline):
            fields['evidence']['identity']['verified']=True
        with patch.object(recovery.gstin_ocr,'recover',side_effect=read) as crop:
            self.resolve()
            crop.assert_called_once()
        self.assertFalse(self.fields['evidence']['identity']['verified'])

    def test_photo_box_maps_back_to_paper(self):
        from PIL import Image, ImageDraw
        from zamp_ap import reader
        im=Image.new('L',(400,500),255)
        self.assertIsNone(reader._paper_corners(im))
        draw=ImageDraw.Draw(im)
        draw.rectangle((12,12,388,488),fill=20)
        draw.polygon([(40,63),(57,438),(361,442),(350,42)],fill=235)
        quad=reader._paper_corners(im)
        self.assertTrue(quad)
        f=dict(page=1,box=[0,0,1,1])
        reader.restore_photo_boxes(dict(evidence={'identity':f}),[],{1:quad})
        for actual,expected in zip(f['box'],(.10,.084,.903,.884)):
            self.assertAlmostEqual(actual,expected,delta=.01)

    def test_skip_existing_review(self):
        self.run['status']='Needs review'
        self.fields['evidence']['1.description']['quote']='Reviewer transcription'
        with patch.object(recovery.line_crops,'recover') as tool:
            self.resolve()
            tool.assert_not_called()
