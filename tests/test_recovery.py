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

    def test_skip_existing_review(self):
        self.run['status']='Needs review'
        self.fields['evidence']['1.description']['quote']='Reviewer transcription'
        with patch.object(recovery.line_crops,'recover') as tool:
            self.resolve()
            tool.assert_not_called()
