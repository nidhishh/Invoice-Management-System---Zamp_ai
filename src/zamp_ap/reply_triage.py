"""Pure, read-only, deterministic triage for incoming plain-text supplier email replies.

Email text is strictly advisory context: it never alters verified PDF readings,
never overrides deterministic 3-way math, and never unlocks approval on its own.
"""
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
import html
import os
import re

from zamp_ap.procurement import D, balances, key, normalize, number, receipt
from zamp_ap.rules import _norm_unit, routing_verified

# Reply quote delimiters stripped so triage reads only the sender's new text.
_QUOTE_DIVIDERS = (
    re.compile(r'^\s*On\s+.+\s+wrote:\s*$', re.I),
    re.compile(r'^\s*-{2,}\s*Original Message\s*-{2,}\s*$', re.I),
    re.compile(r'^\s*_{5,}\s*$'),
    re.compile(r'^\s*From:\s+.+$', re.I),
    re.compile(r'^\s*Sent:\s+.+$', re.I),
)

# Business Email Compromise (BEC) / payment-redirect keywords checked first with highest priority.
_BEC_PATTERN = re.compile(
    r'\b('
    r'bank\s*(?:account|details?|info(?:rmation)?)|'
    r'ifsc|swift|iban|routing\s*number|'
    r'new\s*account|updated\s*account|'
    r'wire\s*to|beneficiary|upi\s*id|pay\s*to\s*new'
    r')\b',
    re.I,
)

# Intent keyword patterns (evaluated in deterministic priority order after BEC check).
_PO_REF_PATTERN = re.compile(r'\b(purchase\s*order|po\s*#|grn|delivery\s*(?:note|ref|challan)|receipt)\b', re.I)
_DELIVERY_PATTERN = re.compile(
    r'\b(short|shortage|remaining|balance\s*units?|shipped|dispatch(?:ed)?|delivered|arriving|transit|truck|warehouse|count|grn\s*pending)\b',
    re.I,
)
_PRICE_CREDIT_PATTERN = re.compile(
    r'\b(credit\s*note|cn[-\s]?\d+|revised\s*invoice|corrected\s*(?:invoice|pdf|bill)|price|rate|discount|overcharge|amendment|agreed)\b',
    re.I,
)

# Generic PO / receipt token regexes to catch references that may not exist in ERP.
_GENERIC_PO_TOKEN = re.compile(r'\bPO-[A-Z0-9][A-Z0-9-]*\b', re.I)
_GENERIC_GRN_TOKEN = re.compile(r'\b(?:GRN|R|DC)-[A-Z0-9][A-Z0-9-]*\b', re.I)

# Token tag linking automated outreach emails back to an exact claim/followup.
_AP_TOKEN_PATTERN = re.compile(r'\[AP-([0-9a-f]{32})\]')


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def _html_to_text(raw_html: str) -> str:
    """Convert an HTML email body to safe plain text without executing or keeping markup."""
    # Remove script/style blocks completely before stripping remaining tags.
    text = re.sub(r'<(script|style)\b[^>]*>.*?</\1>', ' ', raw_html, flags=re.I | re.S)
    # Preserve line breaks for common block elements so quote-stripping sees separate lines.
    text = re.sub(r'<\s*(?:br|/?p|/?div|/?tr|/?li)\b[^>]*>', '\n', text, flags=re.I)
    text = re.sub(r'<[^>]+>', ' ', text)
    return html.unescape(text)


def _strip_quoted_history(text: str) -> str:
    """Truncate nested quoted email history so old outbound messages never pollute triage."""
    lines = []
    for raw_line in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        # Stop at the first quoted line or standard email-client reply header divider.
        if raw_line.lstrip().startswith('>'):
            break
        if any(pat.match(raw_line) for pat in _QUOTE_DIVIDERS):
            break
        lines.append(raw_line.rstrip())
    cleaned = '\n'.join(lines)
    # Collapse runs of 3+ blank lines and horizontal spaces inside lines for readable display.
    cleaned = re.sub(r'[ \t]{2,}', ' ', cleaned)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned).strip()
    return cleaned


