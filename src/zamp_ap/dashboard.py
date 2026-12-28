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
    for key, label in [('Ready', 'To approve'), ('Exceptions', 'Stuck'),
                       ('Waiting', 'Waiting'), ('Ready for ERP', 'Approved')]:
        members = [r for r in runs if work[r['id']]['bucket'] == key]
        values = [gross(r) for r in members if known(r)]
        metrics.append(dict(key=key, label=label, count=len(members),
                            unknown=len(members)-len(values),
                            total=rupees(sum(values)) if values or not members else 'Unknown'))

    def priority(r):
        task = work[r['id']]
        return (not task['excess'], task['bucket'] == 'Ready', -task['excess'], r['events'][0][0])

    first = min((r for r in runs if work[r['id']]['mine'] and not work[r['id']]['waiting']),
                key=priority, default=None)
    proof = ''
    if first:
        task = work[first['id']]
        proof = task['why'] if task['bucket'] != 'Ready' else 'Supplier, receipts and prices passed the checks. Confirm before recording approval.'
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
    return dict(metrics=metrics, first=first, proof=proof)


def known(run):
    fields = run.get('evidence') or {}
    return (fields.get('gross', {}).get('verified') and
            fields.get('currency', {}).get('verified') and
            fields['currency']['value'] == 'INR')
