"""Local synthetic benchmark. No application ledger or provider API access."""
import io
import sys
from decimal import Decimal
from pathlib import Path
from time import perf_counter

# Resolve repo root and add src/ so this script runs standalone via `python scripts/evaluate.py`.
ROOT = Path(__file__).resolve().parent.parent
SRC = str(ROOT / 'src')
if SRC not in sys.path:
    sys.path.insert(0, SRC)
from zamp_ap import reader

# Expected values transcribed from printed samples independently of the reader.
cases=[
    ('42','40000','7200','47200',[('PO-A','R-A','30','1180'),('PO-B','R-B','10','1180')]),
    ('43','30000','5400','35400',[('PO-A','R-A','30','1180')]),
    ('44','12000','2160','14160',[('PO-A','R-A','10','1416')]),
    ('44-R1','10000','1800','11800',[('PO-A','R-A','10','1180')]),
    ('45-unfamiliar','12000','2160','14160',[('','DC-719','6','2000')]),
    ('46-scan','8000','1440','9440',[('PO-B','R-B','8','1180')]),
    ('57-advance','10000','1800','11800',[('PO-B','R-B','10','1180')])
]

def score(case,fields):
    name,net,tax,gross,items=case
    ref='INV-'+(name if name=='44-R1' else name[:2])
    expected=dict(invoice=ref,net=net,tax=tax,gross=gross,date='2026-12-22',currency='INR',buyer='B-01',
                  identity='SYN-KC02' if name.startswith('45') else 'SYN-MD01')
    for i,row in enumerate(items,1):
        for key,v in zip(('po','receipt','qty','rate'),row):
            expected[f'{i}.{key}']=v
    misses=[]
    for k,target in expected.items():
        observed=fields['evidence'].get(k,{})
        value=observed.get('value','')
        if k.split('.')[-1] in reader.numbers:
            try: same=Decimal(value)==Decimal(target)
            except ArithmeticError: same=False
        else: same=value==target
        if not same or (target and not (observed.get('verified') and observed.get('box'))):
            misses.append(k)
    if fields['count']!=len(items): misses.append('line count')
    return len(expected)+1,misses

def run():
    passed=total=complete=0
    print('Local pypdf / Tesseract synthetic benchmark')
    for case in cases:
        name=case[0]
        raw=(ROOT/f'samples/INV-{name}.pdf').read_bytes()
        start=perf_counter()
        rows=reader.independent(raw)
        result=reader.parse_ocr(rows) if name.endswith('scan') else reader.local(reader.PdfReader(io.BytesIO(raw)))
        n,misses=score(case,reader.verify(result,rows))
        elapsed=perf_counter()-start
        print(f'INV-{name:16} {n-len(misses)}/{n}   {elapsed:.2f}s   '+', '.join(misses))
        total+=n
        passed+=n-len(misses)
        complete+=not misses
    print(f'{passed}/{total} checks matched. {complete}/{len(cases)} PDFs matched every scored check.')
    return passed==total

if __name__=='__main__':
    raise SystemExit(0 if run() else 1)

