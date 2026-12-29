"""Opening applications come from procurement. Local postings are additive."""
import re
# Package-qualified import for the src/zamp_ap layout.
from zamp_ap.procurement import D, money, number

pattern = re.compile(r'advance(?:\s+applied)?\s+([\w-]+)\s*:\s*(?:INR|₹)?\s*(\d[\d,]*(?:\.\d{1,2})?)',re.I)

def remaining(state, data=None):
    data = state['data'] if data is None else data
    register = {a['advance_id']:a for a in data.get('Advances',[])}
    free = {k:money(a['paid_amount'])-money(a['amount_applied']) for k,a in register.items()}
    for post in state.get('applied',[]):
        k=post['advance_id']
        if k not in register or any(register[k][c]!=post[c] for c in ('vendor_id','po_id','currency')):
            raise ValueError('Advance missing or reassigned after approval')
        free[k]-=post['paise']
        if free[k]<0: raise ValueError('Advance overdrawn')
    return free

def parse(text):
    m=pattern.fullmatch(text.strip())
    if not m: return None
    try:
        return m[1],money(number(m[2].replace(',','')))
    except (ArithmeticError,ValueError):
        return None

def reconcile(state,r,alloc,usage,check,cash):
    free=remaining(state)
    relevant={a['advance_id']:a for a in state['data'].get('Advances',[])
              if a['vendor_id']==r['vendor'] and any(x['po_id']==a['po_id'] for x in alloc)}
    printed={}
    for row in r.get('ocr_rows',[]):
        if not re.search(r'\badvance\b',row['text'],re.I): continue
        item=parse(row['text'])
        if not item or item[0] in printed:
            check('Advance evidence',False,'Unclear or repeated deduction on page '+str(row['page']))
            continue
        printed[item[0]]=item[1]
    proposed={}
    for text in r['components']:
        if text in r.get('validated_components',[]): continue
        item=parse(text)
        if not item:
            check('Additional component',False,f'{text} · verify terms and proof')
            continue
        if item[0] in proposed: check('Advance evidence',False,'Repeated advance reference')
        proposed[item[0]]=item[1]
    r['advances']=[]
    math_erp=r.get('verification_mode')=='math_erp'
    for k in sorted(set(printed)|set(proposed)|set(relevant)):
        amount=proposed.get(k,0)
        # In hybrid math_erp mode (no Tesseract OCR rows), validate proposed advance directly against the ERP register.
        if k not in relevant or (not math_erp and printed.get(k)!=amount) or amount<=0:
            if k in relevant and free[k]==0 and k not in proposed and k not in printed: continue
            reason=f'{cash(free[k])} available. Verify the missing or conflicting deduction.' if k in relevant else 'No matching advance for these orders and supplier.'
            check('Advance '+k,False,reason)
            continue
        a=relevant[k]
        check('Advance '+k,amount<=free[k],f'{cash(amount)} deducted · {cash(free[k])} available on {a["po_id"]}')
        usage['Advance '+k]=dict(available=str(free[k]),requested=str(amount),unit='paise')
        r['advances'].append(dict(advance_id=k,paise=amount,po_id=a['po_id'],vendor_id=a['vendor_id'],currency=a['currency']))
    for po in sorted({a['po_id'] for a in r['advances']}):
        total=sum(a['paise'] for a in r['advances'] if a['po_id']==po)
        billed=sum(money(a['gross']) for a in alloc if a['po_id']==po)
        check('Advance deduction · '+po,total<=billed,f'{cash(total)} applied against {cash(billed)} gross')

