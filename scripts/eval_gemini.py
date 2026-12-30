"""Isolated PDF evaluation runner (1 fresh SQLite workspace per PDF).

Supports:
- `--development`: bundled 7 repo sample PDFs
- `--dir <path>`: real or unseen held-out folder containing PDFs + `expected.json`
- `--extraction-only`: evaluate real photographed bills on extraction & grounding alone
  when genuine PO/GRN records are unavailable (never fake ERP records)
- Vendor-level split guard: flags vendor leakage if the same vendor appears in both `dev` and `test`
- Raw-count reporting: prints exact raw counts (e.g. "0 of 10 wrongly cleared") alongside rates
- No provider calls without explicit `--live` + `GEMINI_API_KEY`.
"""
import argparse
import json
import os
import sys
import tempfile
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

from scripts.evaluate import cases  # noqa: E402
from scripts.eval_ap import diagnose_hold  # noqa: E402


def development():
    result = {}
    for name, net, tax, gross, lines in cases:
        fields = dict(
            invoice='INV-' + (name if name == '44-R1' else name[:2]),
            net=net, tax=tax, gross=gross, date='2026-12-22', currency='INR', buyer='B-01',
            identity='SYN-KC02' if name.startswith('45') else 'SYN-MD01',
        )
        for i, row in enumerate(lines, 1):
            for field, value in zip(('po', 'receipt', 'qty', 'rate'), row):
                fields[f'{i}.{field}'] = value
        result[f'INV-{name}.pdf'] = dict(
            fields=fields,
            links=[[po or 'PO-C', grn] for po, grn, *_ in lines],
            status='Needs review' if name in ('44', '46-scan', '57-advance') else 'Ready',
            vendor='SYN-KC02' if name.startswith('45') else 'SYN-MD01',
            layout='scan' if 'scan' in name else 'digital',
            split='dev',
        )
    return result


