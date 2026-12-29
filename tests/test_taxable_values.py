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
                ('gross', dict(value='29999')),
                ('gross', dict(line_taxes={'CGST':'2700','SGST':'2700'})),
                ('gross', dict(line_taxes={'IGST':'5400.01'})),
                ('gross', dict(line_taxes={'IGST':'5400:00'}))]:
            with self.subTest(field=field,change=change):
                state, run = self.make()
                run['evidence']['1.'+field].update(change)
                rules.refresh(state)
                self.assertEqual(run['status'], 'Needs review')

    def test_missing_per_line_tax_cell_proven_by_verified_summary_gst(self):
        # When scanner dust leaves a per-line tax cell empty ({}), verified Qty*Rate==Taxable
        # plus exact-paisa invoice summary GST & Grand Total reconciliation proves the line.
        for split in (True, False):
            state, run = self.make(split)
            run['evidence']['1.gross']['line_taxes'] = {}
            rules.refresh(state)
            self.assertEqual(run['status'], 'Ready')
        # If the invoice-level GST summary is off by even 1 paisa, the invoice must still hold.
        state, run = self.make(True)
        run['evidence']['1.gross']['line_taxes'] = {}
        run['components'] = ['CGST 3600.01 (page 1)', 'SGST 3600.01 (page 1)']
        run['ocr_rows'] = [dict(page=1, text=t) for t in ['HSN Description Qty Rate Taxable GST% CGST SGST', 'CGST 3600.01', 'SGST 3600.01']]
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

    def test_unverified_excl_basis_clears_when_taxable_math_reconciles(self):
        # Live models often output basis='excl' on GST tables that never print the literal word 'excl'.
        # Verified Qty*Rate == Taxable + GST columns must prove 'excl' while still blocking 'incl' or bad math.
        for split in (True, False):
            state, run = self.make(split)
            for i in (1, 2):
                run['evidence'][f'{i}.basis'].update(value='excl', verified=False)
            rules.refresh(state)
            self.assertEqual(run['status'], 'Ready')
            self.assertEqual(run['due_paise'], 4720000)
        # Ensure mismatched taxable math still fails even when basis='excl'.
        state, run = self.make(True)
        run['evidence']['1.basis'].update(value='excl', verified=False)
        run['evidence']['1.gross']['value'] = '29999'
        rules.refresh(state)
        self.assertEqual(run['status'], 'Needs review')

    def test_manual_correction_preserves_taxable_metadata(self):
        # Verifying a line's taxable gross via /claims/{rid}/corrections must keep amount_kind & line_taxes.
        from fastapi.testclient import TestClient
        from tests import test_flow
        from zamp_ap import app
        from zamp_ap.storage import workspace

        client = TestClient(app.app)
        home = client.get('/')
        csrf = test_flow.field(home, 'csrf')
        sid = client.cookies.get('session')
        state, run = self.make(True)
        run['evidence']['1.gross']['verified'] = False
        run['pages'] = 1
        run['events'] = [[app.now(), 'PDF received']]
        for row in run['ocr_rows']:
            row.setdefault('box', None)
        run.setdefault('name', 'bill.pdf')
        run.setdefault('reader', 'Gemini')
        run.setdefault('snapshot', 1)
        rules.refresh(state)
        self.assertEqual(run['status'], 'Needs review')
        # Inject run into the active test session workspace to exercise the real /corrections POST route.
        import base64, json
        payload = json.loads(base64.b64decode(sid.split('.')[0] + '==='))
        space = payload['space']
        with workspace(space) as (s, _):
            s['data'] = state['data']
            s['runs'][run['id']] = run
            st = app.stamp(run)
        res = client.post(
            f"/claims/{run['id']}/corrections",
            data=dict(csrf=csrf, key=app.uid(), stamp=st, field='1.gross',
                      value='30000', page='1', reason='Verified printed taxable value', confirmed='on'),
        )
        self.assertEqual(res.status_code, 200)
        new_id = res.url.path.split('/')[-1]
        with workspace(space) as (s, _):
            rev = s['runs'][new_id]
            self.assertEqual(rev['evidence']['1.gross'].get('amount_kind'), 'taxable')
            self.assertEqual(rev['evidence']['1.gross'].get('line_taxes'), {'CGST': '2700', 'SGST': '2700'})
            self.assertEqual(rev['status'], 'Ready')
