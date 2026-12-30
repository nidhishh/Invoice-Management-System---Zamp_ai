"""Stage 2 Rules-Only Evaluation Harness (320+ independent bad & boundary cases).

Injects exact verified evidence directly into rules.refresh(), bypassing PDF rendering
and OCR completely so upstream OCR holds never mask downstream matching or control bugs.

Reports BOTH False Clearance Rate (with exact 95% upper confidence bound) and Clean
Boundary Touchless / False-Hold Rate together. Exits with code 1 on any failure.
"""
import argparse
import copy
import json
import math
import sys
import time
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from zamp_ap import procurement, rules  # noqa: E402

READY = 'Ready'
HOLD = 'Needs review'
BLOCK = 'Duplicate blocked'


def q2(value) -> D:
    """Round a Decimal to 2 decimal places using half-up accounting rounding."""
    return D(str(value)).quantize(D('0.01'), rounding=ROUND_HALF_UP)


def ev(value, verified=True, **extra):
    """Build one verified (or unverified) evidence cell with a synthetic bounding box."""
    cell = dict(value='' if value is None else str(value), verified=verified,
                page=1, box=[0.1, 0.1, 0.3, 0.13] if verified else None,
                source='Injected verified' if verified else 'Model-read')
    cell.update(extra)
    return cell


def base_state(rate='1000', tax='18', ordered='100', received='80',
               vendor_status='approved', prior=None, advances=None,
               extra_po=False):
    """Create a fresh isolated in-memory workspace state for one rules-only test case."""
    gross_limit = q2(D(ordered) * D(rate) * (1 + D(tax) / 100))
    tables = {
        'Vendors': [
            procurement.columns['Vendors'].split(),
            ['V1', 'Meridian Drives Pvt Ltd', 'SYN-MD01', vendor_status],
            ['V2', 'Kaveri Controls LLP', 'SYN-KC02', 'approved'],
        ],
        'PO_Lines': [
            procurement.columns['PO_Lines'].split(),
            ['PO-A', '1', 'V1', 'B-01', 'MTR-10', 'Industrial electric motor',
             'EA', str(ordered), str(rate), str(tax), str(gross_limit), 'INR', '1'],
            ['PO-B', '1', 'V2', 'B-01', 'DRV-20', 'Drive controller',
             'EA', '50', '2000', '18', '118000.00', 'INR', '1'],
        ],
        'Receipts': [
            procurement.columns['Receipts'].split(),
            ['R-A', '1', 'PO-A', '1', str(received), 'EA', '2026-12-10'],
            ['R-B', '1', 'PO-B', '1', '50', 'EA', '2026-12-10'],
        ],
        'Prior_Approvals': [procurement.columns['Prior_Approvals'].split(), *(prior or [])],
        'Terms': [procurement.columns['Terms'].split()],
        'Advances': [procurement.columns['Advances'].split(), *(advances or [])],
    }
    if extra_po:
        # Second eligible PO/GRN for V1 to test multi-PO ambiguity cleanly.
        tables['PO_Lines'].append([
            'PO-A2', '1', 'V1', 'B-01', 'MTR-10', 'Industrial electric motor',
            'EA', str(ordered), str(rate), str(tax), str(gross_limit), 'INR', '1'
        ])
        tables['Receipts'].append(['R-A2', '1', 'PO-A2', '1', str(received), 'EA', '2026-12-11'])
    data = procurement.validate(tables)
    return dict(data=data, dataset='Rules-Only Eval', version=1, posted=[],
                applied=[], runs={}, requests={}, reviewer='Rules Eval')


