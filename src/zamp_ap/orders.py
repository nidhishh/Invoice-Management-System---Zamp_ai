"""Read-only PO line summaries. Only posted allocations consume capacity."""
from collections import defaultdict
from decimal import Decimal

from zamp_ap.procurement import authorized, key, money


def overview(data, posted, runs, po_balances):
    vendors = {v['vendor_id']: v['legal_name'] for v in data['Vendors']}
    received = defaultdict(Decimal)
    receipts = defaultdict(list)
    for row in data['Receipts']:
        received[key(row)] += Decimal(row['counted_qty'])
        receipts[key(row)].append(row)

    approved = {r['claim']: r['id'] for r in runs if r['status'] == 'Approved'}
    billed = defaultdict(int)
    invoices = defaultdict(dict)
    for row in data['Prior_Approvals'] + list(posted):
        k = key(row)
        billed[k] += money(row['gross'])
        invoices[k][row['claim_id']] = dict(
            ref=row['invoice_number'], rid=approved.get(row['claim_id']), state='Approved')

    # Never infer a relationship from an invoice number or supplier name.
    pending = defaultdict(int)
    for run in runs:
        if run['status'] not in ('Ready', 'Needs review'):
            continue
        for row in run.get('alloc', []):
            k = key(row)
            pending[k] += money(row['gross'])
            invoices[k][run['claim']] = dict(
                ref=row['invoice_number'], rid=run['id'],
                state='Check claims' if run.get('competition') else run['status'])

    lines = []
    for p in data['PO_Lines']:
        k = key(p)
        qty = Decimal(p['ordered_qty'])
        left = max(qty - received[k], Decimal(0))
        links = list(invoices[k].values())
        issues = [i for i in links if i['state'] in ('Needs review', 'Check claims')]
        status = ('Check invoice' if issues else 'Extra delivery' if received[k] > qty
                  else 'No receipt' if not received[k] else 'Partial delivery' if left
                  else 'Fully approved' if not po_balances[k][0] else 'Received')
        lines.append(dict(order=p, vendor=vendors[p['vendor_id']], ordered=authorized(p, qty),
                          received=received[k], delivered=authorized(p, received[k]),
                          left=left, outstanding=authorized(p, left), balance=po_balances[k],
                          billed=billed[k], pending=pending[k], links=links, receipts=receipts[k],
                          issue=issues[0] if issues else None, status=status,
                          check=bool(issues or received[k] > qty)))
    lines.sort(key=lambda item: (not item['check'], not item['left'], -item['outstanding']))
    return lines