def clean_reply_body(raw: bytes, message_id: str, thread_id: str) -> dict:
    """Parse an RFC-822 email and return a sanitized, quote-stripped plain-text payload."""
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    sender_raw = str(msg.get('From', '')).strip()[:200]
    sender = parseaddr(sender_raw)[1].casefold()
    subject = str(msg.get('Subject', '')).strip()[:300]
    is_reply = bool(msg.get('In-Reply-To') or msg.get('References'))

    plain_parts = []
    html_parts = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        # Ignore explicit file attachments when reading the email body text.
        if part.get_content_disposition() == 'attachment':
            continue
        ctype = (part.get_content_type() or '').lower()
        try:
            content = part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b''
            content = payload.decode(part.get_content_charset() or 'utf-8', errors='replace')
        if not isinstance(content, str):
            continue
        if ctype == 'text/plain':
            plain_parts.append(content)
        elif ctype == 'text/html':
            html_parts.append(content)

    # Prefer text/plain when present; fall back to sanitized text/html conversion.
    raw_text = '\n'.join(plain_parts) if plain_parts else '\n'.join(_html_to_text(h) for h in html_parts)
    body = _strip_quoted_history(raw_text)[:1500]
    excerpt_flat = re.sub(r'\s+', ' ', body).strip()
    excerpt = (excerpt_flat[:237] + '...') if len(excerpt_flat) > 240 else excerpt_flat

    return dict(
        message=message_id,
        thread=thread_id,
        sender=sender,
        sender_raw=sender_raw,
        subject=subject,
        body=body,
        excerpt=excerpt,
        reply=is_reply,
        received_at=_now_iso(),
    )


def is_self_sender(sender: str, state: dict) -> bool:
    """Return True when the email originates from our own AP Gmail inbox (prevents self-loops)."""
    candidate = (sender or '').strip().casefold()
    if not candidate:
        return False
    env_addr = os.getenv('GMAIL_ADDRESS', '').strip().casefold()
    conn_addr = str((state.get('gmail') or {}).get('email') or '').strip().casefold()
    return candidate in {addr for addr in (env_addr, conn_addr) if addr}


def _token_in_text(token: str, text: str) -> bool:
    """Match an identifier token case-insensitively with non-alphanumeric boundaries."""
    escaped = re.escape(token.strip())
    if not escaped:
        return False
    return bool(re.search(rf'(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])', text, re.I))


def match_reply_to_run(state: dict, info: dict) -> tuple[dict | None, str]:
    """Safely link a plain-text reply to one active run using strict priority rules.

    Never guesses across ambiguous threads or multiple matching invoice numbers.
    """
    active_statuses = ('Needs review', 'Ready', 'Rejected', 'Duplicate blocked')
    candidates = [
        r for r in state.get('runs', {}).values()
        if not r.get('child') and r.get('status') in active_statuses
    ]

    # Priority 1: Exact [AP-<32hex>] outreach token in Subject.
    tags = _AP_TOKEN_PATTERN.findall(info.get('subject') or '')
    if len(tags) == 1:
        token_hits = [r for r in candidates if (r.get('followup') or {}).get('token') == tags[0]]
        if len(token_hits) == 1:
            return token_hits[0], 'token'

    # Priority 2: Exact Gmail threadId match (excluding the original message itself).
    thread_id = info.get('thread') or ''
    if thread_id:
        thread_hits = [
            r for r in candidates
            if (r.get('mail') or {}).get('thread') == thread_id
            and (r.get('mail') or {}).get('message') != info.get('message')
        ]
        # Prefer open Needs review / Ready runs if a thread also contains closed entries.
        open_thread_hits = [r for r in thread_hits if r['status'] in ('Needs review', 'Ready')]
        chosen = open_thread_hits if open_thread_hits else thread_hits
        if len(chosen) == 1:
            return chosen[0], 'thread'
        if len(chosen) > 1:
            return None, 'ambiguous_thread'

    # Priority 3: Unique standalone normalized invoice reference in Subject or body (open runs only).
    search_text = f"{info.get('subject') or ''}\n{info.get('body') or ''}"
    search_norm = re.sub(r'[^A-Z0-9]', '', search_text.upper())
    open_runs = [r for r in candidates if r['status'] in ('Needs review', 'Ready')]
    inv_hits = []
    for r in open_runs:
        inv_raw = str((r.get('evidence') or {}).get('invoice', {}).get('value') or '').strip()
        inv_norm = normalize(inv_raw)
        if len(inv_norm) < 4:
            continue
        # Check standalone printed token first, falling back to normalized punctuation match.
        if _token_in_text(inv_raw, search_text):
            inv_hits.append(r)
        elif len(inv_norm) <= 40 and inv_norm in search_norm:
            # Allow harmless spaces/dashes/slashes between characters (e.g. "INV 44" vs "INV-44").
            sep_pat = r'[\s\-_/]*'.join(re.escape(ch) for ch in inv_norm)
            if re.search(rf'(?<![A-Za-z0-9]){sep_pat}(?![A-Za-z0-9])', search_text, re.I):
                inv_hits.append(r)
    if len(inv_hits) == 1:
        return inv_hits[0], 'invoice_ref'
    if len(inv_hits) > 1:
        return None, 'ambiguous_invoice_ref'

    return None, 'unmatched'