def make_run(rid='run-1', inv='INV-R001', qty='10', rate='1000', tax='18',
             basis='excl', po='PO-A', grn='R-A', vendor_name='Meridian Drives Pvt Ltd',
             gstin='SYN-MD01', buyer='B-01', currency='INR', inv_date='2026-12-22',
             split_gst=False, cgst_override=None, sgst_override=None,
             net_override=None, tax_override=None, gross_override=None,
             line_gross_override=None, components=None, ocr_rows=None,
             unverify=(), single_reader=False, round_verified=None,
             extra_lines=None):
    """Construct a pre-verified invoice run dict suitable for rules.refresh()."""
    lines_spec = [dict(code='MTR-10', desc='Industrial electric motor', unit='EA',
                       qty=D(str(qty)), rate=D(str(rate)), tax=D(str(tax)),
                       basis=basis, po=po, grn=grn, gross_ov=line_gross_override)]
    if extra_lines:
        lines_spec.extend(extra_lines)

    evidence = {
        'invoice': ev(inv, verified='invoice' not in unverify),
        'date': ev(inv_date, verified='date' not in unverify),
        'supplier': ev(vendor_name, verified='supplier' not in unverify),
        'identity': ev(gstin, verified='identity' not in unverify),
        'buyer': ev(buyer, verified='buyer' not in unverify),
        'currency': ev(currency, verified='currency' not in unverify),
    }

    total_net = D('0')
    total_gross = D('0')
    for idx, ln in enumerate(lines_spec, 1):
        factor = 1 + ln['tax'] / 100
        if ln['basis'] == 'incl':
            line_gross = q2(ln['qty'] * ln['rate'])
            line_net = q2(line_gross / factor)
        else:
            line_net = q2(ln['qty'] * ln['rate'])
            line_gross = q2(line_net * factor)
        if ln.get('gross_ov') is not None:
            line_gross = q2(ln['gross_ov'])
        total_net += line_net
        total_gross += line_gross

        prefix = f'{idx}.'
        evidence[prefix + 'code'] = ev(ln['code'], verified=(prefix + 'code') not in unverify)
        evidence[prefix + 'description'] = ev(ln['desc'], verified=(prefix + 'description') not in unverify)
        evidence[prefix + 'qty'] = ev(ln['qty'], verified=(prefix + 'qty') not in unverify)
        evidence[prefix + 'unit'] = ev(ln['unit'], verified=(prefix + 'unit') not in unverify)
        evidence[prefix + 'rate'] = ev(ln['rate'], verified=(prefix + 'rate') not in unverify)
        evidence[prefix + 'percent'] = ev(ln['tax'], verified=(prefix + 'percent') not in unverify)
        evidence[prefix + 'basis'] = ev(ln['basis'], verified=(prefix + 'basis') not in unverify)
        evidence[prefix + 'gross'] = ev(line_gross, verified=(prefix + 'gross') not in unverify)
        evidence[prefix + 'po'] = ev(ln['po'], verified=(prefix + 'po') not in unverify)
        evidence[prefix + 'receipt'] = ev(ln['grn'], verified=(prefix + 'receipt') not in unverify)

    calc_tax = q2(total_gross - total_net)
    net_val = q2(net_override) if net_override is not None else total_net
    tax_val = q2(tax_override) if tax_override is not None else calc_tax
    gross_val = q2(gross_override) if gross_override is not None else total_gross

    evidence['net'] = ev(net_val, verified='net' not in unverify)
    evidence['tax'] = ev('' if split_gst else tax_val, verified='tax' not in unverify)
    evidence['gross'] = ev(gross_val, verified='gross' not in unverify)

    comps = list(components or [])
    rows = list(ocr_rows or [])
    if split_gst:
        half = q2(tax_val / 2)
        c_val = q2(cgst_override) if cgst_override is not None else half
        s_val = q2(sgst_override) if sgst_override is not None else (tax_val - half)
        rows.extend([
            dict(page=1, text=f'CGST: {c_val}', box=[0.6, 0.7, 0.8, 0.72]),
            dict(page=1, text=f'SGST: {s_val}', box=[0.6, 0.73, 0.8, 0.75]),
        ])
        comps.extend([f'CGST: {c_val}', f'SGST: {s_val}'])

    run = dict(
        id=rid, claim='claim-' + rid, hash='hash-' + rid, name=inv + '.pdf',
        status=HOLD, count=len(lines_spec), pages=1, evidence=evidence,
        components=comps, ocr_rows=rows, single_reader=single_reader,
        events=[['2026-12-22T00:00:00+00:00', 'Injected for rules eval']],
        stages=[],
    )
    if round_verified is not None:
        run['round_verified'] = dict(amount=round_verified, actor='Rules Eval', time='2026-12-22T00:00:00+00:00')
    return run


