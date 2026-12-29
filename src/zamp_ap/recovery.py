"""Bounded, local evidence recovery. Only the caller can publish a decision."""
from copy import deepcopy
from datetime import datetime, timezone
import subprocess
import time

from zamp_ap import gstin_ocr, line_crops, rules, summary_crops, tax_strip


def next_tool(failed, tried):
    # One attempt per strategy, re-evaluated after each result.
    missing_cells = any(k.startswith('Reading \u00b7 ') and '.' in k for k in failed)
    lines = missing_cells or any(k.endswith(('Taxable value and GST','Arithmetic','Extension'))
                                 for k in failed if k.startswith('Line '))
    taxes = any(k in failed for k in ('GST components', 'Reading · tax',
                                     'Additional component', 'Printed rounding', 'Invoice tax'))
    for name, needed in [
        ('gstin', bool({'Reading · identity', 'Reading · buyer'} & failed)),
        ('table', lines),
        ('tax_columns', lines),
        ('summary', taxes),
        ('table_rescan', missing_cells),
    ]:
        if needed and name not in tried:
            return name


def resolve(state, run, raw, fields, rows, ocr_rows, deadline):
    """Preview on detached data. No model calls, posting, dispatch or stored edits."""
    if run.get('reader')!='Gemini' or run.get('status')!='Processing':
        return
    trial = dict(run, **fields, ocr_rows=ocr_rows, single_reader=False)
    def failures():
        rules.review(state, trial, datetime.now(timezone.utc))
        return {c['name'] for c in trial['checks'] if not c['ok']}

    tools = dict(gstin=gstin_ocr.recover, table=line_crops.recover,
                 tax_columns=tax_strip.recover, summary=summary_crops.recover,
                 table_rescan=line_crops.recover)
    history = fields['recovery_steps'] = []
    tried = set()
    failed = failures()
    while len(tried) < len(tools):
        name = next_tool(failed, tried)
        if not name: break
        tried.add(name)
        before = deepcopy(fields['evidence'])
        step = dict(tool=name, before=sorted(failed))
        history.append(step)
        if time.monotonic()+5 >= deadline:
            step['result']='deadline'
            fields['components'].append('Evidence recovery incomplete. Review the PDF internally.')
            break
        try:
            args = {'render_scale': 3.2} if name=='table_rescan' else {}
            tools[name](raw, fields, ocr_rows if name=='summary' else rows, deadline, **args)
        except (TimeoutError, OSError, ValueError, subprocess.SubprocessError):
            step['result']='unavailable'
            fields['components'].append('Evidence recovery incomplete. Review the PDF internally.')
            break
        changed = []
        for key, old in before.items():
            new = fields['evidence'][key]
            if old['value'] != new['value'] or old['page'] != new['page']:
                raise ValueError('Recovery must preserve the original field and page')
            if old != new: changed.append(key)
        current = failures()
        step.update(result='rechecked', changed=changed, resolved=sorted(failed-current),
                    remaining=sorted(current))
        failed = current
