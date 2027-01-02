"""Read-only inbox presentation. Eligibility and posting stay in the existing routes."""
from datetime import datetime, timezone, timedelta
from zamp_ap.worker import gross
from zamp_ap.procurement import money

_IST = timezone(timedelta(hours=5, minutes=30))


def _format_ist(iso_str):
    """Format an ISO-8601 UTC timestamp into compact IST display text for Manager logs."""
    if not iso_str:
        return ''
    try:
        dt = datetime.fromisoformat(str(iso_str))
        if not dt.tzinfo:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(_IST).strftime('%d %b, %I:%M %p IST')
    except (ValueError, TypeError):
        return ''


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


def manager_summary(s, runs, work, routes, policy):
    """Build the read-only Finance Manager executive view model (KPIs, sign-off queue, risk watch, activity)."""
    cap = int(policy['finance'])
    cap_label = f'\u20b9{cap:,}'

    def inv_gross(r):
        # Return verified INR paise (0 if unverified/non-INR) for sorting and totals.
        return gross(r) if known(r) else 0

    def sup_name(r):
        return ((r.get('evidence') or {}).get('supplier') or {}).get('value') or 'Unknown supplier'

    def inv_ref(r):
        return ((r.get('evidence') or {}).get('invoice') or {}).get('value') or r.get('name', '')

    # Partition runs into the four executive workbench tabs without mutating state.
    signoff_ready = [
        r for r in runs
        if work[r['id']]['bucket'] == 'Ready'
        and routes.get(r['id']) == 'Finance Manager'
        and not r.get('competition')
    ]
    escalated = [
        r for r in runs
        if r.get('status') == 'Needs review' and r.get('manager_escalated')
    ]

    signoff_queue = [
        dict(run=r, kind='above_cap', amount_paise=inv_gross(r), reason=f'PO & GRN verified · Exceeds {cap_label} AP limit')
        for r in signoff_ready
    ] + [
        dict(run=r, kind='escalated', amount_paise=inv_gross(r), reason=(r.get('manager_escalated') or {}).get('reason') or 'Escalated by AP')
        for r in escalated
    ]
    # Show highest-value sign-offs and escalations first so the Manager focuses on material exposure.
    signoff_queue.sort(key=lambda item: (item['kind'] != 'above_cap', -item['amount_paise']))

    all_ready = [
        dict(run=r, above_cap=(routes.get(r['id']) == 'Finance Manager'), amount_paise=inv_gross(r))
        for r in runs
        if work[r['id']]['bucket'] == 'Ready' and not r.get('competition')
    ]
    all_ready.sort(key=lambda item: (not item['above_cap'], -item['amount_paise']))

    risk_items = [
        r for r in runs
        if r.get('status') == 'Duplicate blocked'
        or work[r['id']].get('excess')
        or r.get('control_hold')
        or r.get('vendor_status') == 'suspended'
        or r.get('matched_vendor_status') == 'suspended'
    ]

    protected_paise = 0
    for r in runs:
        if r.get('status') == 'Duplicate blocked' and known(r):
            protected_paise += gross(r)
        elif work[r['id']].get('excess'):
            protected_paise += int(work[r['id']]['excess'])

    # Build chronological Approval Ledger distinguishing Finance Manager sign-offs from AP approvals.
    ledger = []
    approved_paise = 0
    manager_count = 0
    ap_count = 0
    for r in runs:
        if r.get('status') not in ('Approved', 'Rejected'):
            continue
        dec = r.get('decision') or {}
        actor_txt = str(dec.get('actor', ''))
        is_mgr = actor_txt.startswith('Finance Manager')
        if r.get('status') == 'Approved':
            approved_paise += inv_gross(r)
            if is_mgr:
                manager_count += 1
            else:
                ap_count += 1
        ledger.append(dict(
            run=r,
            status=r['status'],
            actor=actor_txt or 'Reviewer',
            is_manager=is_mgr,
            reason=dec.get('reason') or '',
            amount=rupees(inv_gross(r)) if known(r) else 'Unknown',
            time_raw=dec.get('time') or '',
            time_ist=_format_ist(dec.get('time')),
        ))
    ledger.sort(key=lambda item: item['time_raw'], reverse=True)

    # Aggregate per-supplier exposure and risk flags for the right-hand oversight rail.
    vendor_status_map = {}
    for v in (s.get('data') or {}).get('Vendors', []):
        vname = str(v.get('legal_name') or '').strip()
        if vname:
            vendor_status_map[vname.casefold()] = str(v.get('status') or 'active').strip().lower()

    vendors = {}
    for vname, vstatus in vendor_status_map.items():
        if vstatus == 'suspended':
            display_name = next(
                (str(v.get('legal_name')).strip() for v in s['data']['Vendors'] if str(v.get('legal_name') or '').strip().casefold() == vname),
                vname,
            )
            vendors[vname] = dict(name=display_name, status='suspended', approved_paise=0, open_paise=0,
                                  risk_count=0, overcharge=False, duplicate=False, invoice_count=0)

    for r in runs:
        if r.get('status') == 'Superseded':
            continue
        name = sup_name(r)
        vkey = name.casefold()
        entry = vendors.setdefault(vkey, dict(
            name=name,
            status=vendor_status_map.get(vkey, 'active'),
            approved_paise=0,
            open_paise=0,
            risk_count=0,
            overcharge=False,
            duplicate=False,
            invoice_count=0,
        ))
        entry['invoice_count'] += 1
        amt = inv_gross(r)
        if r.get('status') == 'Approved':
            entry['approved_paise'] += amt
        elif r.get('status') in ('Ready', 'Needs review'):
            entry['open_paise'] += amt
        if r.get('status') == 'Duplicate blocked':
            entry['risk_count'] += 1
            entry['duplicate'] = True
        if work[r['id']].get('excess'):
            entry['risk_count'] += 1
            entry['overcharge'] = True
        if r.get('vendor_status') == 'suspended' or r.get('matched_vendor_status') == 'suspended':
            entry['status'] = 'suspended'

    vendor_watch = []
    for v in vendors.values():
        if v['status'] == 'suspended':
            flag = 'Suspended'
        elif v['duplicate']:
            flag = 'Duplicate'
        elif v['overcharge']:
            flag = 'Overcharge'
        else:
            flag = 'Clean'
        vendor_watch.append(dict(
            name=v['name'],
            status=v['status'],
            flag=flag,
            invoice_count=v['invoice_count'],
            approved=rupees(v['approved_paise']),
            open=rupees(v['open_paise']),
            sort_key=(flag == 'Clean', -(v['open_paise'] + v['approved_paise'])),
        ))
    vendor_watch.sort(key=lambda item: item['sort_key'])
    vendor_watch = vendor_watch[:8]

    # Filter workspace interventions down to Maker-Checker governance actions for the executive feed.
    action_labels = {
        'approve': 'Approved invoice',
        'reject': 'Rejected invoice',
        'escalate-manager': 'Escalated to Manager',
        'return-to-ap': 'Returned to AP',
        'policy': 'Updated AP policy',
    }
    gov_events = [e for e in s.get('interventions', []) if e.get('action') in action_labels]
    activity = []
    for ev in reversed(gov_events[-12:]):
        rid = ev.get('run') or ''
        run_obj = s.get('runs', {}).get(rid)
        activity.append(dict(
            actor=ev.get('actor') or 'Reviewer',
            action=ev.get('action'),
            label=ev.get('detail') or action_labels[ev['action']],
            ref=inv_ref(run_obj) if run_obj else '',
            url=f'/runs/{rid}' if run_obj else '',
            time_ist=_format_ist(ev.get('time')),
        ))

    signoff_paise = sum(inv_gross(r) for r in signoff_ready)
    esc_paise = sum(inv_gross(r) for r in escalated)
    kpis = [
        dict(tab='signoff', key='signoff', label='Needs Your Sign-off', total=rupees(signoff_paise),
             sub=f"{len(signoff_ready)} bill{'' if len(signoff_ready)==1 else 's'} above {cap_label}"),
        dict(tab='signoff', key='escalations', label='AP Escalations', total=rupees(esc_paise),
             sub=f"{len(escalated)} open escalation{'' if len(escalated)==1 else 's'}"),
        dict(tab='risk', key='protected', label='Cash Protected', total=rupees(protected_paise),
             sub=f"{len(risk_items)} flagged or blocked"),
        dict(tab='ledger', key='approved', label='ERP Approved', total=rupees(approved_paise),
             sub=f"{manager_count} Manager · {ap_count} AP"),
    ]

    return dict(
        cap=cap,
        cap_label=cap_label,
        kpis=kpis,
        signoff_queue=signoff_queue,
        all_ready=all_ready,
        risk_items=risk_items,
        ledger=ledger,
        vendor_watch=vendor_watch,
        activity=activity,
        counts=dict(
            signoff=len(signoff_queue),
            ready=len(all_ready),
            risk=len(risk_items),
            ledger=len(ledger),
        ),
    )
