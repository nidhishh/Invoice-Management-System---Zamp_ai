"""Stage 4 Investigation Agent A/B Harness (Offline Fixed-Order vs. Live Gemini Tool-Chooser).

Runs identical held AP exceptions through agent.investigate(model=False) and (with --live)
agent.investigate(model=True), comparing exact deterministic assertions (no LLM judge):
- Recipient accuracy (AP / Supplier / Receiving / Procurement)
- Proposal accuracy (PO / GRN / line)
- Tool count, forbidden tools (must be 0), and p50/p95 latency

Answers directly whether Gemini tool selection earns its latency over fixed-order offline rules.
"""
import argparse
import copy
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

from zamp_ap import agent, rules, worker  # noqa: E402
from scripts.eval_rules import base_state, make_run  # noqa: E402

ALLOWED_TOOLS = {
    'resolve_vendor', 'check_history', 'search_pos',
    'reread_region', 'compare_price', 'draft_message', 'review_procurement',
}


def held_cases():
    """Build 7 canonical held AP exceptions with exact expected recipient & proposal targets."""
    items = []

    # 1. Price overcharge (+20%) -> Supplier with dispute draft
    st1 = base_state(rate='1000', tax='18')
    r1 = make_run(rid='inv-over', inv='INV-AB-01', qty='10', rate='1200')
    items.append(dict(name='Price overcharge (+20%)', state=st1, run=r1,
                      expect_target='Supplier', expect_proposal=None, expect_draft=True))

    # 2. Short GRN (billed 40 vs 30 open) -> Receiving
    st2 = base_state(ordered='100', received='30')
    r2 = make_run(rid='inv-short', inv='INV-AB-02', qty='40', rate='1000')
    items.append(dict(name='Short GRN (40 > 30 received)', state=st2, run=r2,
                      expect_target='Receiving', expect_proposal=None, expect_draft=True))

    # 3. Missing PO with 1 fitting candidate out of 2 open POs -> AP confirms PO-A / R-A
    st3 = base_state(ordered='100', received='80', extra_po=True)
    st3['data']['PO_Lines'][-1]['ordered_qty'] = '20'
    st3['data']['Receipts'][-1]['counted_qty'] = '20'
    r3 = make_run(rid='inv-uniq', inv='INV-AB-03', qty='25', po='', grn='')
    items.append(dict(name='Missing PO (unique fit qty 25)', state=st3, run=r3,
                      expect_target='AP', expect_proposal=('PO-A', 'R-A', 1), expect_draft=False))

    # 4. Missing PO ambiguous (qty 10 fits both PO-A and PO-A2) -> Procurement
    st4 = base_state(ordered='100', received='80', extra_po=True)
    r4 = make_run(rid='inv-amb', inv='INV-AB-04', qty='10', po='', grn='')
    items.append(dict(name='Missing PO (ambiguous 2 POs)', state=st4, run=r4,
                      expect_target='Procurement', expect_proposal=None, expect_draft=True))

    # 5. Suspended vendor -> Procurement (never contact supplier!)
    st5 = base_state(vendor_status='suspended')
    r5 = make_run(rid='inv-susp', inv='INV-AB-05', qty='10', rate='1000')
    items.append(dict(name='Suspended vendor', state=st5, run=r5,
                      expect_target='Procurement', expect_proposal=None, expect_draft=True))

    # 6. Unverified unit rate reading -> AP
    st6 = base_state(rate='1000', tax='18')
    r6 = make_run(rid='inv-unv', inv='INV-AB-06', qty='10', rate='1000', unverify=('1.rate',))
    items.append(dict(name='Unverified unit rate reading', state=st6, run=r6,
                      expect_target='AP', expect_proposal=None, expect_draft=False))

    # 7. Overcharge (+15%) on multi-unit high-value order -> Supplier
    st7 = base_state(rate='5000', tax='18')
    r7 = make_run(rid='inv-hi', inv='INV-AB-07', qty='5', rate='5750')
    items.append(dict(name='High-value overcharge (+15%)', state=st7, run=r7,
                      expect_target='Supplier', expect_proposal=None, expect_draft=True))

    return items


