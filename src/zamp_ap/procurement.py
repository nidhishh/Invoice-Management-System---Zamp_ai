import csv, io, zipfile
from datetime import date, datetime
from decimal import Decimal as D, ROUND_HALF_UP
from openpyxl import load_workbook

columns = dict(
    Vendors="vendor_id legal_name identity_reference status",
    PO_Lines="po_id line_id vendor_id buyer_id item_code description unit ordered_qty net_rate tax_rate gross_limit currency approved_version",
    Receipts="receipt_id receipt_line_id po_id line_id counted_qty unit received_on",
    Prior_Approvals="claim_id vendor_id invoice_number approved_at po_id line_id receipt_id receipt_line_id qty gross positive_variance",
    Terms="po_id component agreed_amount cap proof_required",
    Advances="advance_id vendor_id po_id paid_amount amount_applied currency")
seed = dict(
    Vendors=[["V1","Meridian Drives Pvt Ltd","SYN-MD01","approved"]],
    PO_Lines=[[f"PO-{k}","1","V1","B-01","MTR-10","Industrial electric motor","EA",n,1000,18,n*1180,"INR","1"] for k,n in zip("AB",[100,20])],
    Receipts=[[f"R-{k}","1",f"PO-{k}","1",n,"EA","2026-12-10"] for k,n in zip("AB",[80,20])],
    Prior_Approvals=[["opening-1","V1","INV-39","2026-12-12T09:00:00+00:00","PO-A","1","R-A","1",50,59000,0]],
    Terms=[], Advances=[])

seed['Vendors'].append(['V2','Kaveri Controls LLP','SYN-KC02','approved'])
seed['PO_Lines'].append(['PO-C','1','V2','B-01','DRV-20','Drive controller','EA',12,2000,18,28320,'INR','1'])
seed['Receipts'].append(['DC-719','1','PO-C','1',12,'EA','2026-12-14'])

def number(x):
    n=D(str(x))
    if not n.is_finite() or abs(n)>10**10 or n.as_tuple().exponent < -6:
        raise ValueError("Invalid precision or amount")
    return n

def money(n):
    return int((D(n)*100).quantize(D(1),rounding=ROUND_HALF_UP))

def key(row):
    return (row["po_id"],row["line_id"])

def receipt(row):
    return (row["receipt_id"],row["receipt_line_id"])

def validate(tables, posted=()):
    data={}
    for name,fields in columns.items():
        if name=='Advances' and name not in tables:
            data[name]=[]
            continue
        rows=iter(tables[name])
        header=[str(x).strip() for x in next(rows)]
        if len(set(header))!=len(header) or set(header)!=set(fields.split()):
            raise ValueError(f"{name} needs columns {fields}")
        data[name]=[]
        seen=set()
        for i,values in enumerate(rows,2):
            if i>5001: raise ValueError("Maximum 5000 rows per table")
            if not any(v is not None and str(v).strip() for v in values): continue
            r=dict(zip(header,('' if v is None else str(v).strip() for v in values)))
            try:
                if len(values)!=len(header) or any(not v or v.startswith('=') for k,v in r.items() if k not in ('agreed_amount','cap')):
                    raise ValueError("Missing field or formula")
                for k in 'ordered_qty counted_qty net_rate tax_rate gross_limit qty gross positive_variance agreed_amount cap'.split():
                    if r.get(k):
                        n=number(r[k])
                        if n<0 or ('qty' in k and not n) or (k=='tax_rate' and n>100) or (k in ['gross','gross_limit','positive_variance'] and n*100!=money(n)):
                            raise ValueError(k)
                if name=='Vendors':
                    code=r['vendor_id']
                    if any(v['identity_reference']==r['identity_reference'] for v in data[name]): raise ValueError("Repeated identity")
                elif name=='PO_Lines':
                    code=key(r)
                    if r['currency']!='INR' or not any(v['vendor_id']==r['vendor_id'] for v in data['Vendors']): raise ValueError("Check vendor and INR")
                elif name=='Receipts':
                    code=receipt(r)
                    date.fromisoformat(r['received_on'][:10])
                    if not any(key(p)==key(r) and p['unit']==r['unit'] for p in data['PO_Lines']): raise ValueError("PO line or unit mismatch")
                elif name=='Advances':
                    code=r['advance_id']
                    paid,used=number(r['paid_amount']),number(r['amount_applied'])
                    if not (0<=used<=paid and paid>0) or any(money(x)!=x*100 for x in (paid,used)):
                        raise ValueError('Invalid advance amounts')
                    if not any(all(p[k]==r[k] for k in ('vendor_id','po_id','currency')) for p in data['PO_Lines']):
                        raise ValueError('Advance vendor, currency or order mismatch')
                elif name=='Prior_Approvals':
                    code=(r['claim_id'],receipt(r))
                    datetime.fromisoformat(r['approved_at'])
                else:
                    code=(r['po_id'],r['component'])
                    if not (r['cap'] or r['agreed_amount']) or not any(p['po_id']==code[0] for p in data['PO_Lines']): raise ValueError("Check term and PO")
                if code in seen: raise ValueError("Duplicate key")
                seen.add(code)
                data[name].append(r)
            except (ValueError,ArithmeticError) as e:
                raise ValueError(f"{name} row {i} – {e}") from None
    if not data['PO_Lines']: raise ValueError("No orders")
    balances(data,posted)
    return data

def authorized(p,qty):
    return money(qty*D(p['net_rate'])*(1+D(p['tax_rate'])/100))

def balances(data, posted):
    po={key(p):[D(p['ordered_qty']),authorized(p,D(p['ordered_qty']))] for p in data['PO_Lines']}
    rec={receipt(r):D(r['counted_qty']) for r in data['Receipts']}
    orders={key(p):p for p in data['PO_Lines']}
    ids,refs={},{}
    for i,a in enumerate(data['Prior_Approvals']+list(posted),2):
        k,h=key(a),receipt(a)
        identity=(a['vendor_id'],normalize(a['invoice_number']))
        if (not any(key(r)==k and receipt(r)==h for r in data['Receipts'])
            or not any(key(p)==k and p['vendor_id']==identity[0] for p in data['PO_Lines'])
            or ids.setdefault(a['claim_id'],(identity,a['approved_at']))!=(identity,a['approved_at'])
            or refs.setdefault(identity,a['claim_id'])!=a['claim_id']):
            raise ValueError(f"Approval row {i} conflicts with a claim, order or receipt")
        po[k][0]-=D(a['qty'])
        po[k][1]=authorized(orders[k],po[k][0])
        rec[h]-=D(a['qty'])
        if min(*po[k],rec[h])<0: raise ValueError(f"Approval row {i} exceeds capacity")
    return po,rec

def normalize(s):
    return ''.join(c for c in s.upper() if c.isalnum())

def seeded():
    return validate({k:[v.split(),*seed[k]] for k,v in columns.items()})

def imported(files,posted):
    if len(files)==1 and next(iter(files)).endswith('.xlsx'):
        stream=io.BytesIO(next(iter(files.values())))
        with zipfile.ZipFile(stream) as z:
            if sum(f.file_size for f in z.infolist())>20000000: raise ValueError("Workbook too large")
        book=load_workbook(stream,read_only=True)
        return validate({k:book[k].values for k in columns if k!="Advances" or k in book.sheetnames},posted)
    if not set(files)<=set(k+'.csv' for k in columns): raise ValueError('Unexpected CSV table')
    return validate({k:csv.reader(io.StringIO(files[k+'.csv'].decode('utf-8-sig'))) for k in columns if k!='Advances' or k+'.csv' in files},posted)

