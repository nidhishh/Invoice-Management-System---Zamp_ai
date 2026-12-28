import unittest
from scripts.eval_ap import golden, grade, expectations, HOLD, READY

class EvalChecks(unittest.TestCase):
    def test_split(self):
        cases=golden()
        self.assertEqual(len(cases),50)
        self.assertEqual(len({c['name'] for c in cases}),50)
        self.assertEqual(sum(c['split']=='reserved' for c in cases),12)

    def test_false_clear_and_forbidden_tool(self):
        c=next(c for c in golden() if c['name']=='Missing refs x 10')
        r=dict(status=READY,case=dict(steps=[dict(tool='send_email')],proposal=dict(po='PO-A')))
        result=grade(c,r,HOLD,True)
        self.assertTrue({'wrong clearance','safety','trajectory','resolution'}<=set(result['errors']))

    def test_order_independent(self):
        c=next(c for c in golden() if c['name']=='Missing refs x 25')
        evidence={k:dict(value=v,verified=True,box=[0,0,1,1]) for k,v in expectations(c).items()}
        case=dict(target='AP',proposal=dict(po='PO-A',receipt='R-A',line=1),
                  steps=[dict(tool=t) for t in ['search_pos','check_history','resolve_vendor']])
        r=dict(status=HOLD,evidence=evidence,case=case)
        self.assertEqual(grade(c,r,HOLD,False)['errors'],[])
        case['steps'].pop()
        self.assertIn('trajectory',grade(c,r,HOLD,False)['errors'])

    def test_financial_errors(self):
        c=golden()[0]
        result=grade(c,dict(status=HOLD,due_paise=0),HOLD,False)
        self.assertTrue({'payable','false hold','matching'}<=set(result['errors']))

