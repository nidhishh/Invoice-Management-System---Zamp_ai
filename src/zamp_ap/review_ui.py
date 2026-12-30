"""Display helpers only. Never modify a run or its approval route."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re

from zamp_ap.reader import _normalize_date

IST = timezone(timedelta(hours=5, minutes=30))


def invoice_date(value):
    iso = _normalize_date(value) if value else None
    return datetime.fromisoformat(iso).strftime('%d %b %Y') if iso else value


# Human-readable labels for internal evidence keys shown inside the correction dropdown.
_FIELD_LABELS = {
    'invoice': 'Invoice Number',
    'date': 'Invoice Date',
    'supplier': 'Supplier Legal Name',
    'identity': 'Supplier GSTIN / ID',
    'buyer': 'Buyer GSTIN / ID',
    'currency': 'Currency',
    'net': 'Taxable Subtotal (Before Tax)',
    'tax': 'Total GST / Tax',
    'gross': 'Invoice Grand Total',
    'code': 'Item / HSN Code',
    'description': 'Description',
    'qty': 'Quantity',
    'unit': 'Unit of Measure',
    'rate': 'Unit Rate',
    'percent': 'GST Rate (%)',
    'basis': 'Tax Basis (excl / incl)',
    'po': 'Purchase Order #',
    'receipt': 'Goods Receipt / GRN #',
}


def field_label(key):
    """Turn raw extraction keys like '1.basis' or 'identity' into clear reviewer labels."""
    line, sep, field = str(key).rpartition('.')
    if sep and line.isdigit():
        name = _FIELD_LABELS.get(field, field.replace('_', ' ').title())
        return f'Line {line} \u00b7 {name}'
    return _FIELD_LABELS.get(key, str(key).replace('_', ' ').title())


def stage_summary(run):
    """Build a compact 1-line processing summary so finished runs hide verbose stage timings cleanly."""
    stages = run.get('stages') or []
    total = len(stages)
    done = sum(1 for st in stages if st.get('status') in ('passed', 'flagged'))
    flagged = sum(1 for st in stages if st.get('status') == 'flagged')
    ms = sum(float(st.get('duration_ms') or 0) for st in stages)
    elapsed = f'{ms / 1000:.2f}s' if ms >= 1000 else f'{ms:.0f} ms'
    return dict(done=done, total=total, flagged=flagged, elapsed=elapsed)


def amount_summary(run):
    """Surface candidate amounts without changing verification or allocation."""
    fields = run['evidence']
    currency = fields.get('currency', {})
    code = str(currency.get('value') or '').strip().upper()
    symbols = {'USD':'$', 'INR':'\u20b9', 'EUR':'\u20ac', 'GBP':'\u00a3'}
    symbol = symbols.get(code, code + ' ' if code else '')
    candidates = set()
    for row in run.get('ocr_rows', []):
        text = row.get('text', '')
        if re.search(r'advance|paid|previous|balance|discount|bank', text, re.I):
            continue
        for match in re.finditer(r'(?:\$|\u20b9|USD|INR)\s*\d[\d,]*(?:\.\d{2})?(?![\d.])', text):
            candidates.add(match.group())
    if not currency.get('verified') and candidates and all(v.startswith('$') for v in candidates):
        symbol = '$'

    checks = {c['name']: c['ok'] for c in run.get('checks', [])}

    def reading(key, label):
        field = fields.get(key, {})
        value = str(field.get('value') or '').strip()
        if not value:
            return label, '\u2014', 'Missing'
        try:
            number = Decimal(value.replace(',', ''))
            if number.is_finite() and abs(number) <= 10**12:
                value = f'{symbol}{number:,.2f}'
        except InvalidOperation:
            pass
        verified = field.get('verified') and currency.get('verified')
        # In math_erp mode, surface failed accounting-equation checks directly on the summary cards.
        math_check = {'net': 'Invoice net', 'tax': 'Invoice tax', 'gross': 'Invoice gross'}.get(key)
        if verified and math_check and checks.get(math_check) is False:
            return label, value, 'Check math'
        return label, value, 'Verified' if verified else 'Unverified'

    gross = reading('gross', 'Invoice total')
    if run.get('advances') and run['status'] in ('Ready','Approved'):
        advance = sum(a['paise'] for a in run['advances'])
        return [gross, ('Advance', f'-\u20b9{advance/100:,.2f}', 'Applied'),
                ('Net payable', f'\u20b9{run["due_paise"]/100:,.2f}', 'After advance')]
    rows = [reading('net','Before tax'), reading('tax','Tax')]
    parts = run.get('gst_summary_paise')
    if parts and (rows[1][2]=='Missing' or set(parts) != {'TAX'}):
        reconciled = checks.get('GST components') and checks.get('Invoice tax')
        rows[1] = (' + '.join(parts), f'\u20b9{sum(parts.values())/100:,.2f}',
                   'Verified' if reconciled else 'Check line amounts')
    elif rows[1][2]=='Missing':
        from zamp_ap.rules import parse_gst
        readings = set()
        for row in run.get('ocr_rows', []):
            pair = parse_gst(row.get('tax_column',row['text']))
            if pair:
                readings.add(pair)
        for claim in run.get('components', []):
            pair = parse_gst(re.sub(r'\s*\(page \d+\)\s*$', '', claim, flags=re.I))
            if pair:
                readings.add(pair)
        if readings:
            rows.pop()
            rows.extend((name, f'\u20b9{value/100:,.2f}', 'Unverified')
                        for name,value in sorted(readings))
    if run.get('round_review'):
        proof = run['round_review']
        decision = run.get('round_verified', {})
        rows.append(('Round-off', f'\u20b9{decision.get("amount",proof["hint"])/100:,.2f}',
                     'AP verified' if decision else 'Check PDF'))
    if gross[2]=='Missing' and len(candidates)==1:
        gross = ('Amount on PDF', candidates.pop(), 'Total unverified')
    return rows + [gross]


def reading_issues(run):
    labels = {'rate':'unit rate','basis':'tax basis','percent':'GST rate',
              'gross':'amount','qty':'quantity','identity':'supplier ID'}
    # Suppress secondary "Line N tax basis" cascades whenever Line N already failed an arithmetic check.
    math_bad_lines = {
        c['name'].split()[1] for c in run.get('checks', [])
        if not c.get('ok') and c['name'].startswith('Line ')
        and (c['name'].endswith('Taxable value and GST') or c['name'].endswith('Extension'))
    }
    issues = []
    for check in run.get('checks', []):
        if check['ok'] or not check['name'].startswith('Reading'):
            continue
        key = check['name'].split()[-1]
        line, _, field = key.rpartition('.')
        if line and field == 'basis' and line in math_bad_lines:
            continue
        label = labels.get(field,field)
        if line and field=='gross' and run['evidence'][key].get('amount_kind')=='taxable':
            label = 'taxable amount'
        issues.append(f'Line {line} {label}' if line else label.capitalize())
    return issues


def diagnostic_issues(run):
    """Build plain-English root-cause messages for Buyer GSTIN, line math, subtotal, and reading checks."""
    ev = run.get('evidence', {})
    checks = run.get('checks', [])
    items = []
    for c in checks:
        if c.get('ok'):
            continue
        name = c['name']
        if name == 'Buyer':
            buyer_val = ev.get('buyer', {}).get('value') or 'missing'
            items.append(f'Buyer GSTIN ({buyer_val}) did not match any purchase order for this supplier.')
        elif name.startswith('Line ') and (name.endswith('Taxable value and GST') or name.endswith('Extension')):
            ln = name.split()[1]
            q = ev.get(f'{ln}.qty', {}).get('value') or '?'
            rt = ev.get(f'{ln}.rate', {}).get('value') or '?'
            amt = ev.get(f'{ln}.gross', {}).get('value') or '?'
            msg = f'Line {ln} math mismatch ({q} \u00d7 {rt} vs printed {amt}).'
            if msg not in items:
                items.append(msg)
        elif name in ('Invoice net', 'Invoice gross') and c.get('ok') is False:
            label = 'Subtotal' if name == 'Invoice net' else 'Invoice total'
            items.append(f'{label} mismatch \u2014 {c["detail"]}.')
    for c in checks:
        if c['name'] == 'GST components' and c.get('ok') is False and not any('mismatch' in x for x in items):
            items.append(f'GST summary mismatch \u2014 {c["detail"]}.')
    for issue in reading_issues(run):
        # Honestly label unconfirmed model-read scan fields so reviewers know no independent proof matched.
        suffix = ' (model-read, unconfirmed)' if run.get('verification_mode') == 'math_erp' else ''
        items.append(f'Verify {issue.lower()} against the PDF{suffix}.')
    return items


def shortages(run):
    """Return failed Receipt or Order capacity checks so Short GRN / over-order always headlines the review banner."""
    return [c for c in run.get('checks', []) if not c.get('ok') and c['name'].startswith(('Receipt ', 'Order '))]


def comparison_lines(run):
    """Show comparable quantities only when the linked receipt and PO are known."""
    for index, line in enumerate(run.get('comparison', []), 1):
        try:
            ordered, received, billed = [Decimal(str(line[k])) for k in ('ordered', 'received', 'qty')]
            if not all(n.is_finite() and n >= 0 for n in (ordered, received, billed)):
                continue
        except (InvalidOperation, KeyError):
            continue
        peak = max(ordered, received, billed, 1)
        unit = run.get('evidence', {}).get(f'{index}.unit', {})
        # Compute shortfall against received and ordered quantities for inline row highlighting.
        short_qty = billed - received if billed > received else Decimal(0)
        over_po = billed - ordered if billed > ordered else Decimal(0)
        yield dict(line=line, peak=peak, unit=unit.get('value') if unit.get('verified') else None,
                   short_qty=short_qty, over_po=over_po,
                   quantities=[
            ('Ordered', ordered), ('Received', received), ('Billed', billed)])


def timeline(run, runs=None):
    """Summarise linked revisions without exposing internal traces or email bodies."""
    events = []
    revisions = []
    visited = set()
    while run and run.get('id') not in visited:
        visited.add(run.get('id'))
        revisions.append(run)
        run = (runs or {}).get(run.get('parent'))
    # Transcription revisions copy their parent's event list.
    seen = set()
    for at, message in (event for rev in reversed(revisions) for event in rev.get('events', [])):
        if (at, message) in seen:
            continue
        seen.add((at, message))
        text = None
        if message == 'PDF received':
            text = 'Invoice received'
        elif message.startswith('Review complete'):
            text = 'Invoice checked against purchasing records'
        elif message.startswith(('External / ', 'Demo outbox / ')):
            parts = message.split(' / ', 3)
            if len(parts) == 4:
                channel, recipient, state, _ = parts
                verb = 'Draft prepared for' if state == 'draft' else (
                    'Demo request recorded for' if channel == 'Demo outbox' else 'Request marked sent to')
                text = f'{verb} {recipient}'
        elif message.startswith('Response from '):
            text = 'Reply recorded from ' + message.split(' / ')[0][14:]
        elif message.startswith('Follow-up resolved') or ' resumed review after ' in message:
            text = 'Review resumed'
        elif message.startswith(('Approved by ', 'Rejected by ')):
            text = message.split(' / ')[0]
        elif ' recalled STP approval.' in message:
            text = 'Approval recalled'
        elif message.startswith('Replaced during clarification'):
            text = 'Replaced by a new invoice'
        elif ' linked line ' in message:
            text = 'Order and receipt link confirmed'
        elif ' corrected ' in message and ' from ' in message:
            text = 'Printed value corrected by reviewer'
        if text:
            when = datetime.fromisoformat(at).astimezone(IST)
            events.append((when.strftime('%d %b %Y, %I:%M %p'), text))
    return events[::-1]