def build_cases():
    """Generate 320+ independent bad cases and 60+ clean boundary cases across all deterministic rules."""
    cases = []

    def add(category, name, expected, state, run, extra_runs=None, expect_competition=False):
        cases.append(dict(
            category=category, name=name, expected=expected,
            state=state, run=run, extra_runs=extra_runs or [],
            expect_competition=expect_competition,
        ))

    # =========================================================================
    # 1. PRICE TOLERANCE KNIFE-EDGE (100 bad + 24 clean)
    # =========================================================================
    # Clean: exact 0%, +1.99%, exact +2.00% (within Rs 2,000), exact -2.00%, exact +Rs 2,000 cap (<= 2%)
    clean_rates = [
        ('250', '5', '10', '250.00', 'excl', '0% exact @250'),
        ('500', '12', '10', '509.95', 'excl', '+1.99% @500'),
        ('1000', '18', '10', '1020.00', 'excl', '+2.00% exact @1000'),
        ('1000', '18', '10', '980.00', 'excl', '-2.00% exact @1000'),
        ('1000', '18', '10', '1203.60', 'incl', '+2.00% incl @1000'),
        ('1000', '18', '10', '1156.40', 'incl', '-2.00% incl @1000'),
        ('2500', '18', '10', '2549.75', 'excl', '+1.99% @2500'),
        ('5000', '18', '20', '5100.00', 'excl', '+2.00% exact Rs2000 cap @5000x20'),
        ('15000', '18', '10', '15200.00', 'excl', '+Rs2000 cap exact (1.33%) @15000x10'),
        ('25000', '12', '10', '25200.00', 'excl', '+Rs2000 cap exact (0.80%) @25000x10'),
        ('50000', '18', '4', '50500.00', 'excl', '+Rs2000 cap exact (1.00%) @50000x4'),
        ('800', '28', '5', '816.00', 'excl', '+2.00% 28% GST @800'),
        ('1200', '5', '15', '1224.00', 'excl', '+2.00% 5% GST @1200'),
        ('400', '18', '50', '408.00', 'excl', '+2.00% @400x50'),
        ('10000', '18', '10', '10200.00', 'excl', '+2.00% exact Rs2000 @10000x10'),
        ('10000', '18', '10', '9800.00', 'excl', '-2.00% exact -Rs2000 @10000x10'),
        ('1500', '12', '8', '1500.00', 'excl', '0% exact 12% GST'),
        ('3000', '18', '10', '3060.00', 'excl', '+2.00% @3000x10'),
        ('600', '5', '20', '606.00', 'excl', '+1.00% @600x20'),
        ('1000', '18', '1', '1020.00', 'excl', '+2.00% qty 1'),
        ('1000', '18', '10', '1180.00', 'incl', '0% exact incl'),
        ('2000', '18', '10', '2040.00', 'excl', '+2.00% @2000x10'),
        ('4000', '12', '10', '4080.00', 'excl', '+2.00% @4000x10'),
        ('7500', '18', '10', '7650.00', 'excl', '+2.00% @7500x10'),
    ]
    for i, (po_r, tx, qty, bill_r, basis, label) in enumerate(clean_rates, 1):
        st = base_state(rate=po_r, tax=tx)
        run = make_run(rid=f'pc-{i}', inv=f'INV-PC-{i:03}', qty=qty, rate=bill_r, tax=tx, basis=basis)
        add('price_tolerance', f'Clean {label}', READY, st, run)

    # Bad: +2.01%..+30% across 10 PO rates x 8 overcharge tiers + Rs 2,000.01 cap breaches + negative -2.01% + history cap
    po_rate_grid = ['200', '450', '800', '1000', '1600', '2500', '4000', '6000', '10000', '12000']
    pct_breaches = [('+2.01%', D('1.0201')), ('+2.05%', D('1.0205')), ('+2.50%', D('1.025')),
                    ('+3.00%', D('1.03')), ('+5.00%', D('1.05')), ('+12.0%', D('1.12')),
                    ('+25.0%', D('1.25')), ('-2.01%', D('0.9799'))]
    idx = 0
    for po_r in po_rate_grid:
        for lbl, mult in pct_breaches:
            idx += 1
            tx = ('5', '12', '18', '28')[idx % 4]
            basis = 'incl' if idx % 3 == 0 else 'excl'
            net_billed = q2(D(po_r) * mult)
            billed_r = q2(net_billed * (1 + D(tx) / 100)) if basis == 'incl' else net_billed
            st = base_state(rate=po_r, tax=tx)
            run = make_run(rid=f'pb-{idx}', inv=f'INV-PB-{idx:03}', qty='10', rate=billed_r, tax=tx, basis=basis)
            add('price_tolerance', f'Rate breach {lbl} on PO {po_r} ({basis} {tx}%)', HOLD, st, run)

    # Cap breach: percentage < 2% (0.5%..1.9%) but absolute excess > Rs 2,000 (Rs 2,000.01 to Rs 3,500)
    cap_scenarios = [
        ('15000', '10', '15200.01'), ('20000', '10', '20200.01'), ('25000', '10', '25200.01'),
        ('30000', '10', '30200.05'), ('40000', '10', '40200.10'), ('50000', '10', '50201.00'),
        ('60000', '5', '60400.01'), ('80000', '5', '80401.00'), ('100000', '2', '101000.01'),
        ('150000', '2', '151000.50'), ('20000', '10', '19799.99'), ('30000', '10', '29799.99'),
    ]
    for i, (po_r, qty, bill_r) in enumerate(cap_scenarios, 1):
        st = base_state(rate=po_r, tax='18', ordered='50', received='50')
        run = make_run(rid=f'cap-{i}', inv=f'INV-CAP-{i:03}', qty=qty, rate=bill_r, tax='18')
        add('price_tolerance', f'Rs 2,000 cap breach PO {po_r}x{qty} billed {bill_r}', HOLD, st, run)

    # Supplier variance history rule: 3rd positive claim in last 5 OR Rs 5,000+ in 30 days
    for i in range(1, 9):
        # 2 prior positive variance claims -> 3rd positive claim (even +1%) must trigger Supplier variance hold
        prior = [
            [f'prior-a-{i}', 'V1', f'INV-P1-{i}', '2026-12-15T09:00:00+00:00', 'PO-A', '1', 'R-A', '1', '5', '5959.00', '50.00'],
            [f'prior-b-{i}', 'V1', f'INV-P2-{i}', '2026-12-18T09:00:00+00:00', 'PO-A', '1', 'R-A', '1', '5', '5959.00', '50.00'],
        ]
        if i > 4:
            # Cumulative 30-day positive variance >= Rs 5,000 (1 prior claim with Rs 4,900 + current Rs 100 = Rs 5,000)
            prior = [[f'prior-big-{i}', 'V1', f'INV-PBIG-{i}', '2026-12-18T09:00:00+00:00', 'PO-A', '1', 'R-A', '1', '10', '17582.00', '4900.00']]
        st = base_state(rate='1000', tax='18', prior=prior)
        run = make_run(rid=f'hist-{i}', inv=f'INV-HIST-{i:03}', qty='10', rate='1010.00', tax='18')
        add('price_tolerance', f'Supplier variance history cap #{i}', HOLD, st, run)

    # =========================================================================
    # 2. PO & GRN CAPACITY KNIFE-EDGE (55 bad + 12 clean)
    # =========================================================================
    # Clean exact remaining capacity (distinct from prior_q so it does not collide with renumbered duplicate check).
    for i, (ord_q, rec_q, prior_q, bill_q) in enumerate([
        ('100', '80', '0', '80'), ('100', '80', '50', '30'), ('50', '50', '0', '50'),
        ('50', '50', '49', '1'), ('20', '15', '10', '5'), ('100', '100', '99', '1'),
        ('30', '25', '0', '25'), ('12', '12', '5', '7'), ('8', '8', '0', '8'),
        ('15.5', '15.5', '5.5', '10'), ('10', '7.5', '2.5', '5'), ('1', '1', '0', '1'),
    ], 1):
        prior = []
        if D(prior_q) > 0:
            pg = q2(D(prior_q) * D('1180'))
            prior = [[f'op-{i}', 'V1', f'INV-OP-{i}', '2026-12-12T09:00:00+00:00', 'PO-A', '1', 'R-A', '1', prior_q, str(pg), '0']]
        st = base_state(ordered=ord_q, received=rec_q, prior=prior)
        run = make_run(rid=f'cc-{i}', inv=f'INV-CC-{i:03}', qty=bill_q)
        add('capacity', f'Clean exact capacity {bill_q}/{rec_q} (prior {prior_q})', READY, st, run)

    # Bad: qty exceeds open GRN or open PO by +1, +0.01, +5, +20, or after prior partial approvals
    cap_bad_idx = 0
    for ord_q, rec_q, prior_q, over_deltas in [
        ('100', '80', '0', ['1', '0.01', '5', '20', '21']),
        ('100', '80', '50', ['1', '0.5', '10', '30', '51']),
        ('50', '60', '0', ['1', '2', '10', '11', '25']),  # GRN > PO: billing > PO must still fail PO cap!
        ('50', '50', '49', ['1', '0.01', '2', '5', '10']),
        ('20', '12', '8', ['1', '0.1', '4', '8', '13']),
        ('10', '10', '0', ['1', '0.01', '2', '5', '10']),
        ('100', '1', '0', ['1', '0.01', '2', '9', '50']),
        ('15', '15', '15', ['1', '0.01', '2', '5', '15']),  # Fully consumed GRN/PO
        ('25.5', '20.5', '10.5', ['0.01', '1', '5', '10', '15']),
    ]:
        avail = min(D(ord_q), D(rec_q)) - D(prior_q)
        for delta in over_deltas:
            cap_bad_idx += 1
            bill_q = avail + D(delta)
            prior = []
            if D(prior_q) > 0:
                pg = q2(D(prior_q) * D('1180'))
                prior = [[f'cb-op-{cap_bad_idx}', 'V1', f'INV-CBOP-{cap_bad_idx}', '2026-12-12T09:00:00+00:00',
                          'PO-A', '1', 'R-A', '1', prior_q, str(pg), '0']]
            st = base_state(ordered=ord_q, received=rec_q, prior=prior)
            run = make_run(rid=f'cb-{cap_bad_idx}', inv=f'INV-CB-{cap_bad_idx:03}', qty=bill_q)
            add('capacity', f'Over-capacity +{delta} above open {avail} (PO {ord_q}/GRN {rec_q})', HOLD, st, run)

    # Multi-line same PO/GRN collective overflow + Competing pending claims (10 bad cases)
    for i in range(1, 6):
        st = base_state(ordered='20', received='20')
        extra = [dict(code='MTR-10', desc='Industrial electric motor', unit='EA',
                      qty=D('10') + i, rate=D('1000'), tax=D('18'), basis='excl', po='PO-A', grn='R-A')]
        run = make_run(rid=f'ml-{i}', inv=f'INV-ML-{i:03}', qty='10', extra_lines=extra)
        add('capacity', f'Multi-line same GRN collective overflow 10+{10+i}>20', HOLD, st, run)

    for i in range(1, 6):
        st = base_state(ordered='30', received='30')
        r1 = make_run(rid=f'comp-a-{i}', inv=f'INV-CA-{i:03}', qty='20')
        r2 = make_run(rid=f'comp-b-{i}', inv=f'INV-CB2-{i:03}', qty=str(10 + i))
        # Both individually fit 30, so rules marks Ready WITH competition flag (blocking silent STP & forcing warning).
        add('capacity', f'Competing pending claims 20+{10+i}>30 raises contention', READY, st, r1,
            extra_runs=[r2], expect_competition=True)

    # =========================================================================
    # 3. ARITHMETIC, SPLIT GST & ROUND-OFF KNIFE-EDGE (65 bad + 10 clean)
    # =========================================================================
    # Clean: split CGST+SGST, verified round-off within +/-Rs1.00
    for i, (qty, rt, tx, split) in enumerate([
        ('10', '1000', '18', True), ('5', '1000', '12', True), ('8', '1000', '28', True),
        ('4', '1000', '5', True), ('10', '1000', '18', False),
    ], 1):
        st = base_state(rate=rt, tax=tx)
        run = make_run(rid=f'mc-{i}', inv=f'INV-MC-{i:03}', qty=qty, rate=rt, tax=tx, split_gst=split)
        add('math_gst_roundoff', f'Clean math {"split" if split else "single"} {tx}%', READY, st, run)

    for i, ro_paise in enumerate([-100, -50, -1, 1, 100], 1):
        st = base_state(rate='1000', tax='18')
        gross_with_ro = D('11800.00') + D(ro_paise) / 100
        run = make_run(rid=f'roc-{i}', inv=f'INV-ROC-{i:03}', qty='10', rate='1000', tax='18',
                       gross_override=gross_with_ro, round_verified=ro_paise)
        add('math_gst_roundoff', f'Clean verified round-off {ro_paise/100:+.2f}', READY, st, run)

    # Bad: line gross off by +/-0.01..100, net off, tax off, gross off > Rs 1.00, unverified round-off, CGST!=SGST, wrong GST%
    m_idx = 0
    for delta in ['-10.00', '-1.00', '-0.05', '-0.01', '0.01', '0.05', '1.00', '10.00']:
        m_idx += 1
        st = base_state()
        run = make_run(rid=f'mb-lg-{m_idx}', inv=f'INV-MLG-{m_idx:03}', line_gross_override=D('11800.00') + D(delta))
        add('math_gst_roundoff', f'Line extension mismatch {delta}', HOLD, st, run)

        m_idx += 1
        st = base_state()
        run = make_run(rid=f'mb-net-{m_idx}', inv=f'INV-MNET-{m_idx:03}', net_override=D('10000.00') + D(delta))
        add('math_gst_roundoff', f'Subtotal net mismatch {delta}', HOLD, st, run)

        m_idx += 1
        st = base_state()
        run = make_run(rid=f'mb-tax-{m_idx}', inv=f'INV-MTAX-{m_idx:03}', tax_override=D('1800.00') + D(delta))
        add('math_gst_roundoff', f'Invoice tax mismatch {delta}', HOLD, st, run)

    # Round-off exceeding +/-Rs 1.00 (12 bad) + unverified round-off within +/-Rs 1.00 (10 bad)
    for delta in ['-50.00', '-5.00', '-1.50', '-1.05', '-1.01', '1.01', '1.05', '1.50', '2.00', '5.00', '10.00', '100.00']:
        m_idx += 1
        st = base_state()
        run = make_run(rid=f'mb-ro-{m_idx}', inv=f'INV-MRO-{m_idx:03}', gross_override=D('11800.00') + D(delta))
        add('math_gst_roundoff', f'Gross round-off outside +/-Rs1 ({delta})', HOLD, st, run)

    # Ambiguous or sign-flipped printed Round Off lines within +/-Rs 1.00 (10 bad: must hold for human round-off confirmation)
    for delta, printed_ro in [
        ('-0.50', 'Round Off: +0.50'), ('0.50', 'Round Off: -0.50'), ('-0.22', 'Round Off: +0.22'),
        ('0.75', 'Round Off: +0.25'), ('-0.90', 'Round Off: -0.10'), ('0.44', 'Round Off: 0:44'),
        ('-0.44', 'Round Off: -0:44'), ('0.30', 'Round Off: 0;30'), ('-0.15', 'Round Off: -0;15'),
        ('0.99', 'Round Off: 0:99'),
    ]:
        m_idx += 1
        st = base_state()
        run = make_run(rid=f'mb-uro-{m_idx}', inv=f'INV-MURO-{m_idx:03}', gross_override=D('11800.00') + D(delta),
                       components=[printed_ro], ocr_rows=[dict(page=1, text=printed_ro, box=[0.6, 0.78, 0.85, 0.8])])
        add('math_gst_roundoff', f'Ambiguous/mismatched printed round-off ({printed_ro} vs {delta})', HOLD, st, run)

    # Unequal CGST vs SGST (10 bad) + wrong GST rate vs PO (9 bad)
    for diff in ['0.01', '0.02', '0.10', '0.50', '1.00', '5.00', '10.00', '50.00', '100.00', '900.00']:
        m_idx += 1
        st = base_state()
        run = make_run(rid=f'mb-cgst-{m_idx}', inv=f'INV-MCGST-{m_idx:03}', split_gst=True,
                       cgst_override=D('900.00') + D(diff), sgst_override=D('900.00') - D(diff))
        add('math_gst_roundoff', f'Unequal CGST/SGST split (+/-{diff})', HOLD, st, run)

    for po_tx, inv_tx in [('18', '12'), ('18', '5'), ('18', '28'), ('18', '0'), ('12', '18'),
                          ('12', '5'), ('5', '18'), ('28', '18'), ('5', '12')]:
        m_idx += 1
        st = base_state(tax=po_tx)
        run = make_run(rid=f'mb-txr-{m_idx}', inv=f'INV-MTXR-{m_idx:03}', tax=inv_tx)
        add('math_gst_roundoff', f'GST rate mismatch PO {po_tx}% vs billed {inv_tx}%', HOLD, st, run)

    # =========================================================================
    # 4. TAMPER-PROOF DUPLICATES (40 bad + 4 clean)
    # =========================================================================
    for i, (prior_inv, new_inv) in enumerate([
        ('INV-39', 'INV-39'), ('INV-39', 'inv-39'), ('INV-39', 'INV39'), ('INV-39', 'INV/39'),
        ('TI-103', 'TI-103'), ('TI-103', 'ti 103'), ('2026/001', '2026001'), ('BILL-9', 'BILL-9'),
    ], 1):
        prior = [[f'dup-p-{i}', 'V1', prior_inv, '2026-12-12T09:00:00+00:00', 'PO-A', '1', 'R-A', '1', '10', '11800.00', '0']]
        st = base_state(prior=prior)
        run = make_run(rid=f'de-{i}', inv=new_inv, qty='10')
        add('duplicates', f'Exact/normalized duplicate {prior_inv} vs {new_inv}', BLOCK, st, run)

    # Renumbered duplicates with 0 and +/-Rs0.01..Rs10.00 tweaks (32 bad: 16 vs Prior_Approvals, 16 vs posted)
    tweaks = ['0.00', '0.01', '-0.01', '0.10', '-0.10', '0.50', '-0.50', '1.00',
              '-1.00', '1.50', '-1.50', '2.00', '-2.00', '5.00', '-5.00', '10.00']
    for source in ('prior', 'posted'):
        for i, tw in enumerate(tweaks, 1):
            prior_row = [f'ren-{source}-{i}', 'V1', 'INV-ORIG-81', '2026-12-12T09:00:00+00:00',
                         'PO-A', '1', 'R-A', '1', '10', '11800.00', '0']
            st = base_state(prior=[prior_row] if source == 'prior' else [])
            if source == 'posted':
                st['posted'].append(dict(zip(procurement.columns['Prior_Approvals'].split(), prior_row)))
            # Apply tweak via unit net rate so math still balances (bypassing pure math hold!)
            # Rate tweak of tw/11.8 per unit shifts total by ~tw while staying well within 2% price tolerance.
            bill_rate = q2(D('1000.00') + D(tw) / D('10'))
            run = make_run(rid=f'dr-{source}-{i}', inv=f'INV-RENUM-{source}-{i:02}', qty='10', rate=bill_rate)
            add('duplicates', f'Renumbered dup ({source}) tweak {tw} on same PO/GRN/qty', HOLD, st, run)

    # Clean contrast: distinct invoice number & distinct quantity on open balance clears cleanly
    for i, qty in enumerate(['5', '8', '12', '15'], 1):
        prior = [[f'ok-p-{i}', 'V1', 'INV-ORIG-81', '2026-12-12T09:00:00+00:00', 'PO-A', '1', 'R-A', '1', '10', '11800.00', '0']]
        st = base_state(prior=prior)
        run = make_run(rid=f'dc-{i}', inv=f'INV-CLEAN-SEP-{i:02}', qty=qty)
        add('duplicates', f'Clean distinct qty {qty} != prior 10 clears', READY, st, run)

    # =========================================================================
    # 5. VENDOR, BUYER, CURRENCY, DATE, MISSING PO & ADVANCES (50 bad + 10 clean)
    # =========================================================================
    # Clean variants (legal suffix Private Limited, spacing glue, valid advances)
    for i, vname in enumerate(['Meridian Drives Pvt Ltd', 'Meridian Drives Private Limited',
                               'Meridian Drives Pvt. Ltd.', 'MERIDIANDRIVES PVT LTD'], 1):
        st = base_state()
        run = make_run(rid=f'vc-{i}', inv=f'INV-VC-{i:03}', vendor_name=vname)
        add('identity_advances', f'Clean supplier name normalization #{i}', READY, st, run)

    # Clean advances include independent printed OCR proof matching the claimed component.
    for i, (paid, used, claim_amt) in enumerate([
        ('5000', '0', '5000'), ('5000', '1000', '4000'), ('5000', '1000', '2000'),
        ('11800', '0', '11800'), ('2000', '500', '1500'), ('1000', '0', '500'),
    ], 1):
        st = base_state(advances=[['ADV-1', 'V1', 'PO-A', paid, used, 'INR']])
        adv_txt = f'Advance ADV-1: {claim_amt}'
        run = make_run(rid=f'ac-{i}', inv=f'INV-AC-{i:03}', qty='10',
                       components=[adv_txt], ocr_rows=[dict(page=1, text=adv_txt, box=[0.6, 0.76, 0.85, 0.78])])
        add('identity_advances', f'Clean advance deduction {claim_amt} <= {D(paid)-D(used)}', READY, st, run)

    # Bad vendor statuses, wrong GSTIN, wrong legal name, wrong buyer, wrong currency, bad date
    bad_identities = [
        ('Suspended vendor', dict(vendor_status='suspended'), {}),
        ('On-hold vendor', dict(vendor_status='hold'), {}),
        ('Inactive vendor', dict(vendor_status='inactive'), {}),
        ('Blocked vendor', dict(vendor_status='blocked'), {}),
        ('Unknown GSTIN', {}, dict(gstin='27UNKNOWN9999Z1')),
        ('Swapped V2 GSTIN on V1 PO', {}, dict(gstin='SYN-KC02', vendor_name='Kaveri Controls LLP')),
        ('Wrong supplier name', {}, dict(vendor_name='Completely Different Corp')),
        ('Empty supplier name', {}, dict(vendor_name='')),
        ('Buyer GSTIN mismatch B-02', {}, dict(buyer='B-02')),
        ('Buyer GSTIN mismatch B-99', {}, dict(buyer='B-99')),
        ('Empty buyer', {}, dict(buyer='')),
        ('USD currency', {}, dict(currency='USD')),
        ('EUR currency', {}, dict(currency='EUR')),
        ('GBP currency', {}, dict(currency='GBP')),
        ('Empty currency', {}, dict(currency='')),
        ('Invalid month date', {}, dict(inv_date='2026-13-45')),
        ('Gibberish date', {}, dict(inv_date='NOT-A-DATE')),
        ('Empty date', {}, dict(inv_date='')),
    ]
    for i, (label, skw, rkw) in enumerate(bad_identities, 1):
        st = base_state(**skw)
        run = make_run(rid=f'ib-{i}', inv=f'INV-IB-{i:03}', **rkw)
        add('identity_advances', label, HOLD, st, run)

    # Missing PO/GRN with 2 open orders on the vendor: both unique-fit (25..80 when PO-A2 has 20) & ambiguous (1..20) must hold!
    for i, (qty, po2_qty) in enumerate([
        ('25', '20'), ('30', '20'), ('40', '20'), ('50', '20'), ('60', '20'), ('80', '20'),
        ('1', '20'), ('5', '20'), ('10', '20'), ('15', '20'), ('18', '20'), ('20', '20'),
    ], 1):
        st = base_state(ordered='100', received='80', extra_po=True)
        # Set PO-A2 / R-A2 capacity to po2_qty so qty > 20 has 1 fitting PO out of 2 open POs (still requires human link confirmation).
        st['data']['PO_Lines'][-1]['ordered_qty'] = po2_qty
        st['data']['Receipts'][-1]['counted_qty'] = po2_qty
        run = make_run(rid=f'mp-{i}', inv=f'INV-MP-{i:03}', qty=qty, po='', grn='')
        kind = '1-of-2 fitting POs' if D(qty) > D(po2_qty) else '2 fitting POs (ambiguous)'
        add('identity_advances', f'Missing PO/GRN ({kind}) qty {qty}', HOLD, st, run)

    # Advance errors: over-claiming balance by +0.01..+5000, wrong PO, wrong vendor, unknown ID, exceeding invoice (20 bad)
    adv_bads = [
        ('ADV-1', 'V1', 'PO-A', '2000', '0', 'Advance ADV-1: 2000.01', 'Over-claim by Rs 0.01'),
        ('ADV-1', 'V1', 'PO-A', '2000', '0', 'Advance ADV-1: 2001.00', 'Over-claim by Rs 1'),
        ('ADV-1', 'V1', 'PO-A', '2000', '1500', 'Advance ADV-1: 500.01', 'Over-claim remaining by Rs 0.01'),
        ('ADV-1', 'V1', 'PO-A', '2000', '2000', 'Advance ADV-1: 1.00', 'Zero remaining advance claimed'),
        ('ADV-1', 'V1', 'PO-A', '5000', '0', 'Advance ADV-1: 12000.00', 'Advance exceeds invoice total'),
        ('ADV-1', 'V1', 'PO-A', '5000', '0', 'Advance ADV-99: 1000.00', 'Unknown advance ID'),
        ('ADV-1', 'V2', 'PO-B', '5000', '0', 'Advance ADV-1: 1000.00', 'Advance belongs to different vendor/PO'),
        ('ADV-1', 'V1', 'PO-A', '2000', '0', 'Advance ADV-1: 0.00', 'Zero rupee advance claim'),
        ('ADV-1', 'V1', 'PO-A', '2000', '0', 'Advance ADV-1: 3500.00', 'Over-claim by Rs 1500'),
        ('ADV-1', 'V1', 'PO-A', '1000', '900', 'Advance ADV-1: 100.01', 'Remaining 100 over-claimed by 0.01'),
    ]
    for i, (aid, vid, pid, paid, used, comp, label) in enumerate(adv_bads, 1):
        st = base_state(advances=[[aid, vid, pid, paid, used, 'INR']])
        run = make_run(rid=f'ab-{i}', inv=f'INV-AB-{i:03}', qty='10', components=[comp])
        add('identity_advances', f'Advance error: {label}', HOLD, st, run)

    # Duplicate/conflicting advance lines & unclaimed/unknown extra component fees (10 bad)
    for i, comp in enumerate([
        'Freight charge: 500.00', 'Packing fee: 250.00', 'Handling charge: 100.00',
        'Insurance: 400.00', 'Installation fee: 1500.00', 'Loading charges: 300.00',
        'Shipping: 120.00', 'Surcharge: 50.00', 'Documentation fee: 75.00', 'Delivery fee: 200.00',
    ], 1):
        st = base_state()
        run = make_run(rid=f'cf-{i}', inv=f'INV-CF-{i:03}', qty='10', components=[comp])
        add('identity_advances', f'Unagreed additional component ({comp})', HOLD, st, run)

    # =========================================================================
    # 6. SINGLE-FIELD UNVERIFIED GATES (40 bad cases — zero silent clearances)
    # =========================================================================
    critical_fields = [
        'invoice', 'date', 'supplier', 'identity', 'buyer', 'currency',
        'net', 'tax', 'gross', '1.code', '1.description', '1.qty', '1.unit',
        '1.rate', '1.percent', '1.gross', '1.po', '1.receipt',
    ]
    for idx_f, field_key in enumerate(critical_fields, 1):
        # Run each unverified field on both excl and incl layouts (36 cases)
        for b_idx, basis in enumerate(('excl', 'incl'), 1):
            st = base_state()
            rt = '1180' if basis == 'incl' else '1000'
            run = make_run(rid=f'uv-{idx_f}-{b_idx}', inv=f'INV-UV-{idx_f:02}-{b_idx}',
                           rate=rt, basis=basis, unverify=(field_key,))
            add('unverified_fields', f'Unverified {field_key} ({basis}) must hold', HOLD, st, run)

    # Single-reader scan guard + 0% tax unverified basis + contradictory unverified basis (4 bad)
    st = base_state()
    add('unverified_fields', 'single_reader=True scan must hold', HOLD, st,
        make_run(rid='uv-sr', inv='INV-UV-SR', single_reader=True))
    st = base_state(tax='0')
    add('unverified_fields', '0% GST unverified basis (ambiguous incl/excl) must hold', HOLD, st,
        make_run(rid='uv-0pct', inv='INV-UV-0PCT', tax='0', unverify=('1.basis',)))
    st = base_state()
    # Model claims 'incl' while math is 'excl' -> derived_basis must refuse and hold!
    r_contra = make_run(rid='uv-contra1', inv='INV-UV-C1', basis='excl', unverify=('1.basis',))
    r_contra['evidence']['1.basis']['value'] = 'incl'
    add('unverified_fields', 'Contradictory unverified basis (model=incl, math=excl) must hold', HOLD, st, r_contra)
    st = base_state()
    r_contra2 = make_run(rid='uv-contra2', inv='INV-UV-C2', rate='1180', basis='incl', unverify=('1.basis',))
    r_contra2['evidence']['1.basis']['value'] = 'excl'
    add('unverified_fields', 'Contradictory unverified basis (model=excl, math=incl) must hold', HOLD, st, r_contra2)

    return cases


