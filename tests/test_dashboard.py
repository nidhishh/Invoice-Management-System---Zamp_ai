import unittest

from zamp_ap.dashboard import summary, rupees


class DashboardTests(unittest.TestCase):
    def test_amounts_and_assignments(self):
        def run(ref, currency, verified):
            return dict(id=ref, evidence=dict(gross=dict(verified=verified, value='123456.50'),
                        currency=dict(verified=True, value=currency)))

        items = [run('assigned', 'INR', True), run('foreign', 'USD', True),
                 run('uncertain', 'INR', False)]
        work = {r['id']: dict(bucket='Waiting', waiting=True, mine=False) for r in items}
        board = summary(items, work)
        self.assertIsNone(board['first'])
        self.assertEqual(board['metrics'][2], dict(key='Waiting', label='Waiting',
                         count=3, total='\u20b91,23,456.50', unknown=2))
        self.assertEqual(rupees(0), '\u20b90')

    def test_competing_overcharge_keeps_both_reasons(self):
        price = dict(id='a', status='Needs review', competition={'PO': {}},
                     comparison=[dict(net_rate='125', po_rate='100', po='PO', gross_delta=2500)],
                     events=[['2026-01-02']])
        ready = dict(id='b', status='Ready', events=[['2026-01-01']])
        work = {ref: dict(mine=True, waiting=False, action='Review', why='Check',
                         bucket=bucket, excess=excess)
                for ref, bucket, excess in [('a', 'Exceptions', 2500), ('b', 'Ready', 0)]}
        board = summary([ready, price], work)
        self.assertIs(board['first'], price)
        self.assertIn('before GST', board['proof'])
        self.assertIn('other claims', board['proof'])
        self.assertEqual(board['metrics'][0]['total'], 'Unknown')
