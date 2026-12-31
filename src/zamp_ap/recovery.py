"""Bounded, local evidence recovery. Only the caller can publish a decision."""
from copy import deepcopy
from datetime import datetime, timezone
import subprocess
import time

from zamp_ap import gstin_ocr, line_crops, reader, rules, summary_crops, tax_strip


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
    failed = failures()
    if not next_tool(failed, set()):
        return
    history = fields['recovery_steps'] = []
    tried = set()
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
        if name=='gstin':
            # A successful crop cannot override a 0/O register collision.
            for key,pool in run.get('id_pools',{}).items():
                value=before[key]['value']
                if not reader._id_in_text(value,value,pool):
                    fields['evidence'][key]=before[key]
        changed = []
        for key, old in before.items():
            new = fields['evidence'][key]
            if old['value'] != new['value'] or old['page'] != new['page']:
                raise ValueError('Recovery must preserve the original field and page')
            if old != new: changed.append(key)
        if changed and trial.get('verification_mode') == 'math_erp':
            reader.tag_scan_taxable(fields, rows)
        current = failures()
        step.update(result='rechecked', changed=changed, resolved=sorted(failed-current),
                    remaining=sorted(current))
        failed = current
