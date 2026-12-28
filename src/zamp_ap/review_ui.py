"""Display helpers only. Never modify a run or its approval route."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from zamp_ap.reader import _normalize_date

IST = timezone(timedelta(hours=5, minutes=30))


def invoice_date(value):
    iso = _normalize_date(value) if value else None
    return datetime.fromisoformat(iso).strftime('%d %b %Y') if iso else value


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
        yield dict(line=line, peak=peak, unit=unit.get('value') if unit.get('verified') else None,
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
