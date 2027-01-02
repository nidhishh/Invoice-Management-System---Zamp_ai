"""Display helpers only. Never modify a run or its approval route."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re

from zamp_ap.reader import _normalize_date

IST = timezone(timedelta(hours=5, minutes=30))


def invoice_date(value):
    iso = _normalize_date(value) if value else None
    return datetime.fromisoformat(iso).strftime('%d %b %Y') if iso else value


def format_ist(iso_str):
    """Format an ISO-8601 UTC timestamp into compact IST display time for email replies."""
    if not iso_str:
        return ''
    try:
        dt = datetime.fromisoformat(str(iso_str).replace('Z', '+00:00'))
        if not dt.tzinfo:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(IST).strftime('%d %b, %I:%M %p IST')
    except (ValueError, TypeError):
        return ''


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
        # Line-level 'gross' is the line amount, not the header Invoice Grand Total.
        if field == 'gross':
            return f'Line {line} \u00b7 Line Amount'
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


def _edit_distance(a: str, b: str) -> int:
    """Small Levenshtein edit distance for comparing 15-character GSTINs/supplier IDs."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = curr
    return prev[-1]


_GSTIN_ALPHABET = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'


def _gstin_parts(raw: str) -> dict:
    """Parse an Indian 15-char GSTIN into state code, embedded PAN, and Mod-36 checksum status."""
    clean = re.sub(r'[^A-Z0-9]', '', str(raw or '').upper())
    state = clean[:2] if len(clean) >= 2 and clean[:2].isdigit() else ''
    pan = clean[2:12] if len(clean) >= 12 and re.fullmatch(r'[A-Z]{5}\d{4}[A-Z]', clean[2:12]) else ''
    checksum_ok = None
    if len(clean) == 15 and all(ch in _GSTIN_ALPHABET for ch in clean):
        # Standard GSTIN Mod-36 check digit calculation (alternating factors 1 and 2 on chars 0..13).
        total = 0
        for idx, ch in enumerate(clean[:14]):
            val = _GSTIN_ALPHABET.index(ch) * (1 if idx % 2 == 0 else 2)
            total += (val // 36) + (val % 36)
        check_char = _GSTIN_ALPHABET[(36 - (total % 36)) % 36]
        checksum_ok = (clean[14] == check_char)
    return dict(clean=clean, state=state, pan=pan, checksum_ok=checksum_ok)


def supplier_confirmation_page(run, vendors):
    """Offer a single attestation only for a unique, unchanged pair on one page."""
    from zamp_ap.rules import same_supplier_name

    evidence = run.get('evidence', {})
    name, identity = (evidence.get(k, {}) for k in ('supplier', 'identity'))
    # Fall back to whichever field carries a page number when only one is missing it,
    # while still rejecting pairs that explicitly point to two different pages.
    id_page, name_page = identity.get('page'), name.get('page')
    page = id_page or name_page
    if (run.get('status') != 'Needs review' or run.get('requested')
            or run.get('internal_assignment') or run.get('duplicate_matches')
            or (run.get('followup') or {}).get('state') == 'dispatched'
            or (name.get('verified') and identity.get('verified'))
            or not isinstance(page, int) or not 1 <= page <= run.get('pages', 0)
            or (id_page is not None and name_page is not None and id_page != name_page)
            or not identity.get('value') or not name.get('value')):
        return None
    matches = [v for v in vendors if v['identity_reference'] == identity['value']]
    if (len(matches) == 1 and matches[0]['status'].lower() == 'approved'
            and same_supplier_name(matches[0]['legal_name'], name['value'])):
        return page
    return None


def control_verdicts(run, supplier_state: str):
    """Project the engine's existing run['checks'] into 4 independent control verdicts.

    Reuses rules.py output directly — zero duplicate financial logic, zero numeric auto-rejection.
    """
    checks = run.get('checks') or []

    def _bucket(pred, ok_text, fail_prefix, pending_text='Awaiting verification'):
        group = [c for c in checks if pred(str(c.get('name') or ''))]
        if not group:
            return dict(status='pending', detail=pending_text)
        failed = [c for c in group if c.get('ok') is False]
        unresolved = [c for c in group if c.get('ok') is None]
        if failed:
            first = failed[0]
            return dict(status='fail', detail=f"{fail_prefix}: {first.get('name')} ({first.get('detail', '')})")
        if unresolved:
            return dict(status='pending', detail=f"{len(unresolved)} check(s) awaiting reading verification")
        return dict(status='ok', detail=ok_text)

    id_status = 'ok' if supplier_state == 'ok' else ('fail' if supplier_state in ('suspended', 'mismatch', 'unregistered') else 'pending')
    id_detail = {
        'ok': 'Approved supplier matched',
        'suspended': 'Matched suspended vendor — KYC hold',
        'potential_suspension': 'Possible suspended-vendor match — verify before rejecting',
        'pending_onboarding': 'Pending Procurement approval in Vendor Master',
        'exact_unverified': 'Matches approved vendor — confirm PDF reading',
        'ambiguous': 'Multiple credible vendor candidates — disambiguate',
        'mismatch': 'Differs from closest vendor record',
        'insufficient_evidence': 'Missing or unreadable supplier identifier',
        'unregistered': 'No credible match in Vendor Master',
    }.get(supplier_state, 'Check supplier identity')

    arith = _bucket(
        lambda n: (n.startswith('Line ') and (n.endswith('Extension') or n.endswith('Taxable value and GST') or n.endswith('Arithmetic')))
        or n in ('Invoice net', 'Invoice tax', 'Invoice gross', 'GST components', 'Printed rounding'),
        'Totals and line math reconcile',
        'Calculation mismatch',
    )
    commercial = _bucket(
        lambda n: (n.startswith('Line ') and (n.endswith('Net price') or n.endswith('Terms'))) or n == 'Supplier variance',
        'Rates within allowed tolerances',
        'Price / commercial issue',
    )
    delivery = _bucket(
        lambda n: n.startswith(('Order ', 'Receipt ', 'Value ')) or (n.startswith('Line ') and (n.endswith('Order and receipt') or n.endswith('Capacity'))),
        'Quantities covered by PO & GRN',
        'PO / delivery issue',
    )
    return [
        dict(id='identity', label='Supplier Identity', status=id_status, detail=id_detail),
        dict(id='arithmetic', label='Arithmetic', **arith),
        dict(id='commercial', label='Commercial (Price)', **commercial),
        dict(id='delivery', label='Delivery (Quantity)', **delivery),
    ]


def vendor_matches(run, vendors, po_lines=None, receipts=None, pending_vendors=None):
    """Classify supplier identity strictly from register evidence, separate from extraction confidence.

    States:
      - insufficient_evidence: missing/unreadable identifier with no credible match
      - suspended: definitive single match to a suspended vendor
      - potential_suspension: name-only or ambiguous match involving a suspended vendor
      - pending_onboarding: matches an open onboarding request awaiting Vendor Master import
      - exact_unverified: unique approved exact match whose scan reading needs human confirmation
      - ambiguous: multiple credible vendors share similar names/GSTINs
      - mismatch: single credible candidate with discrepancy (or explicit PO pointing to another vendor)
      - unregistered: readable GSTIN present, zero credible matches (regardless of verified flag)
    """
    from zamp_ap.rules import normalise_name, same_supplier_name

    ev = run.get('evidence') or {}
    printed_name = str(ev.get('supplier', {}).get('value') or '').strip()
    printed_id = str(ev.get('identity', {}).get('value') or '').strip()
    p_gst = _gstin_parts(printed_id)
    clean_id = p_gst['clean']
    identity_verified = bool(ev.get('identity', {}).get('verified'))
    supplier_verified = bool(ev.get('supplier', {}).get('verified'))
    norm_printed = normalise_name(printed_name)
    printed_tokens = set(norm_printed.split()) if norm_printed else set()

    # Collect invoice item codes & explicitly printed PO numbers to corroborate/detect conflicting vendors.
    inv_codes = set()
    printed_pos = set()
    for i in range(1, int(run.get('count') or 0) + 1):
        code = str(ev.get(f'{i}.code', {}).get('value') or '').strip().upper()
        po_ref = str(ev.get(f'{i}.po', {}).get('value') or '').strip().upper()
        if code:
            inv_codes.add(code)
        if po_ref:
            printed_pos.add(po_ref)

    po_by_vendor = {}
    vendor_by_po = {}
    for p in po_lines or []:
        vid = str(p.get('vendor_id') or '')
        code = str(p.get('item_code') or '').strip().upper()
        pid = str(p.get('po_id') or '').strip().upper()
        if vid and code:
            po_by_vendor.setdefault(vid, set()).add(code)
        if vid and pid:
            vendor_by_po.setdefault(pid, set()).add(vid)

    # Identify any registered vendor(s) tied to PO numbers explicitly printed on the invoice.
    po_conflict_vids = set()
    for po_ref in printed_pos:
        po_conflict_vids.update(vendor_by_po.get(po_ref, set()))

    ranked = []
    for v in vendors or []:
        vid = str(v.get('vendor_id') or '')
        legal = str(v.get('legal_name') or '')
        ref = str(v.get('identity_reference') or '')
        status = str(v.get('status') or 'approved').capitalize()
        r_gst = _gstin_parts(ref)
        clean_ref = r_gst['clean']

        dist = _edit_distance(clean_id, clean_ref) if (clean_id and clean_ref) else 99
        # Highlight exact mismatch indices when printed and registered IDs share length with <= 3 typos.
        diff_positions = (
            [idx for idx, (ca, cb) in enumerate(zip(clean_id, ref.upper())) if ca != cb]
            if (clean_id and len(clean_id) == len(ref) and 1 <= dist <= 3)
            else []
        )

        # Cross-check independent identifiers: legal name (also stripping generic suffixes like LLP/Pvt/Ltd
        # so 'BHARAT STORES' matches both 'Bharat Stores LLP' and 'Bharat Stores Pvt Ltd' as ambiguous),
        # embedded PAN, state code, and open PO item codes.
        norm_legal = normalise_name(legal)
        legal_tokens = set(norm_legal.split()) if norm_legal else set()
        _suffixes = {'llp', 'pvt', 'ltd', 'inc', 'co', 'corp', 'limited', 'private'}
        core_printed = printed_tokens - _suffixes
        core_legal = legal_tokens - _suffixes
        name_exact = bool(printed_name and legal and same_supplier_name(printed_name, legal))
        raw_overlap = (len(printed_tokens & legal_tokens) / max(1, len(printed_tokens | legal_tokens))) if (printed_tokens and legal_tokens) else 0.0
        core_overlap = (len(core_printed & core_legal) / max(1, len(core_printed | core_legal))) if (core_printed and core_legal) else 0.0
        overlap = max(raw_overlap, core_overlap)
        pan_match = bool(p_gst['pan'] and r_gst['pan'] and p_gst['pan'] == r_gst['pan'])
        state_match = bool(p_gst['state'] and r_gst['state'] and p_gst['state'] == r_gst['state'])
        po_overlap_codes = sorted(inv_codes & po_by_vendor.get(vid, set())) if inv_codes else []
        po_item_overlap = len(po_overlap_codes)
        has_po_conflict = vid in po_conflict_vids

        is_exact_id = bool(clean_id and dist == 0)
        is_suspended = (status.lower() == 'suspended')
        # Classify close matches from supplier identity signals (or an explicit printed PO reference).
        # Generic SKU overlap alone stays corroborative so a brand-new supplier stays unregistered.
        is_close = is_exact_id or (1 <= dist <= 3) or pan_match or name_exact or overlap >= 0.6 or has_po_conflict

        if is_suspended and is_exact_id and (identity_verified or name_exact):
            hint = 'Suspended in vendor register — KYC hold'
        elif is_suspended and is_close:
            hint = 'Possible match to suspended vendor — verify before rejecting'
        elif is_exact_id and not (identity_verified and supplier_verified):
            hint = 'Matches vendor register · confirm PDF reading'
        elif is_exact_id:
            hint = 'Exact GSTIN match · check legal name'
        elif dist == 1:
            hint = '1 character differs from PDF GSTIN'
        elif 2 <= dist <= 3:
            hint = f'{dist} characters differ from PDF GSTIN'
        elif pan_match:
            hint = 'Embedded PAN matches · GSTIN differs'
        elif has_po_conflict and not (name_exact or overlap >= 0.6):
            hint = 'Owns PO number printed on invoice'
        elif not clean_id and (name_exact or overlap >= 0.6):
            hint = 'Similar name · check missing GSTIN on PDF'
        elif name_exact or overlap >= 0.6:
            hint = 'Legal name matches — GSTIN differs'
        elif po_item_overlap:
            hint = f'Matches {po_item_overlap} item code{"s" if po_item_overlap != 1 else ""} on open PO'
        else:
            hint = 'Loaded in current dataset'

        sort_key = (0 if is_close else 1, 0 if is_exact_id else 1, 0 if (is_suspended and is_exact_id) else 1, dist, -po_item_overlap, -overlap, legal.casefold())
        ranked.append((sort_key, dict(
            vendor_id=vid, legal_name=legal, identity_reference=ref, status=status,
            is_exact_id=is_exact_id, name_exact=name_exact, pan_match=pan_match,
            state_match=state_match, po_item_overlap=po_item_overlap,
            po_overlap_codes=po_overlap_codes, has_po_conflict=has_po_conflict,
            is_suspended=is_suspended, is_close=is_close, dist=dist,
            diff_positions=diff_positions, hint=hint,
            pan=r_gst['pan'], state=r_gst['state'], checksum_ok=r_gst['checksum_ok'],
        )))

    ranked.sort(key=lambda item: item[0])
    candidates = [item[1] for item in ranked]
    close_candidates = [c for c in candidates if c['is_close']]
    exact_id_matches = [c for c in candidates if c['is_exact_id']]
    top = close_candidates[0] if close_candidates else (candidates[0] if candidates else None)

    # Check if this invoice matches a separate pending onboarding request awaiting Vendor Master import.
    pending_match = None
    for p_gstin, req in (pending_vendors or {}).items():
        clean_p = re.sub(r'[^A-Z0-9]', '', str(p_gstin or req.get('identity_reference') or '').upper())
        if clean_id and clean_p and clean_id == clean_p:
            pending_match = dict(req, identity_reference=clean_p)
            break
        if printed_name and same_supplier_name(printed_name, req.get('legal_name', '')):
            pending_match = dict(req, identity_reference=clean_p)
            break

    has_exact_unverified = bool(
        len(exact_id_matches) == 1 and not exact_id_matches[0]['is_suspended']
        and not (identity_verified and supplier_verified)
    )
    has_close_match = bool(close_candidates)

    # Strict separation of extraction confidence vs. register existence vs. authorization:
    # never turn an unknown supplier into a mismatch simply because the scan was verified.
    if not clean_id and not close_candidates and not pending_match:
        state = 'insufficient_evidence'
    elif (run.get('vendor_status') == 'suspended'
          or (len(exact_id_matches) == 1 and exact_id_matches[0]['is_suspended']
              and (identity_verified or exact_id_matches[0]['name_exact']))):
        state = 'suspended'
    elif any(c['is_suspended'] for c in close_candidates):
        # Name-only or ambiguous match involving a suspended vendor warrants caution, not definitive rejection.
        state = 'potential_suspension'
    elif pending_match and not exact_id_matches:
        state = 'pending_onboarding'
    elif has_exact_unverified and exact_id_matches[0]['name_exact']:
        state = 'exact_unverified'
    elif has_exact_unverified and not printed_name:
        state = 'exact_unverified'
    elif len(close_candidates) > 1:
        state = 'ambiguous'
    elif has_close_match:
        state = 'mismatch'
    else:
        state = 'unregistered'

    # Build side-by-side multi-identifier comparison rows for single-candidate states.
    identifiers = []
    if top and state in ('suspended', 'potential_suspension', 'exact_unverified', 'mismatch'):
        identifiers.append(dict(
            label='Legal Name', printed=printed_name or 'Missing',
            register=top['legal_name'],
            status='ok' if top['name_exact'] else ('bad' if supplier_verified else 'warn'),
            diff_positions=[],
        ))
        identifiers.append(dict(
            label='GSTIN / ID', printed=printed_id or 'Missing',
            register=top['identity_reference'],
            status='ok' if top['is_exact_id'] else ('bad' if identity_verified else 'warn'),
            diff_positions=top['diff_positions'],
        ))
        if p_gst['pan'] or top['pan']:
            identifiers.append(dict(
                label='PAN (chars 3–12)', printed=p_gst['pan'] or '—',
                register=top['pan'] or '—',
                status='ok' if top['pan_match'] else ('bad' if (p_gst['pan'] and top['pan'] and identity_verified) else 'warn'),
                diff_positions=[],
            ))
        if p_gst['state'] or top['state']:
            identifiers.append(dict(
                label='State Code', printed=p_gst['state'] or '—',
                register=top['state'] or '—',
                status='ok' if top['state_match'] else ('bad' if (p_gst['state'] and top['state'] and identity_verified) else 'warn'),
                diff_positions=[],
            ))
        if p_gst['checksum_ok'] is not None:
            identifiers.append(dict(
                label='GSTIN Checksum', printed='Valid Mod-36' if p_gst['checksum_ok'] else 'Invalid digit',
                register='Valid Mod-36' if top['checksum_ok'] else 'Check register',
                status='ok' if p_gst['checksum_ok'] else 'warn',
                diff_positions=[],
            ))
        if po_lines is not None and inv_codes:
            identifiers.append(dict(
                label='Open PO Items', printed=f'{len(inv_codes)} item(s) on PDF',
                register=f"{top['po_item_overlap']} matching" if top['po_item_overlap'] else 'No overlap',
                status='ok' if top['po_item_overlap'] else 'info',
                diff_positions=[],
            ))

    printed = dict(
        name=printed_name, gstin=printed_id, state=p_gst['state'],
        pan=p_gst['pan'], checksum_ok=p_gst['checksum_ok'],
        page=ev.get('identity', {}).get('page') or ev.get('supplier', {}).get('page') or 1,
    )

    # Explain exactly which identifier(s) triggered a suspended or potential-suspension warning.
    suspended_match_signals = []
    if state in ('suspended', 'potential_suspension') and top:
        susp_cand = next((c for c in close_candidates if c['is_suspended']), top)
        if susp_cand['is_exact_id']:
            suspended_match_signals.append('Exact GSTIN (verified)' if identity_verified else 'Exact GSTIN (unverified scan)')
        if susp_cand['name_exact']:
            suspended_match_signals.append('Legal Name (verified)' if supplier_verified else 'Legal Name (unverified scan)')
        elif susp_cand['is_close'] and not susp_cand['is_exact_id']:
            suspended_match_signals.append('Similar Legal Name / GSTIN (weak match)')
        if susp_cand['pan_match']:
            suspended_match_signals.append('Embedded PAN')
        if susp_cand['state_match']:
            suspended_match_signals.append('State Code')
        if len(close_candidates) > 1:
            suspended_match_signals.append(f'{len(close_candidates)} ambiguous register matches')
        if not suspended_match_signals:
            suspended_match_signals.append('Vendor register status')
    suspended_scan_unverified = bool(state in ('suspended', 'potential_suspension') and not (identity_verified and supplier_verified))

    # Project run['checks'] into 4 independent control verdicts (no numeric auto-rejection).
    sup_check_ok = next((c.get('ok') for c in (run.get('checks') or []) if c.get('name') == 'Supplier'), None)
    controls = control_verdicts(run, 'ok' if sup_check_ok else state)

    return dict(
        state=state,
        has_exact_unverified=has_exact_unverified,
        exact_unverified_field='identity' if not identity_verified else 'supplier',
        has_close_match=has_close_match,
        total_vendors=len(candidates),
        candidates=candidates,
        ambiguous_candidates=close_candidates if state in ('ambiguous', 'potential_suspension') else [],
        pending_request=pending_match,
        top_vendor=top if state in ('suspended', 'potential_suspension', 'exact_unverified', 'mismatch') else None,
        identifiers=identifiers,
        controls=controls,
        printed=printed,
        suspended_match_signals=suspended_match_signals,
        suspended_scan_unverified=suspended_scan_unverified,
    )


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


def verification_plan(run, vendors, po_lines=None):
    """Separate root-cause unverified reading fields from cascading downstream checks.

    Also centralizes 1–3 char Buyer GSTIN typo detection against PO buyers and classifies
    OCR timeouts / unreadable scans (4+ unverified scan fields) into one clean bucket.
    """
    evidence = run.get('evidence') or {}
    checks = run.get('checks') or []
    # Skip secondary "Line N basis" reading holds when line N already failed arithmetic math.
    math_bad_lines = {
        c['name'].split()[1] for c in checks
        if not c.get('ok') and c['name'].startswith('Line ')
        and (c['name'].endswith('Taxable value and GST') or c['name'].endswith('Extension'))
    }
    raw_keys = []
    seen = set()
    for check in checks:
        name = str(check.get('name') or '')
        if check.get('ok'):
            continue
        if name.startswith('Reading · '):
            key = name.split()[-1]
            if key not in evidence or key in seen:
                continue
            line, _, field = key.rpartition('.')
            if line and field == 'basis' and line in math_bad_lines:
                continue
            seen.add(key)
            raw_keys.append(key)
        elif name == 'Invoice date' and check.get('ok') is False and 'date' in evidence and 'date' not in seen:
            seen.add('date')
            raw_keys.append('date')

    # Keep a predictable human-friendly order: header identity/ref/totals first, then line fields.
    header_order = ('supplier', 'identity', 'invoice', 'date', 'buyer', 'currency', 'net', 'tax', 'gross')
    line_order = ('po', 'receipt', 'code', 'description', 'qty', 'unit', 'rate', 'percent', 'basis', 'gross')

    def _sort_key(k):
        if k in header_order:
            return (0, 0, header_order.index(k), k)
        line, sep, field = k.rpartition('.')
        if sep and line.isdigit():
            idx = line_order.index(field) if field in line_order else 99
            return (1, int(line), idx, k)
        return (2, 0, 99, k)

    # Collect PO buyer IDs (preferring the matched supplier's POs) for centralized Buyer GSTIN typo matching.
    buyer_pool = []
    if po_lines:
        vid = run.get('vendor') or ''
        vendor_buyers = sorted({str(p.get('buyer_id') or '').strip() for p in po_lines if vid and p.get('vendor_id') == vid and p.get('buyer_id')})
        buyer_pool = vendor_buyers or sorted({str(p.get('buyer_id') or '').strip() for p in po_lines if p.get('buyer_id')})

    def _buyer_match(raw_val):
        clean_b = re.sub(r'[^A-Z0-9]', '', raw_val.upper())
        if not clean_b or not buyer_pool:
            return None, False
        scored = []
        for cand in buyer_pool:
            clean_c = re.sub(r'[^A-Z0-9]', '', cand.upper())
            if not clean_c:
                continue
            dist = _edit_distance(clean_b, clean_c)
            if dist == 0:
                return None, True
            if 1 <= dist <= 3:
                diffs = (
                    [idx for idx, (ca, cb) in enumerate(zip(clean_b, clean_c)) if ca != cb]
                    if len(clean_b) == len(clean_c) else []
                )
                scored.append((dist, cand, diffs))
        scored.sort(key=lambda x: x[0])
        if len(scored) == 1 or (len(scored) > 1 and scored[0][0] < scored[1][0]):
            dist, best, diffs = scored[0]
            return dict(
                value=best,
                dist=dist,
                diff_positions=diffs,
                hint=f'{dist} character{"" if dist == 1 else "s"} differ{"" if dist != 1 else "s"} from PO buyer',
            ), False
        return None, False

    ordered_keys = sorted(raw_keys, key=_sort_key)
    fields = []
    for k in ordered_keys:
        f = evidence.get(k) or {}
        raw_val = str(f.get('value') or '').strip()
        raw_page = f.get('page')
        page = int(raw_page) if str(raw_page or '').isdigit() and int(raw_page) > 0 else 1
        suggestion, exact_match = _buyer_match(raw_val) if k == 'buyer' else (None, False)
        fields.append(dict(
            key=k,
            label=field_label(k),
            value=raw_val,
            page=page,
            has_box=bool(f.get('box')),
            missing=not bool(raw_val),
            placeholder='YYYY-MM-DD' if k == 'date' else ('excl or incl' if k.endswith('.basis') else 'Printed value'),
            suggestion=suggestion,
            exact_match=exact_match,
        ))

    # Detect whether an eligible approved supplier + GSTIN pair can be confirmed atomically alongside extra fields.
    sup_page = supplier_confirmation_page(run, vendors) if vendors else None
    non_supplier_fields = [item for item in fields if item['key'] not in ('supplier', 'identity')] if sup_page else list(fields)

    # Count downstream automated checks that will re-run automatically once root readings are verified.
    cascade_names = {
        'Supplier', 'Buyer', 'Duplicate risk', 'Supplier variance',
        'Invoice net', 'Invoice tax', 'Invoice gross', 'GST components',
    }
    cascade_suffixes = ('Order and receipt', 'Arithmetic', 'Extension', 'Price', 'Capacity')
    cascading_count = 0
    if fields:
        for check in checks:
            if check.get('ok'):
                continue
            cname = str(check.get('name') or '')
            if cname in cascade_names or (cname.startswith('Line ') and cname.endswith(cascade_suffixes)):
                cascading_count += 1

    # Centralized blocker bucket: OCR timeout -> Unreadable scan (4+ fields) -> Inline 1–3 field fix.
    if run.get('ocr_timed_out') and not run.get('ocr_rows'):
        bucket = 'ocr_timeout'
    elif len(fields) >= 4 and run.get('verification_mode') == 'math_erp':
        bucket = 'unreadable_scan'
    elif fields:
        bucket = 'inline_fields'
    else:
        bucket = 'none'

    root_count = ((1 if sup_page else 0) + len(non_supplier_fields)) if sup_page else len(fields)
    if bucket == 'ocr_timeout':
        headline = 'OCR timed out'
        subtitle = 'Retry reading to verify the printed text.'
    elif bucket == 'unreadable_scan':
        headline = f'Scan unreadable · {len(fields)} fields unconfirmed'
        # Concise 3-action copy for blurry scans (Accept / Mail / Reject).
        subtitle = 'Blurry scan — accept readings, mail supplier, or reject.'
    elif root_count == 1:
        headline = 'One verification required'
        subtitle = 'Confirm or fix below to re-run automated checks.'
    else:
        headline = f'{root_count} verifications required'
        subtitle = 'Confirm or edit below in one step.'

    return dict(
        bucket=bucket,
        fields=fields,
        non_supplier_fields=non_supplier_fields,
        supplier_pair_page=sup_page,
        cascading_count=cascading_count,
        root_count=root_count,
        headline=headline,
        subtitle=subtitle,
    )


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
    """Build concise root-cause messages, suppressing false PO/GST errors caused by unverified inputs."""
    ev = run.get('evidence', {})
    checks = run.get('checks', [])
    items = []
    for c in checks:
        if c.get('ok'):
            continue
        name = c['name']
        if name == 'Buyer':
            # Do not claim Buyer GSTIN failed PO matching when the buyer reading itself is unverified.
            if ev.get('buyer', {}).get('verified'):
                buyer_val = ev.get('buyer', {}).get('value') or 'missing'
                items.append(f'Buyer GSTIN ({buyer_val}) did not match any purchase order for this supplier.')
        elif name.startswith('Line ') and (name.endswith('Taxable value and GST') or name.endswith('Extension')):
            ln = name.split()[1]
            # Surface the actual check detail (including tax basis / GST math) instead of a misleading raw product.
            detail = (c.get('detail') or '').strip()
            msg = f'Line {ln} math mismatch \u2014 {detail}.' if detail else f'Line {ln} math mismatch.'
            if msg not in items:
                items.append(msg)
        elif name in ('Invoice net', 'Invoice gross') and c.get('ok') is False:
            label = 'Subtotal' if name == 'Invoice net' else 'Invoice total'
            items.append(f'{label} mismatch \u2014 {c["detail"]}.')
    for c in checks:
        # Only report GST summary mismatch when net and total readings are both verified.
        if (c['name'] == 'GST components' and c.get('ok') is False
                and ev.get('net', {}).get('verified') and ev.get('gross', {}).get('verified')
                and not any('mismatch' in x for x in items)):
            items.append(f'GST summary mismatch \u2014 {c["detail"]}.')
    issues = reading_issues(run)
    if run.get('verification_mode') == 'math_erp' and len(issues) >= 4:
        # Collapse widespread scan failures into one honest summary instead of 20+ repetitive bullets.
        items.append(f'OCR could not verify {len(issues)} printed fields on this scan.')
    else:
        for issue in issues:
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
        elif message.startswith('Gmail reply from '):
            text = message.split(' · ')[0] + ' · ' + (message.split(' · ')[1] if ' · ' in message else 'Email reply')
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
