"""Seed isolated demo sessions with actual offline readings and simulated AP decisions."""
import copy
import io
from functools import lru_cache
from time import perf_counter

from zamp_ap import agent, intake, pipeline, procurement, reader, rules, samples, worker
from zamp_ap.sources import CENTRAL

REVIEWER = 'Demo AP (simulated)'


@lru_cache(maxsize=5)
def _sample(ref, order, qty, rate, advance):
    """Only immutable PDF bytes and template readings are shared across visitors."""
    buf = io.BytesIO()
    samples.invoice(buf, ref, [('PO-' + order, 'R-' + order, qty)], rate, advance)
    raw = buf.getvalue()
    started = perf_counter()
    pdf = reader.PdfReader(io.BytesIO(raw))
    result = reader.local(pdf)
    extracted = perf_counter()
    rows = reader.independent(raw)
    fields = reader.verify(result, rows)
    ocr = reader.ocr_lines(rows)
    fields.update(pages=len(pdf.pages), reader='Local PDF', single_reader=False,
                  ocr_source='PDF text layer', ocr_rows=ocr, financials=reader.extract_financials(ocr))
    return raw, fields, extracted-started, perf_counter()-extracted


def _read(sid, state, query, ref, order, qty=10, rate=1180, advance=None, parent=""):
    raw, fields, extraction, verification = _sample(ref, order, qty, rate, advance)
    started = perf_counter()
    rid = intake.create(sid, state, query, ref+'.pdf', raw, parent=parent)
    run = state['runs'][rid]
    run.update(copy.deepcopy(fields), demo=True, manual_only=True, started=run['events'][0][0])
    stages = run['stages']
    pipeline.finish(stages, 0, perf_counter()-started, 'Demo PDF saved')
    pipeline.finish(stages, 1, extraction, f"Local PDF · {run['count']} goods rows")
    pipeline.finish(stages, 2, verification, f"{len(run['ocr_rows'])} lines")
    run['status'] = 'Needs review'
    clock = perf_counter()

    def advance_stage(index):
        nonlocal clock
        pipeline.finish(stages, index-1, perf_counter()-clock, 'Checked')
        clock = perf_counter()

    rules.refresh(state, run, advance_stage)
    stages[-1]['duration_ms'] = round((perf_counter()-clock)*1000, 2)
    run['events'].extend([worker.now(), step['name']+' · '+step['summary']] for step in stages)
    run['events'].append([worker.now(), 'Review complete · '+run['status']])
    if run['status'] == 'Needs review':
        token, pending = agent.context(state, run)
        run['case'] = agent.investigate(run, token, pending, raw, worker.issue(run), model=False)
        run['events'].append([worker.now(), 'Offline investigation / '+run['case']['state']])
    return run


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def install(sid, state, query):
    """Call inside a new demo workspace transaction. A failure rolls back the whole seed."""
    if (sid == CENTRAL or state.get('demo_history') or state['runs'] or state['posted']
            or state.get('applied') or state['dataset'] != 'Synthetic procurement' or state['version'] != 1):
        return False
    tables = {name: [columns.split(), *procurement.seed[name]]
              for name, columns in procurement.columns.items()}
    tables['Advances'].append(['ADV-7', 'V1', 'PO-B', 5000, 1000, 'INR'])
    tables['PO_Lines'].append(['PO-D', '1', 'V1', 'B-01', 'MTR-10', 'Industrial electric motor',
                               'EA', 10, 1000, 18, 11800, 'INR', '1'])
    tables['Receipts'].append(['R-D', '1', 'PO-D', '1', 8, 'EA', '2026-12-10'])
    state['data'] = procurement.validate(tables)
    state['policy'] = {**worker.policy(state), 'strict': True}

    charged = _read(sid, state, query, 'INV-44', 'A', rate=1416)
    _require(charged.get('verified_overcharge'), 'Demo overcharge not verified')
    reason = 'Billed rate exceeds the contracted rate by 20%. Please issue a corrected invoice.'
    charged.update(status='Rejected', decision=dict(actor=REVIEWER, time=worker.now(), reason=reason,
                                                     key=charged['id'], route='AP executive'))
    charged['events'].append([worker.now(), 'Rejected by '+REVIEWER])

    original = _read(sid, state, query, 'INV-44-R1', 'A', parent=charged['id'])
    _require(original['status'] == 'Ready', 'Demo correction needs review')
    worker.post(state, original, REVIEWER, original['id'], 'Contracted rate and receipt verified.')
    prepaid = _read(sid, state, query, 'INV-57', 'B', advance=('ADV-7', 4000))
    _require(prepaid['status'] == 'Ready', 'Demo advance needs review')
    worker.post(state, prepaid, REVIEWER, prepaid['id'], 'Remaining advance applied to this bill.')
    duplicate = _read(sid, state, query, 'INV-44-R1A', 'A')
    _require(duplicate.get('duplicate_matches'), 'Demo duplicate not detected')
    short = _read(sid, state, query, 'INV-53', 'D')
    _require(worker.issue(short)[1] == 'Receiving', 'Demo receipt discrepancy not verified')
    worker.follow(state, short, 'dispatch',
                  dict(to='Receiving', message='Please confirm R-D. The invoice bills 10 units and only 8 were received.'),
                  True, _require)
    state['demo_history'] = True
    return True
