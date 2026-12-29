import unittest
from copy import deepcopy
from tests.test_reliability import fixture
from zamp_ap import rules, review_ui


class TaxableValues(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state, cls.record = fixture()

    def make(self, split=False):
        state, run = deepcopy((self.state, self.record))
        for i, amount in [(1, 30000), (2, 10000)]:
            taxes = {'CGST': str(amount*9//100), 'SGST': str(amount*9//100)} if split else {'IGST': str(amount*18//100)}
            run['evidence'][f'{i}.gross'].update(value=str(amount), amount_kind='taxable', line_taxes=taxes)
            run['evidence'][f'{i}.rate']['value'] = '1000'
            run['evidence'][f'{i}.basis'].update(value='', verified=False)
        run['evidence']['tax'].update(value='', verified=False)
        parts = ['CGST 3600', 'SGST 3600'] if split else ['IGST 7200']
        run['components'] = [x+' (page 1)' for x in parts]
        header = 'HSN Description Qty Rate Taxable GST% ' + ('CGST SGST' if split else 'IGST')
        run['ocr_rows'] = [dict(page=1,text=text) for text in [header]+parts]
        return state, run

    def test_split_tax_summary_and_unverified_rate(self):
        state, run = self.make(True)
        rules.refresh(state)
        self.assertEqual(review_ui.amount_summary(run)[1], ('CGST + SGST','\u20b97,200.00','Verified'))
        run['evidence']['1.rate']['verified'] = False
        rules.refresh(state)
        self.assertEqual(review_ui.amount_summary(run)[1][2], 'Check line amounts')
        self.assertIn('Line 1 unit rate', review_ui.reading_issues(run))
        self.assertEqual(run['status'], 'Needs review')

    def test_unconfirmed_tax_components_are_visible_without_clearance(self):
        state, run = self.make(True)
        run['ocr_rows'] = []
        rules.refresh(state)
        rows = review_ui.amount_summary(run)
        self.assertIn(('CGST','\u20b93,600.00','Unverified'),rows)
        self.assertIn(('SGST','\u20b93,600.00','Unverified'),rows)
        self.assertEqual(run['status'],'Needs review')

    def test_independent_tax_and_amounts(self):
        for split in (True, False):
            state, run = self.make(split)
            rules.refresh(state)
            self.assertEqual(run['status'], 'Ready')
            self.assertEqual(run['due_paise'], 4720000)
            self.assertEqual(run['evidence']['1.gross']['value'], '30000')
            self.assertFalse(run['evidence']['1.basis']['verified'])
            self.assertEqual(run['alloc'][0]['gross'], '35400')

    def test_unverified_or_conflicting_cells(self):
        for field, change in [
                ('basis', dict(value='incl')), ('rate', dict(verified=False)),
                ('gross', dict(value='29999')), ('gross', dict(line_taxes={})),
                ('gross', dict(line_taxes={'CGST':'2700','SGST':'2700'})),
                ('gross', dict(line_taxes={'IGST':'5400.01'})),
                ('gross', dict(line_taxes={'IGST':'5400:00'}))]:
            with self.subTest(field=field,change=change):
                state, run = self.make()
                run['evidence']['1.'+field].update(change)
                rules.refresh(state)
                self.assertEqual(run['status'], 'Needs review')

    def test_component_pages_and_rounding(self):
        for component, ready in [('Round Off: Rs. 0.31 (page 1)',True),
                                 ('Round Off: Rs. 0:31 (page 1)',False),
                                 ('Round Off: Rs. 0.31 (page 2)',False)]:
            state, run = self.make()
            run['ocr_rows'].append(dict(text='Round Off Rs. 0.31',page=1))
            run['components'].append(component)
            run['evidence']['gross']['value']='47200.31'
            rules.refresh(state)
            self.assertEqual(run['status']=='Ready',ready)
        state, run = self.make()
        run['components']=['IGST 7200 (page 2)']
        rules.refresh(state)
        self.assertEqual(run['status'],'Needs review')
