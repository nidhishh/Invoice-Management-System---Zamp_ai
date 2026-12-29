"""Compare resolved purchase and receipt lines across distinct claims."""
from collections import defaultdict
from decimal import Decimal

from zamp_ap.procurement import money, normalize


def obligation(lines):
    """Sum split rows and ignore presentation order, document ID, issue date and billed total.

    Excluding total prevents a ₹1 tweak within price tolerance from bypassing renumbered duplicate detection.
    """
    quantities = defaultdict(Decimal)
    for row in lines:
        key = (row['po_id'], row['line_id'], row['receipt_id'], row['receipt_line_id'])
        quantities[key] += Decimal(row['qty'])
    return lines[0]['vendor_id'], tuple(sorted(quantities.items()))


def details(lines, run=None):
    first = lines[0]
    _, quantities = obligation(lines)
    # Keep total in display metadata so AP can compare both billed amounts side-by-side.
    total = sum(money(row['gross']) for row in lines)
    return {
        'id': run['id'] if run else None,
        'claim': first['claim_id'],
        'invoice': first['invoice_number'],
        'date': run['evidence']['date']['value'] if run else None,
        'total': total,
        'lines': [[*refs, str(qty)] for refs, qty in quantities],
    }


def check_renumbered(state, pending):
    """Compare only after every pending invoice has fresh allocations."""
    history = defaultdict(list)
    for line in state['data']['Prior_Approvals'] + state['posted']:
        history[line['claim_id']].append(line)
    approved = {r['claim']: r for r in state['runs'].values() if r['status']=='Approved'}
    groups = defaultdict(list)
    for claim, lines in history.items():
        groups[obligation(lines)].append((details(lines, approved.get(claim)), approved.get(claim)))
    for run in pending:
        run.pop('duplicate_matches', None)
        if run['alloc'] and len(run['alloc']) == run['count']:
            groups[obligation(run['alloc'])].append((details(run['alloc'], run), run))

    for entries in groups.values():
        if len(entries) < 2:
            continue
        for current, run in entries:
            if not run or run['status'] == 'Approved' or run.get('control_hold'):
                continue
            for other, peer in entries:
                if current['claim'] == other['claim'] or normalize(current['invoice']) == normalize(other['invoice']):
                    continue
                pair = sorted([current, other], key=lambda item: item['claim'])
                decisions = run.get('duplicate_reviews', []) + (peer or {}).get('duplicate_reviews', [])
                if any(d['pair'] == pair for d in decisions):
                    run['manual_only'] = True
                    continue
                run.setdefault('duplicate_matches', []).append(dict(current=current, other=other, pair=pair))
            if not run.get('duplicate_matches'):
                continue
            invoices = ', '.join(entry['other']['invoice'] for entry in run['duplicate_matches'])
            reason = f'Same supplier, order and receipt lines and quantities as {invoices}. Confirm a separate purchase or reject this claim.'
            run['control_hold'] = dict(name='Possible duplicate', detail=reason)
            run['status'] = 'Needs review'
            run['verified_overcharge'] = None
            for check in run['checks']:
                if check['name'] == 'Duplicate risk':
                    check.update(ok=False, detail=reason)


def resolve_duplicate(run, other_claim, reason, reviewer, at, require):
    match = next((item for item in run.get('duplicate_matches', [])
                  if item['other']['claim'] == other_claim), None)
    require(match and run['status']=='Needs review' and reason.strip() and not run.get('requested')
            and run.get('followup', {}).get('state') != 'dispatched',
            'Compare the two invoices and explain why they represent separate purchases.')
    run.setdefault('duplicate_reviews', []).append(
        dict(pair=match['pair'], reason=reason.strip(), actor=reviewer, time=at))
    run['manual_only'] = True
    run['events'].append([at, f"{reviewer} confirmed separate purchases for {match['current']['invoice']} and {match['other']['invoice']}: {reason.strip()}"])