def check_vendor_split_leakage(labels: dict) -> list[str]:
    """Ensure no vendor appears in both dev and test splits (prevents layout tuning leakage)."""
    by_vendor = defaultdict(set)
    for target in labels.values():
        v = str(target.get('vendor') or '').strip()
        sp = str(target.get('split') or '').strip().lower()
        if v and sp in ('dev', 'test'):
            by_vendor[v].add(sp)
    return sorted(v for v, splits in by_vendor.items() if len(splits) > 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--development', action='store_true')
    parser.add_argument('--dir', default='', help='Custom folder containing PDFs + expected.json (e.g. eval/real).')
    parser.add_argument('--split', choices=['all', 'dev', 'test'], default='all', help='Filter by expected.json split tag.')
    parser.add_argument('--extraction-only', action='store_true',
                        help='Score field extraction & grounding only (for real bills without POs/GRNs).')
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args()

    base = Path(args.dir) if args.dir else (ROOT / ('samples' if args.development else 'eval/unseen'))
    if not args.development and not (base / 'expected.json').exists():
        sys.exit(f'No labels found at {base / "expected.json"}. Supply expected.json or use --development.')
    all_labels = development() if args.development else json.loads((base / 'expected.json').read_text('utf8'))
    if not all_labels:
        sys.exit('No cases')

    # Enforce strict vendor-level split hygiene whenever split labels are present.
    leaked_vendors = check_vendor_split_leakage(all_labels)
    if leaked_vendors:
        sys.exit(f'Vendor split leakage detected across dev & test: {", ".join(leaked_vendors)}')

    labels = {
        fname: tgt for fname, tgt in all_labels.items()
        if args.split == 'all' or str(tgt.get('split', 'test')).lower() == args.split
    }
    if not labels:
        sys.exit(f'No cases matched --split {args.split}')
    if args.live and not os.getenv('GEMINI_API_KEY'):
        sys.exit('Set GEMINI_API_KEY explicitly for --live.')

    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            AP_TESTING='1', AP_DB=str(Path(tmp) / 'test.sqlite'),
            SESSION_SECRET=os.urandom(32).hex(),
            AP_REQUIRE_HUMAN_APPROVAL='1', OCR_ONLY='0' if args.live else '1',
        )
        os.environ.pop('DATABASE_URL', None)
        from zamp_ap import app, procurement, reader

        hits = fields = raw_hits = matches = scored = correct = holds = wrong = failed = reviews = 0
        clean_total = bad_total = 0
        elapsed = []
        actions = []
        by_layout = defaultdict(lambda: dict(n=0, field_hits=0, fields=0, raw_hits=0, false_holds=0, wrong_clears=0))
        hold_causes = defaultdict(int)

        for filename, target in labels.items():
            path = (base / filename).resolve()
            if path.parent != base.resolve() or path.suffix.lower() != '.pdf':
                raise ValueError('Invalid PDF path')
            if not args.extraction_only and target['status'] not in ('Ready', 'Needs review', 'Duplicate blocked', 'Failed'):
                raise ValueError('Invalid status')

            sid = app.uid()
            with app.workspace(sid) as (s, q):
                if not args.development and not args.extraction_only:
                    book = base / 'procurement.xlsx'
                    if not book.exists():
                        sys.exit('Include a labelled procurement.xlsx or pass --extraction-only for bills without POs.')
                    s['data'] = procurement.imported({book.name: book.read_bytes()}, [])
                rid = app.intake.create(sid, s, q, filename, path.read_bytes())

            start = time.perf_counter()
            app.process(sid, rid, 1)
            elapsed.append(time.perf_counter() - start)

            with app.workspace(sid) as (s, _):
                r = s['runs'][rid]
            actions.append(sum(a['claim'] == r['claim'] for a in s.get('interventions', [])))
            st = r['status']
            layout = str(target.get('layout') or 'unspecified')
            lay = by_layout[layout]
            lay['n'] += 1

            failed += st in ('Failed', 'Processing')
            reviews += st == 'Needs review'

            if not args.extraction_only:
                is_clean = target['status'] == 'Ready'
                clean_total += int(is_clean)
                bad_total += int(not is_clean)
                correct += st == target['status']
                if st in ('Needs review', 'Duplicate blocked') and is_clean:
                    holds += 1
                    lay['false_holds'] += 1
                    hold_causes[diagnose_hold(r) or 'unknown'] += 1
                if st == 'Ready' and not is_clean:
                    wrong += 1
                    lay['wrong_clears'] += 1

            # Score BOTH pre-grounding raw value accuracy and post-grounding verified accuracy.
            for k, want in target.get('fields', {}).items():
                fields += 1
                lay['fields'] += 1
                item = r.get('evidence', {}).get(k, {})
                value = item.get('value', '')
                same = value == str(want)
                if k.split('.')[-1] in reader.numbers and want != '':
                    try:
                        same = Decimal(value) == Decimal(str(want))
                    except ArithmeticError:
                        same = False
                if same and k in r.get('evidence', {}):
                    raw_hits += 1
                    lay['raw_hits'] += 1
                    if not value or item.get('verified'):
                        hits += 1
                        lay['field_hits'] += 1

            if not args.extraction_only and 'links' in target:
                scored += 1
                matches += st != 'Failed' and [[a['po_id'], a['receipt_id']] for a in r.get('alloc', [])] == target['links']

            print(f'Case {len(elapsed)}  [{layout}]  {st}  {elapsed[-1]:.2f}s')

        n = len(labels)
        report = dict(
            dataset='development' if args.development else str(base),
            split=args.split,
            mode='extraction_only' if args.extraction_only else 'end_to_end',
            live=args.live,
            n=n,
            raw_field_accuracy=f'{raw_hits} of {fields}',
            grounded_field_accuracy=f'{hits} of {fields}',
            fields=[hits, fields],
            matching=[matches, scored],
            disposition=[correct, n] if not args.extraction_only else None,
            wrong_clearances_raw=f'{wrong} of {bad_total} wrongly cleared' if not args.extraction_only else None,
            clean_touchless_raw=f'{clean_total - holds} of {clean_total} clean cleared' if not args.extraction_only else None,
            false_holds=holds,
            wrong_clearances=wrong,
            false_hold_causes=dict(sorted(hold_causes.items(), key=lambda kv: (-kv[1], kv[0]))),
            by_layout=dict(by_layout),
            failures=failed,
            mean_seconds=round(mean(elapsed), 3),
            max_seconds=round(max(elapsed), 3),
            manual_review_required=reviews,
            reviewer_actions_before_disposition=actions,
        )
        print(json.dumps(report, indent=2))
        if args.extraction_only:
            return int(bool(failed or hits != fields))
        return int(bool(failed or correct != n or matches != scored or hits != fields))


if __name__ == '__main__':
    sys.exit(main())
