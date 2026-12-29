import unittest
from zamp_ap.review_ui import comparison_lines, timeline, invoice_date


class ReviewDisplay(unittest.TestCase):
    def test_separate_order_receipt_and_partial_bill(self):
        line = dict(ordered='100', received='40', qty='50')
        comparison = list(comparison_lines(dict(comparison=[line, dict(qty='3')])))
        self.assertEqual(len(comparison), 1)
        self.assertEqual(comparison[0]['quantities'], [('Ordered', 100), ('Received', 40), ('Billed', 50)])

    def test_history_preserves_parent_without_repeating_copied_events(self):
        at = '2026-12-28T10:00:00+00:00'
        parent = dict(id='a', events=[[at, 'PDF received']])
        revision = dict(id='b', parent='a', events=parent['events'] + [[at, 'Approved by AP / ok']])
        labels = [event[1] for event in timeline(revision, {'a': parent})]
        self.assertEqual(labels, ['Approved by AP', 'Invoice received'])

    def test_missing_amount_does_not_render_as_zero(self):
        lines = [dict(ordered='100', received='40', qty=v) for v in ('', None, 'NaN')]
        self.assertEqual(list(comparison_lines(dict(comparison=lines))), [])

    def test_timeline_distinguishes_draft_and_dispatch(self):
        at = '2026-12-28T21:00:00+00:00'
        events = [(at, m) for m in ['PDF received', 'External / Supplier / draft / private',
                  'External / Supplier / dispatched / private', 'Response from Supplier / private']]
        result = timeline(dict(events=events))
        self.assertEqual(result[0], ('29 Dec 2026, 02:30 AM', 'Reply recorded from Supplier'))
        self.assertEqual(result[1][1], 'Request marked sent to Supplier')
        self.assertEqual(result[2][1], 'Draft prepared for Supplier')
        self.assertNotIn('private', str(result))
        self.assertEqual(invoice_date('2026-12-14'), '14 Dec 2026')

    def test_verify_readings_uses_event_delegation_and_current_value_prefill(self):
        # Verify readings button is injected after Processing finishes via poll(), so it must
        # use document-level click delegation rather than a one-time top-level listener.
        from pathlib import Path
        js = Path('static/app.js').read_text(encoding='utf-8')
        tpl = Path('templates/review.html').read_text(encoding='utf-8')
        self.assertNotIn("$('[data-verify-fields]')?.addEventListener", js)
        self.assertIn("b.matches('[data-verify-fields]')", js)
        self.assertIn('data-current="{{e[k].value or \'\'}}"', tpl)