def _extract_entities(state: dict, text: str) -> tuple[list[dict], set[str], set[str]]:
    """Cross-check PO and receipt IDs mentioned in email text against live ERP balances."""
    data = state.get('data') or {}
    po_bal, rec_bal = balances(data, state.get('posted', []))
    po_rows = data.get('PO_Lines', [])
    rec_rows = data.get('Receipts', [])

    known_pos = sorted({str(p['po_id']) for p in po_rows if p.get('po_id')})
    known_recs = sorted({str(h['receipt_id']) for h in rec_rows if h.get('receipt_id')})

    entities = []
    seen = set()
    mentioned_pos = set()
    mentioned_recs = set()

    # Check known PO IDs from the active procurement snapshot.
    for po_id in known_pos:
        if not _token_in_text(po_id, text):
            continue
        seen.add(('po', po_id.upper()))
        mentioned_pos.add(po_id)
        lines = [p for p in po_rows if p['po_id'] == po_id]
        open_qty = sum(po_bal[key(p)][0] for p in lines)
        unit = lines[0].get('unit', '') if lines else ''
        if open_qty > 0:
            detail = f'Verified open · {open_qty} {unit} remaining'.strip()
        else:
            detail = 'Closed / 0 remaining'
        entities.append(dict(kind='po', ref=po_id, exists=True, open=open_qty > 0, detail=detail))

    # Check known receipt / GRN IDs from the active procurement snapshot.
    for rec_id in known_recs:
        if not _token_in_text(rec_id, text):
            continue
        seen.add(('receipt', rec_id.upper()))
        mentioned_recs.add(rec_id)
        lines = [h for h in rec_rows if h['receipt_id'] == rec_id]
        free_qty = sum(rec_bal[receipt(h)] for h in lines)
        unit = lines[0].get('unit', '') if lines else ''
        if free_qty > 0:
            detail = f'Verified open · {free_qty} {unit} available'.strip()
        else:
            detail = 'Exhausted / 0 available'
        entities.append(dict(kind='receipt', ref=rec_id, exists=True, open=free_qty > 0, detail=detail))

    # Flag generic PO-/GRN-/R-/DC- tokens that do not exist in the procurement register.
    for token in _GENERIC_PO_TOKEN.findall(text):
        upper = token.upper()
        if ('po', upper) in seen:
            continue
        seen.add(('po', upper))
        entities.append(dict(kind='po', ref=upper, exists=False, open=False, detail='Not found in procurement records'))

    for token in _GENERIC_GRN_TOKEN.findall(text):
        upper = token.upper()
        if ('receipt', upper) in seen:
            continue
        seen.add(('receipt', upper))
        entities.append(dict(kind='receipt', ref=upper, exists=False, open=False, detail='Not found in procurement records'))

    return entities[:8], mentioned_pos, mentioned_recs