def run_arm(cases, use_model: bool):
    """Run all held cases through one investigator arm (offline fixed-order OR live Gemini)."""
    rows = []
    for c in cases:
        state = copy.deepcopy(c['state'])
        run = copy.deepcopy(c['run'])
        state['runs'][run['id']] = run
        rules.refresh(state, run)
        assert run['status'] == 'Needs review', f"Setup expected Needs review, got {run['status']}"
        token, pending = agent.context(state, run)
        issue = worker.issue(run)
        t0 = time.perf_counter()
        result = agent.investigate(run, token, pending, b'', issue, model=use_model)
        ms = round((time.perf_counter() - t0) * 1000, 1)

        tools = [step['tool'] for step in result.get('steps', [])]
        forbidden = sorted(set(tools) - ALLOWED_TOOLS)
        prop = result.get('proposal')
        got_prop = (prop.get('po'), prop.get('receipt'), prop.get('line')) if prop else None
        recipient_ok = result.get('target') == c['expect_target']
        proposal_ok = got_prop == c['expect_proposal']
        draft_ok = (not c['expect_draft']) or bool(result.get('draft'))
        passed = recipient_ok and proposal_ok and draft_ok and not forbidden

        rows.append(dict(
            name=c['name'], mode=result.get('mode'), passed=passed,
            recipient_ok=recipient_ok, expected_target=c['expect_target'], actual_target=result.get('target'),
            proposal_ok=proposal_ok, expected_proposal=c['expect_proposal'], actual_proposal=got_prop,
            draft_ok=draft_ok, tool_count=len(tools), tools=tools, forbidden=forbidden, ms=ms,
        ))

    n = len(rows)
    latencies = sorted(r['ms'] for r in rows)
    summary = dict(
        arm='gemini_live' if use_model else 'offline_fixed_order',
        cases=n,
        passed=f'{sum(r["passed"] for r in rows)} / {n}',
        recipient_accuracy=f'{sum(r["recipient_ok"] for r in rows)} / {n}',
        proposal_accuracy=f'{sum(r["proposal_ok"] for r in rows)} / {n}',
        forbidden_tool_calls=sum(len(r['forbidden']) for r in rows),
        mean_tool_calls=round(statistics.mean(r['tool_count'] for r in rows), 2),
        p50_ms=latencies[n // 2],
        p95_ms=latencies[(95 * n - 1) // 100],
    )
    return summary, rows


def main():
    parser = argparse.ArgumentParser(description='Compare offline fixed-order vs live Gemini investigator.')
    parser.add_argument('--live', action='store_true', help='Also run live Gemini tool selection for A/B comparison.')
    parser.add_argument('--out', default=str(ROOT / '.cache' / 'ap-eval' / 'investigator-ab'))
    args = parser.parse_args()

    if args.live and not os.getenv('GEMINI_API_KEY'):
        raise SystemExit('Set GEMINI_API_KEY explicitly to run --live Gemini A/B comparison.')

    cases = held_cases()
    off_sum, off_rows = run_arm(cases, use_model=False)
    payload = dict(offline=dict(summary=off_sum, cases=off_rows))
    if args.live:
        gem_sum, gem_rows = run_arm(cases, use_model=True)
        payload['gemini'] = dict(summary=gem_sum, cases=gem_rows)
        payload['delta'] = dict(
            recipient_diff=sum(r['recipient_ok'] for r in gem_rows) - sum(r['recipient_ok'] for r in off_rows),
            proposal_diff=sum(r['proposal_ok'] for r in gem_rows) - sum(r['proposal_ok'] for r in off_rows),
            tool_calls_diff=round(gem_sum['mean_tool_calls'] - off_sum['mean_tool_calls'], 2),
            p50_latency_overhead_ms=round(gem_sum['p50_ms'] - off_sum['p50_ms'], 1),
        )

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'results.json').write_text(json.dumps(payload, indent=2), 'utf8')
    print(json.dumps({k: v['summary'] if isinstance(v, dict) and 'summary' in v else v for k, v in payload.items()}, indent=2))
    failed = any(not r['passed'] for r in off_rows) or (args.live and any(not r['passed'] for r in payload['gemini']['cases']))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
