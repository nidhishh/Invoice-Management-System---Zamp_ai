"""Isolated, one fresh SQLite workspace per PDF. No provider calls without --live."""
import argparse, json, os, sys, tempfile, time
from pathlib import Path
from decimal import Decimal
from statistics import mean
from evaluate import ROOT,cases

def development():
    result={}
    for name,net,tax,gross,lines in cases:
        fields=dict(invoice='INV-'+(name if name=='44-R1' else name[:2]),net=net,tax=tax,gross=gross,
                    date='2026-12-22',currency='INR',buyer='B-01',identity='SYN-KC02' if name.startswith('45') else 'SYN-MD01')
        for i,row in enumerate(lines,1):
            for field,value in zip(('po','receipt','qty','rate'),row): fields[f'{i}.{field}']=value
        result[f'INV-{name}.pdf']=dict(fields=fields,links=[[po or 'PO-C',grn] for po,grn,*_ in lines],
            status='Needs review' if name in ('44','46-scan','57-advance') else 'Ready')
    return result

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--development',action='store_true')
    parser.add_argument('--live',action='store_true')
    args=parser.parse_args()
    base=ROOT/('samples' if args.development else 'eval/unseen')
    if not args.development and not (base/'expected.json').exists():
        sys.exit('No unseen labels. Supply eval/unseen/expected.json or select --development.')
    labels=development() if args.development else json.loads((base/'expected.json').read_text('utf8'))
    if not labels: sys.exit('No cases')
    if args.live and not os.getenv('GEMINI_API_KEY'): sys.exit('Set GEMINI_API_KEY explicitly for --live.')
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(AP_TESTING='1',AP_DB=str(Path(tmp)/'test.sqlite'),SESSION_SECRET=os.urandom(32).hex(),
                          AP_REQUIRE_HUMAN_APPROVAL='1',OCR_ONLY='0' if args.live else '1')
        os.environ.pop('DATABASE_URL',None)
        from zamp_ap import app,procurement,reader
        hits=fields=matches=scored=correct=holds=wrong=failed=reviews=0
        elapsed=[]
        actions=[]
        for filename,target in labels.items():
            path=(base/filename).resolve()
            if path.parent!=base.resolve() or path.suffix.lower()!='.pdf': raise ValueError('Invalid PDF path')
            if target['status'] not in ('Ready','Needs review','Duplicate blocked','Failed'): raise ValueError('Invalid status')
            sid=app.uid()
            with app.workspace(sid) as (s,q):
                if not args.development:
                    book=base/'procurement.xlsx'
                    if not book.exists(): sys.exit('Include a labelled procurement.xlsx for unseen cases.')
                    s['data']=procurement.imported({book.name:book.read_bytes()},[])
                rid=app.intake.create(sid,s,q,filename,path.read_bytes())
            start=time.perf_counter()
            app.process(sid,rid,1)
            elapsed.append(time.perf_counter()-start)
            with app.workspace(sid) as (s,_): r=s['runs'][rid]
            actions.append(sum(a['claim']==r['claim'] for a in s.get('interventions',[])))
            st=r['status']
            failed+=st in ('Failed','Processing')
            correct+=st==target['status']
            holds+=st in ('Needs review','Duplicate blocked') and target['status']=='Ready'
            wrong+=st=='Ready' and target['status']!='Ready'
            reviews+=st=='Needs review'
            for k,want in target['fields'].items():
                fields+=1
                item=r.get('evidence',{}).get(k,{})
                value=item.get('value','')
                same=value==str(want)
                if k.split('.')[-1] in reader.numbers and want!='':
                    try: same=Decimal(value)==Decimal(str(want))
                    except ArithmeticError: same=False
                hits+=bool(same and k in r.get('evidence',{}) and (not value or item.get('verified')))
            if 'links' in target:
                scored+=1
                matches+=st!='Failed' and [[a['po_id'],a['receipt_id']] for a in r.get('alloc',[])]==target['links']
            print(f'Case {len(elapsed)}  {st}  {elapsed[-1]:.2f}s')
        n=len(labels)
        print(json.dumps(dict(dataset='development' if args.development else 'unseen',live=args.live,n=n,
            fields=[hits,fields],matching=[matches,scored],disposition=[correct,n],false_holds=holds,
            wrong_clearances=wrong,failures=failed,mean_seconds=round(mean(elapsed),3),
            max_seconds=round(max(elapsed),3),manual_review_required=reviews,reviewer_actions_before_disposition=actions),indent=2))
        return int(bool(failed or correct!=n or matches!=scored or hits!=fields))

if __name__=='__main__': sys.exit(main())