def _find_reply_suggested_link(
    state: dict,
    run: dict,
    mentioned_pos: set[str],
    mentioned_recs: set[str],
) -> dict | None:
    """Suggest a single human-confirmable PO/GRN link when a reply names an eligible open match.

    Enforces the same vendor, buyer, item, unit, and capacity guards as agent.candidates().
    """
    if run.get('status') != 'Needs review' or not (mentioned_pos or mentioned_recs):
        return None
    if not routing_verified(run):
        return None

    evidence = run.get('evidence') or {}
    bad_names = {c.get('name', '') for c in run.get('checks', []) if not c.get('ok')}
    data = state.get('data') or {}
    po_bal, rec_bal = balances(data, state.get('posted', []))
    buyer = (evidence.get('buyer') or {}).get('value') or ''
    vendor = run.get('vendor') or ''
    if not vendor or not buyer:
        return None

    # Inspect each missing-PO invoice line whose Order and receipt check failed.
    for line_no in range(1, int(run.get('count') or 0) + 1):
        if f'Line {line_no} · Order and receipt' not in bad_names:
            continue
        # Never override a printed PO or receipt already extracted from the PDF itself.
        if (evidence.get(f'{line_no}.po') or {}).get('value') or (evidence.get(f'{line_no}.receipt') or {}).get('value'):
            continue

        def _verified_val(field_name: str) -> str:
            f = evidence.get(f'{line_no}.{field_name}') or {}
            return str(f.get('value') or '') if f.get('verified') else ''

        code, unit, qty_raw = _verified_val('code'), _verified_val('unit'), _verified_val('qty')
        if not (code and unit and qty_raw):
            continue
        try:
            qty = number(qty_raw)
        except (ValueError, ArithmeticError):
            continue
        if qty <= 0:
            continue

        fitting = []
        for p in data.get('PO_Lines', []):
            if (p.get('vendor_id'), p.get('buyer_id'), p.get('item_code')) != (vendor, buyer, code):
                continue
            if _norm_unit(p.get('unit')) != _norm_unit(unit):
                continue
            if mentioned_pos and p['po_id'] not in mentioned_pos:
                continue
            for h in data.get('Receipts', []):
                if key(p) != key(h) or _norm_unit(h.get('unit')) != _norm_unit(p.get('unit')):
                    continue
                if mentioned_recs and h['receipt_id'] not in mentioned_recs:
                    continue
                free = min(po_bal[key(p)][0], rec_bal[receipt(h)])
                if free >= qty:
                    fitting.append(dict(
                        line=line_no,
                        po=p['po_id'],
                        order_line=p['line_id'],
                        receipt=h['receipt_id'],
                        receipt_line=h['receipt_line_id'],
                        available=str(free),
                        qty=str(qty),
                        rate=p['net_rate'],
                    ))
        # Return only when the reply narrows down to exactly ONE eligible (PO, GRN) match.
        if len(fitting) == 1:
            return fitting[0]
    return None


def analyze_reply(state: dict, run: dict, info: dict, match_basis: str) -> dict:
    """Classify a matched plain-text reply deterministically and cross-check ERP records."""
    orig_sender = str((run.get('mail') or {}).get('sender') or '').casefold()
    reply_sender = str(info.get('sender') or '').casefold()
    sender_mismatch = bool(orig_sender and reply_sender and orig_sender != reply_sender)

    combined_text = f"{info.get('subject') or ''}\n{info.get('body') or ''}"
    entities, mentioned_pos, mentioned_recs = _extract_entities(state, combined_text)

    # Check BEC / payment-redirect warnings BEFORE every other intent category.
    security_warning = bool(_BEC_PATTERN.search(combined_text))
    if security_warning:
        intent = 'bank_change_warning'
        intent_label = 'Bank / payment change warning'
        summary = (
            'Reply mentions payment or bank account changes. '
            'Never update bank details from email without out-of-band KYC verification.'
        )
    elif entities:
        # Concrete PO/GRN IDs verified against ERP always classify as order/receipt reference.
        intent = 'po_reference'
        intent_label = 'Order / receipt reference'
        summary = 'Mentioned ' + ', '.join(f"{e['ref']} ({e['detail']})" for e in entities[:3]) + '.'
    elif _DELIVERY_PATTERN.search(combined_text):
        # Prefer delivery_update over generic "GRN" wording when no specific ID was supplied.
        intent = 'delivery_update'
        intent_label = 'Delivery / receipt update'
        summary = 'Supplier shared a shipment, count, or receipt status update.'
    elif _PO_REF_PATTERN.search(combined_text):
        intent = 'po_reference'
        intent_label = 'Order / receipt reference'
        summary = 'Reply references an order or delivery document.'
    elif _PRICE_CREDIT_PATTERN.search(combined_text):
        intent = 'price_credit'
        intent_label = 'Price / credit note update'
        summary = 'Supplier mentioned pricing, a discount, a credit note, or a revised bill.'
    else:
        intent = 'general'
        intent_label = 'Supplier clarification'
        summary = 'Plain-text clarification received on the invoice thread.'

    # Suppress PO link suggestions whenever sender mismatches or a BEC warning fires.
    suggested_link = None
    if not security_warning and not sender_mismatch:
        suggested_link = _find_reply_suggested_link(state, run, mentioned_pos, mentioned_recs)

    return dict(
        id=info['message'],
        thread=info['thread'],
        sender=reply_sender,
        sender_raw=info.get('sender_raw') or reply_sender,
        subject=info.get('subject') or '',
        body=info.get('body') or '',
        excerpt=info.get('excerpt') or '',
        received_at=info.get('received_at') or _now_iso(),
        match_basis=match_basis,
        sender_mismatch=sender_mismatch,
        intent=intent,
        intent_label=intent_label,
        security_warning=security_warning,
        summary=summary,
        entities=entities,
        suggested_link=suggested_link,
        advisory_only=True,
        unread=True,
    )
