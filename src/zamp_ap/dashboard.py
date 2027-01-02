"""Read-only inbox presentation. Eligibility and posting stay in the existing routes."""
from zamp_ap.worker import gross
from zamp_ap.procurement import money


def rupees(paise):
    whole, fraction = divmod(abs(int(paise)), 100)
    digits = str(whole)
    groups = [digits[-3:]]
    prefix = digits[:-3]
    while prefix:
        groups.insert(0, prefix[-2:])
        prefix = prefix[:-2]
    return ('-' if paise < 0 else '') + '\u20b9' + ','.join(groups) + (f'.{fraction:02}' if fraction else '')


def summary(runs, work):
    metrics = []
    # Track raw rupee paise per bucket so the Broadsheet Exposure Bar reflects real workspace volume.
    bucket_paise = {}
    for key, label in [('Ready', 'To approve'), ('Exceptions', 'Stuck'),
                       ('Waiting', 'Waiting'), ('Ready for ERP', 'Approved')]:
        members = [r for r in runs if work[r['id']]['bucket'] == key]
        values = [gross(r) for r in members if known(r)]
        total_paise = sum(values)
        bucket_paise[key] = total_paise
        metrics.append(dict(key=key, label=label, count=len(members),
                            unknown=len(members)-len(values),
                            total=rupees(total_paise) if values or not members else 'Unknown'))

    # Compute live Cash Protected = blocked overcharge excess + duplicate-blocked invoice totals.
    protected_paise = 0
    for r in runs:
        task = work[r['id']]
        if r.get('status') == 'Duplicate blocked' and known(r):
            protected_paise += gross(r)
        elif task.get('excess'):
            protected_paise += int(task['excess'])

    # Compute proportional horizontal exposure segments across the 4 queue buckets (zero fake ratios).
    grand_paise = sum(bucket_paise.values())
    if grand_paise > 0:
        exposure = dict(
            has_value=True,
            stuck_pct=round(bucket_paise['Exceptions'] * 100 / grand_paise, 1),
            ready_pct=round(bucket_paise['Ready'] * 100 / grand_paise, 1),
            waiting_pct=round(bucket_paise['Waiting'] * 100 / grand_paise, 1),
            approved_pct=round(bucket_paise['Ready for ERP'] * 100 / grand_paise, 1),
            total=rupees(grand_paise),
        )
    else:
        exposure = dict(has_value=False, stuck_pct=0, ready_pct=0, waiting_pct=0, approved_pct=0, total=rupees(0))

    def priority(r):
        task = work[r['id']]
        return (not task['excess'], task['bucket'] == 'Ready', -task['excess'], r['events'][0][0])

    open_items=[r for r in runs if work[r['id']]['mine'] and not work[r['id']]['waiting']]
    first = min(open_items, key=priority, default=None)
    priority_reason=''
    proof = ''
    if first:
        task = work[first['id']]
        if len(open_items)>1:
            if task['excess']:
                priority_reason='Largest flagged price difference among your open invoices.'
            elif task['bucket']=='Ready':
                priority_reason='Oldest invoice ready for your approval.'
            else:
                priority_reason='Oldest unresolved exception in your queue.'
        proof = task['why'] if task['bucket'] != 'Ready' else 'Supplier, receipts and prices passed the checks. Confirm before recording approval.'
        if task.get('gap'):
            gap=task['gap']
            proof=f"Receiving needs to confirm {gap['missing']} {gap['unit']} against {gap['label']}."
            if 'exposure' in gap:
                proof+=f" {rupees(gap['exposure'])} before GST is unsupported."
        if task['action'] == 'Configure approval authority':
            proof = 'Check this workspace approval limit and manager access before deciding.'
        elif first['status'] == 'Failed':
            proof = 'The reader stopped before all checks finished. Open the invoice to retry.'
        elif task['excess'] and first['status'] == 'Needs review':
            line = next((c for c in first['comparison'] if c.get('gross_delta',0)>0 and 'net_rate' in c), None)
            if line:
                proof = (f"Billed {rupees(money(line['net_rate']))} per unit against {rupees(money(line['po_rate']))} agreed "
                         f"before GST on {line['po']}.")
        if first.get('competition'):
            proof += ' Compare the other claims before deciding.'
    return dict(metrics=metrics, first=first, proof=proof,
                priority_reason=priority_reason,
                cash_protected=rupees(protected_paise) if protected_paise else None,
                cash_protected_paise=protected_paise, exposure=exposure)


def known(run):
    fields = run.get('evidence') or {}
    return (fields.get('gross', {}).get('verified') and
            fields.get('currency', {}).get('verified') and
            fields['currency']['value'] == 'INR')