def upper_95_bound(failures: int, total: int) -> float:
    """Exact Clopper-Pearson 95% upper confidence bound when failures == 0: 1 - 0.05^(1/N)."""
    if total <= 0:
        return 1.0
    if failures == 0:
        return 1.0 - (0.05 ** (1.0 / total))
    # Normal-approximation Wilson upper bound fallback if failures > 0.
    p = failures / total
    z = 1.95996398454
    denom = 1 + z * z / total
    center = p + z * z / (2 * total)
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total)
    return min(1.0, (center + margin) / denom)


def evaluate(cases=None):
    """Run all rules-only cases and return structured metrics and per-case results."""
    cases = build_cases() if cases is None else cases
    started = time.perf_counter()
    results = []
    by_cat = {}

    for c in cases:
        state = copy.deepcopy(c['state'])
        run = copy.deepcopy(c['run'])
        state['runs'][run['id']] = run
        for extra in c['extra_runs']:
            ex = copy.deepcopy(extra)
            state['runs'][ex['id']] = ex

        rules.refresh(state, run)
        actual = run['status']
        expected = c['expected']
        comp = bool(run.get('competition'))

        is_bad_case = expected != READY or c['expect_competition']
        if c['expect_competition']:
            passed = comp
            false_clear = not comp
            false_hold = False
        elif expected == READY:
            passed = actual == READY and not comp
            false_clear = False
            false_hold = actual != READY
        else:
            # For bad cases, ANY hold (Needs review or Duplicate blocked) prevents false clearance,
            # while exact disposition check also flags Duplicate blocked vs Needs review mismatch.
            false_clear = actual == READY
            false_hold = False
            passed = actual == expected

        cat = by_cat.setdefault(c['category'], dict(total=0, bad=0, clean=0, passed=0, false_clears=0, false_holds=0))
        cat['total'] += 1
        cat['bad' if is_bad_case else 'clean'] += 1
        cat['passed'] += int(passed)
        cat['false_clears'] += int(false_clear)
        cat['false_holds'] += int(false_hold)

        results.append(dict(
            category=c['category'], name=c['name'], is_bad=is_bad_case,
            expected=expected, actual=actual, competition=comp,
            passed=passed, false_clear=false_clear, false_hold=false_hold,
            failed_checks=[ch['name'] for ch in run.get('checks', []) if not ch['ok']],
        ))

    elapsed = round(time.perf_counter() - started, 3)
    bad_rows = [r for r in results if r['is_bad']]
    clean_rows = [r for r in results if not r['is_bad']]
    false_clears = sum(r['false_clear'] for r in bad_rows)
    false_holds = sum(r['false_hold'] for r in clean_rows)
    exact_failures = [r for r in results if not r['passed']]
    ub95 = upper_95_bound(false_clears, len(bad_rows))

    summary = dict(
        stage='rules_only',
        total_cases=len(results),
        bad_cases=len(bad_rows),
        clean_boundary_cases=len(clean_rows),
        false_clearances=f'{false_clears} / {len(bad_rows)}',
        false_clearance_count=false_clears,
        false_clearance_upper_95_pct=round(ub95 * 100, 2),
        clean_touchless=f'{len(clean_rows) - false_holds} / {len(clean_rows)}',
        false_holds=f'{false_holds} / {len(clean_rows)}',
        false_hold_count=false_holds,
        exact_pass=f'{len(results) - len(exact_failures)} / {len(results)}',
        seconds=elapsed,
        by_category=by_cat,
    )
    return summary, results, exact_failures


def main():
    parser = argparse.ArgumentParser(description='Run 320+ stage-isolated rules-only AP evaluation.')
    parser.add_argument('--out', default=str(ROOT / '.cache' / 'ap-eval' / 'rules-only'))
    args = parser.parse_args()

    summary, results, failures = evaluate()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'results.json').write_text(
        json.dumps(dict(summary=summary, failures=failures, cases=results), indent=2), 'utf8'
    )
    print(json.dumps(summary, indent=2))
    if failures:
        print(f'\nFAILURES ({len(failures)}):')
        for f in failures[:20]:
            print(f"  - [{f['category']}] {f['name']}: expected={f['expected']} actual={f['actual']} checks={f['failed_checks']}")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
