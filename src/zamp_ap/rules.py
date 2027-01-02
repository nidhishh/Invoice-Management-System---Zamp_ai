# Package-qualified imports so rules resolves siblings under zamp_ap.
from zamp_ap import advances, controls
from zamp_ap.pipeline import check_stages
from collections import defaultdict
from datetime import datetime, timezone, timedelta, date
from zamp_ap.procurement import D, money, number, balances, key, receipt, normalize, authorized
from zamp_ap.reader import numbers

import re

def normalise_name(name):
    text=' '.join(re.findall(r'[^\W_]+',str(name).casefold()))
    text=re.sub(r'\blimited liability partnership\b','llp',text)
    return ' '.join({'private':'pvt','limited':'ltd'}.get(w,w) for w in text.split())

def same_supplier_name(a,b):
    """Compare normalized legal names, tolerating spacing glue (e.g. 'BHARATSTORES LLP') once GSTIN matched."""
    na,nb=normalise_name(a),normalise_name(b)
    return bool(na and nb and (na==nb or na.replace(' ','')==nb.replace(' ','')))

def _norm_unit(value):
    # Normalize trailing punctuation and casing (e.g. 'NOS.' vs 'NOS') so OCR punctuation dots do not block matching.
    return str(value or '').strip().rstrip('.').upper()

GST=re.compile(r'\b(CGST|SGST|UTGST|IGST)\b',re.I)
AMOUNT=r'((?:\d+|\d{1,3}(?:,\d{2,3})*,\d{3})(?:\.\d{1,2})?)'

def parse_gst(text):
    # Strip optional page annotations and tolerate harmless separator punctuation (., :, -) between GST label and amount.
    clean=re.sub(r'\s*\(page\s+[1-9]\d*\)\s*$','',str(text or ''),flags=re.I)
    match=re.fullmatch(r'\s*(?:Add\s*:\s*)?(?:Output\b\s*:?\s*)?'+GST.pattern+r'\s*(?:@?\s*\(?\d+(?:\.\d+)?\s*%\)?)?\s*[:.\-–—]*\s*(?:INR|Rs\.?|₹)?\s*'+AMOUNT+r'\s*',clean,re.I)
    if match: return match[1].upper(),money(match[2].replace(',',''))

def gst_table_header(text):
    # A numeric line is never a header, even if it contains column names.
    words=set(re.findall(r'[a-z]+',text.lower()))
    return (not re.search(r'\d',text) and 'taxable' in words and
            bool(words & {'description','hsn','sac'}) and
            bool(words & {'qty','quantity','rate'}))

def taxable_gross(q,rate,pct,taxable,basis,taxes,summary):
    """Return gross when Qty*Rate==Taxable and either per-line GST cells or verified summary GST reconcile."""
    if None in (q,rate,pct,taxable) or q<=0 or rate<=0 or not 0<pct<=100: return
    if basis not in ('excl','incl') or not summary: return
    net=q*rate
    if basis=='incl': net/=1+pct/100
    if money(net)!=money(taxable): return
    # Split GST is rounded once per component (len(summary): 1 for IGST, 2 for CGST+SGST).
    each=money(taxable*pct/(100*len(summary)))
    # If per-line GST cells were read, enforce exact-paisa match and matching tax regime.
    # If scanner dust left per-line taxes empty ({}), rely on verified invoice-level GST summary checks.
    if taxes:
        if not isinstance(taxes,dict) or set(taxes)!=set(summary): return
        for value in taxes.values():
            if not isinstance(value,str) or not re.fullmatch(AMOUNT,value): return
            if money(value.replace(',',''))!=each: return
    return taxable+D(each*len(summary))/100

def component_claim(text,rows,parse):
    """Accept a model page annotation only with matching independent proof on that page."""
    suffix=re.search(r'\s*\(page\s+([1-9]\d*)\)\s*$',text,re.I)
    if not suffix: return parse(text)
    value=parse(text[:suffix.start()])
    if value is not None and any(str(row.get('page'))==suffix[1] and
            parse(row.get('tax_column',row['text']))==value for row in rows):
        return value

def tax_evidence(r,summary=None):
    # In hybrid math_erp mode (scanned PDFs without Tesseract OCR), parse GST summary from Gemini components
    # or header tax field; exact-paisa reconciliation against line taxable*GST% and Grand Total validates the math.
    if r.get('verification_mode')=='math_erp':
        claims=[text for text in r.get('components',[]) if GST.search(text)]
        found={}
        for text in claims:
            pair=parse_gst(text)
            if not pair or pair[0] in found: return False
            found[pair[0]]=pair[1]
        if not found:
            tax_field=r.get('evidence',{}).get('tax',{})
            tax_val=str(tax_field.get('value') or '').strip()
            if tax_field.get('verified') and tax_val:
                try:
                    paise=money(number(tax_val))
                    if paise>0:
                        label='IGST' if re.search(r'\bIGST\b',str(tax_field.get('quote','')),re.I) else 'TAX'
                        found[label]=paise
                except (ValueError,ArithmeticError):
                    return False
            else:
                return None
        if set(found) not in ({'IGST'},{'TAX'}) and not (set(found) in ({'CGST','SGST'},{'CGST','UTGST'}) and len(set(found.values()))==1):
            return False
        if summary is not None: summary.update(found)
        r['validated_components'].extend(claims)
        return sum(found.values())
    rows=[row.get('tax_column',row['text']) for row in r.get('ocr_rows',[])
          if GST.search(row.get('tax_column',row['text'])) and not gst_table_header(row['text'])]
    claims=[text for text in r['components'] if GST.search(text)]
    if not rows and not claims: return None
    found={}
    for text in rows:
        pair=parse_gst(text)
        if not pair or pair[0] in found: return False
        found[pair[0]]=pair[1]
    claimed=[component_claim(text,r.get('ocr_rows',[]),parse_gst) for text in claims]
    if len(set(claimed))!=len(claims) or any(pair not in found.items() for pair in claimed): return False
    for row in r.get('ocr_rows',[]):
        total=re.fullmatch(r'\s*(?:total\s+(?:tax|gst)|tax\s+total|gst\s+total|tax|gst)\s*(?:\(?\d+(?:\.\d+)?%\)?)?\s*:?\s*(?:INR|Rs\.?|₹)?\s*'+AMOUNT+r'\s*',row['text'],re.I)
        if total and money(total[1].replace(',',''))!=sum(found.values()): return False
    if set(found)!={'IGST'} and not (set(found) in ({'CGST','SGST'},{'CGST','UTGST'}) and len(set(found.values()))==1):
        return False
    if summary is not None: summary.update(found)
    r['validated_components'].extend(claims)
    return sum(found.values())

def cash(p):
    return f"₹{D(p)/100:,.2f}"

def allowed_rounding(amount,expected):
    return abs(amount)<=100 and abs(expected)<=100 and amount*expected>=0 and abs(expected-amount)<=100

def within(delta, expected):
    return abs(delta)<=200000 and abs(delta)*100<=expected*2

def history(rows,vendor,positive,now,*,evidence=None):
    claims={}
    for a in rows:
        if a['vendor_id']!=vendor: continue
        ts=datetime.fromisoformat(a['approved_at'])
        if not ts.tzinfo: ts=ts.replace(tzinfo=timezone.utc)
        claims.setdefault(a['claim_id'],[ts,0,a])[1]+=money(a['positive_variance'])
    recent=sorted(claims.values(),key=lambda c:(c[0],c[1]),reverse=True)
    count=int(positive>0)
    amount=positive
    for index,(ts,value,row) in enumerate(recent):
        in_month=now-ts<=timedelta(days=30)
        if index<4 and value>0:
            count+=1
        if in_month:
            amount+=value
        if evidence is not None and (index<4 or (in_month and value>0)):
            evidence.append(dict(invoice=row.get('invoice_number') or row['claim_id'],
                                 status='Rejected' if row.get('rejected') else 'Approved',
                                 excess=cash(value),last_five=index<4,month=in_month))
    return count,amount

def rejected_history(state, prior, current):
    # One verified exposure per claim and supplier invoice, even after resubmission.
    known={(a['vendor_id'],normalize(a['invoice_number'])) for a in prior}
    claimed={a['claim_id'] for a in prior}
    claimed.add(current['claim'])
    known.add((current['vendor'],normalize(current['evidence']['invoice']['value'])))
    for old in reversed(list(state['runs'].values())):
        if old['status']!='Rejected' or not old.get('verified_overcharge'): continue
        identity=(old['vendor'],normalize(old['evidence']['invoice']['value']))
        if old['claim'] in claimed or identity in known: continue
        claimed.add(old['claim'])
        known.add(identity)
        yield dict(vendor_id=old['vendor'],claim_id=old['claim'],approved_at=old['decision']['time'],
                   positive_variance=old['verified_overcharge'],rejected=True,
                   invoice_number=old['evidence']['invoice']['value'])

def review(state,r,now,advance=None):
    data=state['data']
    prior=data['Prior_Approvals']+state['posted']
    po,rec=balances(data,state['posted'])
    checks,alloc,usage=[],[],{}
    def check(name,ok,detail):
        checks.append(dict(name=name,ok=ok,detail=detail))
    e=r['evidence']
    def read(k):
        f=e[k]
        if not f['verified']: return None
        if k.split('.')[-1] in numbers:
            try:
                v=number(f['value'])
                if v>=0 and (k.split('.')[-1] not in ['gross','net','tax'] or money(v)==100*v): return v
            except (ValueError,ArithmeticError): pass
            return None
        return f['value'] or None
    # Never auto-clear an image-only scan read by a single OCR engine without an independent second read.
    if r.get('single_reader'):
        check('Dual-reader check',False,'Only one reader supplied the evidence. Enable Gemini for a second reading and verify the printed values.')
    r['validated_components']=[]
    summary={}
    gst=tax_evidence(r,summary)
    r['gst_summary_paise']=summary
    taxable={}
    # Infer table-wide Taxable+GST mode for legacy/smudged lines missing amount_kind when
    # other rows in the same table are tagged taxable, a GST summary exists, and no line is incl.
    table_is_taxable=(
        bool(summary)
        and any(e[f'{j}.gross'].get('amount_kind')=='taxable' for j in range(1,r['count']+1))
        and not any(str(e[f'{j}.basis']['value'] or '').strip().lower()=='incl' for j in range(1,r['count']+1))
    )
    for i in range(1,r['count']+1):
        item=e[f'{i}.gross']
        if item.get('amount_kind')!='taxable':
            # Only treat an untagged line as taxable when verified qty * rate equals printed taxable value.
            qv,rv,gv=read(f'{i}.qty'),read(f'{i}.rate'),read(f'{i}.gross')
            if not (table_is_taxable and qv is not None and rv is not None and gv is not None
                    and qv>0 and rv>0 and money(qv*rv)==money(gv)):
                continue
        # On independently verified Taxable + GST tables, accept blank or unverified 'excl'
        # basis only when Qty * Rate == Taxable and every line GST column reconciles to the paisa.
        # Unverified 'incl' (or any other value) still requires explicit verification.
        raw_basis=str(e[f'{i}.basis']['value'] or '').strip().lower()
        basis='excl' if (not e[f'{i}.basis']['verified'] and raw_basis in ('','excl')) else read(f'{i}.basis')
        values=[read(f'{i}.{k}') for k in ('qty','rate','percent','gross')]
        gross=taxable_gross(*values,basis,item.get('line_taxes'),summary)
        taxable[i]=(basis,gross)
        check(f'Line {i} · Taxable value and GST',gross is not None,
              f'Taxable {values[-1]} + printed GST = {gross} ({basis} rate)' if gross is not None else
              'Check taxable value, quantity, rate, GST columns and summary against the invoice')
    derived=gst is not None and gst is not False and not e['tax']['value']
    # Derive tax basis ('incl' vs 'excl') from verified qty, rate, tax%, line gross, and header net/gross.
    # Accept ONLY if strictly one reading balances to the exact paisa (0% tax, conflicts, or round-off gaps stay held).
    derived_basis={}
    inv_net,inv_gross=read('net'),read('gross')
    if r['count'] and inv_net is not None and inv_gross is not None and inv_net>0 and inv_gross>0:
        unverified_basis=[i for i in range(1,r['count']+1) if i not in taxable and read(f'{i}.basis') is None]
        if unverified_basis:
            line_bases={}
            ok_all=True
            calc_net=calc_gross=0
            for i in range(1,r['count']+1):
                if i in taxable:
                    tb,tg=taxable[i]
                    tnet=read(f'{i}.gross')
                    if tb not in ('incl','excl') or tg is None or tnet is None:
                        ok_all=False; break
                    calc_net+=money(tnet)
                    calc_gross+=money(tg)
                    continue
                q,rt,pct,lg=[read(f'{i}.{k}') for k in ('qty','rate','percent','gross')]
                if None in (q,rt,pct,lg) or q<=0 or rt<=0 or lg<=0 or pct>100:
                    ok_all=False; break
                verified_b=read(f'{i}.basis')
                if verified_b in ('incl','excl'):
                    cand=verified_b
                else:
                    cands=[]
                    if money(q*rt)==money(lg): cands.append('incl')
                    if money(q*rt*(1+pct/100))==money(lg): cands.append('excl')
                    # Hold if 0 or 2 bases fit (e.g. 0% tax) or if the model claimed the opposite basis.
                    raw_b=str(e[f'{i}.basis']['value'] or '').strip().lower()
                    if len(cands)!=1 or (raw_b and raw_b!=cands[0]):
                        ok_all=False; break
                    cand=cands[0]
                    line_bases[i]=cand
                factor=1+pct/100
                calc_net+=money(q*rt/(factor if cand=='incl' else 1))
                calc_gross+=money(lg)
            inv_tax=read('tax')
            tax_ok=(inv_tax is None) or (calc_gross-calc_net==money(inv_tax))
            if ok_all and line_bases and calc_net==money(inv_net) and calc_gross==money(inv_gross) and tax_ok:
                derived_basis=line_bases
    for k,f in e.items():
        if k=='tax' and derived: continue
        # Exempt N.basis from literal text grounding once Taxable + GST arithmetic proved 'excl'
        # (whether the model left basis empty or returned 'excl'). Never exempt unverified 'incl'.
        if k.endswith('.basis') and str(f['value'] or '').strip().lower() in ('','excl') and taxable.get(int(k.split('.')[0]),(None,None))[1] is not None:
            continue
        # Exempt N.basis once verified line arithmetic + invoice net/gross uniquely proved 'incl' or 'excl'.
        if k.endswith('.basis') and int(k.split('.')[0]) in derived_basis:
            continue
        # On scanned PDFs (math_erp), don't fail solely on a wrapped/noisy description once item code and numeric line fields are verified.
        if r.get('verification_mode')=='math_erp' and k.endswith('.description'):
            ln=k.split('.')[0]
            if all(e.get(f'{ln}.{req}',{}).get('verified') for req in ('code','qty','rate','gross')):
                continue
        if read(k) is None and not (k.endswith(('.po','.receipt')) and not f['value']):
            check('Reading · '+k,None,f"Verify {f['value'] or 'missing value'} against the PDF")
    # Accept ISO dates as well as common printed formats (e.g., "Aug 31, 2013").
    from zamp_ap.reader import _normalize_date
    parsed_date=_normalize_date(read('date') or '')
    if not parsed_date: check('Invoice date',False,'Confirm the printed date in YYYY-MM-DD format')
    check('Currency',read('currency')=='INR','Expected INR · read '+str(read('currency')))
    vendor=next((v for v in data['Vendors'] if v['identity_reference']==read('identity')),None)
    vid=vendor['vendor_id'] if vendor else ''
    check('Supplier',bool(vendor and vendor['status'].lower()=='approved' and read('supplier') and same_supplier_name(vendor['legal_name'],read('supplier'))),
          f"{read('supplier')} · {read('identity')} · "+(vendor['status']+' / '+vendor['legal_name'] if vendor else 'Unknown identity'))
    check('Buyer',any(p['buyer_id']==read('buyer') and p['vendor_id']==vid for p in data['PO_Lines']),f"Billed to {read('buyer')} · must match the supplier’s order")
    inv=normalize(read('invoice') or '')
    copies=[a['claim_id'] for a in prior if a['vendor_id']==vid and normalize(a['invoice_number'])==inv]
    duplicate=bool(vid and inv and copies)
    for other in state['runs'].values():
        if other['claim']==r['claim'] or other['status'] in ['Rejected','Superseded','Processing','Failed']: continue
        same=r['hash']==other['hash']
        if same and other['status']=='Approved': duplicate=True
        if same or (vid and other.get('vendor')==vid and inv==normalize(other['evidence']['invoice']['value'])):
            copies.append(other['claim'])
    r.pop('control_hold',None)
    if copies:
        r['control_hold']=dict(name='Possible duplicate',detail='Compare the supplier, date, amount and billed lines with the existing claim before paying.')
    check('Duplicate risk',not copies if inv and vid else None,'Compare '+', '.join(sorted(set(copies))) if copies else ('No matching claim' if inv and vid else 'Verify supplier and invoice number'))
    r['vendor']=vid
    if advance: advance(4)
    ambiguities=[]
    matches={}
    comparison=[]
    for i in range(1,r['count']+1):
        def get(k): return read(f'{i}.{k}')
        candidates=[(p,h) for p in data['PO_Lines'] for h in data['Receipts']
            if key(h)==key(p) and p['vendor_id']==vid and p['buyer_id']==read('buyer')
            and p['item_code']==get('code') and _norm_unit(p['unit'])==_norm_unit(get('unit'))
            and (not get('po') or p['po_id']==get('po')) and (not get('receipt') or h['receipt_id']==get('receipt'))]
        # Only implicit links may discard exhausted history. Keep partial
        # receipts visible for shortage checks and never override a printed reference.
        if not e[f'{i}.po']['value'] and not e[f'{i}.receipt']['value']:
            available=[(p,h) for p,h in candidates if po[key(p)][0]>0 and rec[receipt(h)]>0]
            if available: candidates=available
        link=r.get('links',{}).get(str(i))
        if link:
            candidates=[(p,h) for p,h in candidates if not e[f'{i}.po']['value'] and not e[f'{i}.receipt']['value']
                        and key(p)==(link['po'],link['order_line']) and receipt(h)==(link['receipt'],link['receipt_line'])
                        and state['version']==link['version']]
        if (not e[f'{i}.po']['value'] and not e[f'{i}.receipt']['value']
                and get('qty') and get('qty')>0):
            fits=[p['po_id']+'/'+h['receipt_id'] for p,h in candidates
                  if min(po[key(p)][0],rec[receipt(h)])>=get('qty')]
            if len(fits)>1:
                ambiguities.append(f"Line {i}: {len(fits)} matches - "+', '.join(fits))
        matches[i]=candidates
        row={k:e[f'{i}.{k}']['value'] for k in ('code','description','qty','rate','basis','percent','po','receipt')}
        comparison.append(row)
        if len(candidates)==1:
            p,h=candidates[0]
            row.update(po=p['po_id'],receipt=h['receipt_id'],ordered=p['ordered_qty'],received=h['counted_qty'],
                       billed=str(D(h['counted_qty'])-rec[receipt(h)]),po_rate=p['net_rate'],
                       available=str(min(po[key(p)][0],rec[receipt(h)])))
    if advance: advance(5)
    if not r['count']: check('Goods',None,'No readable lines. Check the layout or scan.')
    gross_sum=net_sum=positive=0
    all_gross=all_net=True
    def consume(label,available,amount,unit):
        u=usage.setdefault(label,dict(available=str(available),requested='0',unit=unit))
        u['requested']=str(D(u['requested'])+amount)
    for i in range(1,r['count']+1):
        def get(k): return read(f'{i}.{k}')
        label=f"Line {i} · "
        q,rate,pct,total,basis=[get(k) for k in ['qty','rate','percent','gross','basis']]
        if i in taxable:
            basis,total=taxable[i]
            comparison[i-1]['basis']=basis if total is not None else comparison[i-1]['basis']
        elif i in derived_basis:
            basis=derived_basis[i]
            comparison[i-1]['basis']=basis
        if total is None: all_gross=False
        else: gross_sum+=money(total)
        net=None
        if None in (q,rate,pct) or basis not in ('incl','excl') or q<=0 or rate<=0 or pct>100:
            check(label+'Arithmetic',None,'Verify quantity, rate, tax and tax basis')
            all_net=False
        else:
            factor=1+pct/100
            net=money(q*rate/(factor if basis=='incl' else 1))
            net_sum+=net
            ext=money(q*rate*(factor if basis=='excl' else 1))
            if i in taxable and total is not None:
                # Use printed per-line GST cells when read; otherwise rely on taxable_gross() which
                # reconciled Qty*Rate==Taxable and is checked globally against verified summary GST.
                line_taxes=e[f'{i}.gross'].get('line_taxes')
                ext=net+sum(money(t.replace(',','')) for t in line_taxes.values()) if line_taxes else money(total)
            check(label+'Extension',None if total is None else ext==money(total),f"{q} × {rate} ({basis} {pct}%) → {cash(ext)} · {'derived' if i in taxable else 'printed'} {total}")
        candidates=matches[i]
        if len(candidates)!=1:
            check(label+'Order and receipt',False,'Multiple candidates – '+', '.join(p['po_id']+'/'+h['receipt_id'] for p,h in candidates) if candidates else f"No supported link for {get('code')} {get('unit')} / {get('po')} / {get('receipt')}. Verify references and units.")
            continue
        p,h=candidates[0]
        k,b=key(p),receipt(h)
        link='Confirmed' if r.get('links',{}).get(str(i)) else 'Explicit' if get('po') and get('receipt') else 'Inferred'
        check(label+link,True,f"{get('code')} · {get('description')} ↔ {p['description']} · {k[0]} ordered {p['ordered_qty']} · {b[0]} received {h['counted_qty']} on {h['received_on']} · billed {D(h['counted_qty'])-rec[b]} previously")
        check(label+'Tax',None if pct is None else pct==D(p['tax_rate']),f"{pct}% billed / {p['tax_rate']}% agreed")
        for term in data['Terms']:
            if term['po_id']==k[0]: check(label+'Terms',False,f"Verify {term['component']} · agreed {term['agreed_amount']} · cap {term['cap']} · proof required {term['proof_required']}")
        if q is None or q<=0:
            check(label+'Capacity',None,f"Need quantity · order open {po[k][0]} · receipt open {rec[b]}")
            continue
        consume('Order '+' / '.join(k),po[k][0],q,p['unit'])
        consume('Receipt '+' / '.join(b),rec[b],q,p['unit'])
        value_key='Value '+' / '.join(k)
        requested=D(usage['Order '+' / '.join(k)]['requested'])
        usage[value_key]=dict(available=str(po[k][1]),requested=str(po[k][1]-authorized(p,po[k][0]-requested)),unit='paise')
        if net is None or total is None:
            check(label+'Price',None,f"Need reliable line amounts · agreed net rate {p['net_rate']}")
            continue
        expected=money(q*D(p['net_rate']))
        delta=net-expected
        diff=f"{100*D(delta)/expected:+.2f}%" if expected else 'zero basis'
        check(label+'Net price',within(delta,expected),f"{cash(net)} billed / {cash(expected)} agreed at {p['net_rate']} per unit · difference {cash(delta)} ({diff}) · limits ₹2,000 and 2%")
        comparison[i-1].update(delta=delta,diff=diff,net_rate=str(D(net)/100/q),gross_delta=money(total)-authorized(p,q))
        positive+=max(delta,0)
        alloc.append(dict(claim_id=r['claim'],vendor_id=vid,invoice_number=read('invoice'),po_id=k[0],line_id=k[1],receipt_id=b[0],receipt_line_id=b[1],qty=str(q),ppv=str(D(delta)/100),po_gross=str(D(authorized(p,q))/100),gross=str(total),net=str(D(net)/100),tax=str(total-D(net)/100),positive_variance=str(D(max(delta,0))/100)))
    if gst is not None:
        consistent=all_net and all_gross and gst is not False and gst==gross_sum-net_sum
        check('GST components',consistent and (derived or (read('tax') is not None and money(read('tax'))==gst)),
              'Verify GST components against the PDF' if gst is False else 'PDF component total '+cash(gst))
    r.pop('round_review',None)
    r['round_off_paise']=0
    if all_gross and read('gross') is not None:
        diff=money(read('gross'))-gross_sum
        if abs(diff)<=100: r['round_off_paise']=diff
        def rounding(text):
            clean=re.sub(r'\s*\(page\s+[1-9]\d*\)\s*$','',str(text or ''),flags=re.I)
            # Tolerate ':'/'--'/'- ' separators without swallowing a leading minus sign before the amount.
            match=re.fullmatch(r'\s*round[\s-]*off\s*(?:[:–—]|--+|-\s+)?\s*([+-]?)\s*(?:\u20b9|INR|Rs\.?)?\s*([+-]?)\s*'+AMOUNT+r'\s*',clean,re.I)
            if match and not (match[1] and match[2]):
                return money((match[1] or match[2])+match[3].replace(',',''))
        def ambiguous(text):
            m=re.fullmatch(r'\s*round[\s-]*off\s*:?\s*(?:\u20b9|INR|Rs\.?)?\s*([+-]?)\s*0[:;](\d{2})\s*(?:\(page\s+[1-9]\d*\))?\s*',text,re.I)
            if m: return int(m[1]+m[2])
        scan=r.get('verification_mode')=='math_erp'
        pattern=r'\bround[\s-]*off\b'
        claims=[x for x in r['components'] if re.search(pattern,x,re.I)]
        printed=[x.get('tax_column',x['text']) for x in r.get('ocr_rows',[]) if re.search(pattern,x.get('tax_column',x['text']),re.I)]
        if (scan and claims) or (not scan and printed):
            detail='Check printed adjustment against '+cash(diff)
            valid=len(printed)==1 and rounding(printed[0])==diff and abs(diff)<=100
            hint=None
            if scan:
                # A crop can disambiguate punctuation, never override conflicting digits.
                claim=claims[0]
                hint=ambiguous(claim)
                # OCR may group margin speckles with the summary column. Never
                # strip numbers, signs or extra charge labels from the amount.
                row=printed[0] if len(printed)==1 else ''
                prefix=re.search(pattern,row,re.I)
                if prefix and not re.search(r'\d|[+-]|\w{2}',row[:prefix.start()]):
                    row=row[prefix.start():]
                clean=rounding(row)
                faded=ambiguous(row)
                conflict=len(printed)>1 or any(v is not None and v!=diff for v in (clean,faded))
                valid=len(claims)==1 and abs(diff)<=100 and not conflict and (
                    rounding(claim)==diff or (hint==diff and clean==diff))
                if len(printed)>1 or any(v is not None and v!=hint for v in (clean,faded)):
                    hint=None
            elif len(printed)==len(claims)==1:
                candidate=ambiguous(printed[0])
                if component_claim(claims[0],r['ocr_rows'],ambiguous)==candidate:
                    hint=candidate
            if not valid and len(claims)==1 and hint is not None and abs(diff)<=100:
                proof=dict(source=r['hash'],claim=claims[0],expected=diff,hint=hint)
                r['round_review']=proof
                decision=r.get('round_verified',{})
                if decision.get('proof')==proof and allowed_rounding(decision['amount'],diff):
                    valid=True
                    amount=decision['amount']
                    detail=f"Verified {cash(amount)} by {decision['actor']} / calculated {cash(diff)} / residual {cash(diff-amount)}"
            check('Printed rounding',valid,detail)
            if valid and len(claims)==1 and (scan or hint is not None or component_claim(claims[0],r['ocr_rows'],rounding)==diff):
                r['validated_components'].extend(claims)
    for name,amount,valid in [('net',net_sum,all_net),('gross',gross_sum,all_gross),('tax',gross_sum-net_sum,all_gross and all_net)]:
        v=read(name)
        if name=='gross' and r['round_off_paise']:
            check('Invoice gross',True,f"Line total {cash(amount)} with round-off {cash(r['round_off_paise'])} equals {v}")
            continue
        if name=='tax' and derived:
            check('Invoice tax',valid and gst==amount,'From verified GST components '+cash(gst))
            continue
        check('Invoice '+name,amount==money(v) if valid and v is not None else None,f"Printed {v} · "+('calculated '+cash(amount) if valid else 'requires readable lines'))
    advances.reconcile(state,r,alloc,usage,check,cash)
    r['due_paise']=gross_sum+r['round_off_paise']-sum(a['paise'] for a in r['advances'])
    if r['due_paise']<0: check('Amount due',False,'Deductions exceed invoice total')
    if state.get('sync_error'): check('Procurement sync',False,state['sync_error'])
    if r.get('link_hold'): check('Email linkage',False,r['link_hold'])
    if r.get('parent') and state['runs'][r['parent']]['status'] in ('Rejected','Superseded'):
        prior_vendor=state['runs'][r['parent']].get('vendor')
        parent=state['runs'][r['parent']]
        if parent.get('followup',{}).get('token'):
            check('Requested invoice',bool(inv and inv==normalize(parent['evidence']['invoice']['value'])),
                  'The reply must identify the requested invoice.')
        if prior_vendor and vid!=prior_vendor: check('Replacement supplier',False,'The supplier differs from the original claim.')
    for name,u in usage.items():
        a,t=D(u['available']),D(u['requested'])
        check(name,t<=a,'Within capacity' if t<=a else 'Short by '+(cash(t-a) if u['unit']=='paise' else f"{t-a} {u['unit']}"))
    # Rejection cannot turn a reading error, ambiguous match or duplicate into vendor history.
    reliable=all(c['ok'] or c['name'].endswith('Net price') or c['name'].startswith(('Order ','Receipt ','Value ')) for c in checks)
    r['verified_overcharge']=str(D(positive)/100) if reliable and positive and not copies and len(alloc)==r['count'] else None
    evidence=[]
    count,amount=history(prior+list(rejected_history(state,prior,r)),vid,positive,now,evidence=evidence)
    r.pop('variance_proof',None)
    variance_ok=count<3 and amount<500000
    if not variance_ok and vid and len(alloc)==r['count'] and not copies:
        r['variance_proof']=dict(count=count,total=cash(amount),current=cash(positive),
                                 rows=evidence,count_hit=count>=3,amount_hit=amount>=500000)
    # Freeze the exact source rows with each decision so later imports cannot rewrite the evidence.
    linked={key(p) for group in matches.values() for p,h in group}
    for row in comparison:
        linked.update(key(p) for p in data['PO_Lines'] if p['vendor_id']==vid and p['po_id']==row['po'])
    r['records']=dict(orders=[dict(p,open_qty=str(po[key(p)][0]),open_value=po[key(p)][1]) for p in data['PO_Lines'] if key(p) in linked],
                      receipts=[dict(h,free=str(rec[receipt(h)])) for h in data['Receipts'] if key(h) in linked],
                      history=[a for a in prior if key(a) in linked])
    r['comparison']=comparison
    check('Supplier variance',variance_ok if vid and len(alloc)==r['count'] and not copies else None,
          f"{count} positive claims in last five · {cash(amount)} in 30 days · review at 3 claims or ₹5,000")
    r['ambiguous_links']=ambiguities
    r['vendor_status']=vendor['status'].lower() if vendor else ''
    # Also resolve raw printed GSTIN/name against the register (without trusting it for auto-clearance)
    # so suspended vendors like Krishna Marketing trigger State 3 even when OCR leaves the scan unverified.
    raw_id=re.sub(r'[^A-Z0-9]','',str(e.get('identity',{}).get('value') or '').upper())
    raw_name=str(e.get('supplier',{}).get('value') or '').strip()
    matched_vendor=vendor or next(
        (v for v in data['Vendors']
         if (raw_id and re.sub(r'[^A-Z0-9]','',str(v.get('identity_reference') or '').upper())==raw_id)
         or (raw_name and same_supplier_name(v.get('legal_name',''),raw_name))),
        None,
    )
    r['matched_vendor_id']=matched_vendor['vendor_id'] if matched_vendor else ''
    r['matched_vendor_status']=matched_vendor['status'].lower() if matched_vendor else ''
    r.update(checks=checks,usage=usage,alloc=alloc,vendor=vid,competition={},snapshot=state['version'],
             status='Duplicate blocked' if duplicate else 'Ready' if all(c['ok'] for c in checks) else 'Needs review')

def refresh(state,active=None,advance=None):
    pending=[r for r in state['runs'].values() if r['status'] in ('Ready','Needs review','Duplicate blocked')]
    now=datetime.now(timezone.utc)
    for r in pending: review(state,r,now,advance if active is r else None)
    controls.check_renumbered(state,pending)
    for r in pending: check_stages(r)
    groups=defaultdict(dict)
    for r in pending:
        if r['status']=='Duplicate blocked': continue
        for k,u in r['usage'].items():
            groups[k][r['id']]=u['requested']
    for k,members in groups.items():
        if len(members)<2: continue
        total=sum(map(D,members.values()))
        for rid in members:
            r=state['runs'][rid]
            gap=total-D(r['usage'][k]['available'])
            if gap>0: r['competition'][k]=dict(total=str(total),gap=str(gap),members=members)
    for r in pending:
        update_assignment(r,now)


def routing_verified(r):
    """Only attribute a discrepancy to a counterparty after identity and claim checks."""
    passed={c['name'] for c in r.get('checks',[]) if c['ok']}
    blocked={'Dual-reader check','Procurement sync','Replacement supplier','Requested invoice'}
    return (not r.get('single_reader') and not r.get('link_hold') and not r.get('control_hold')
            and {'Supplier','Buyer','Duplicate risk'}<=passed
            and not any(c['name'] in blocked and not c['ok'] for c in r.get('checks',[])))


def open_record_question(r,bad):
    """Ask about procurement facts without guessing the invoice's missing unit or quantity."""
    records=r.get('records',{})
    evidence=r.get('evidence',{})
    allocated_orders={a['po_id'] for a in r.get('alloc',[])}
    for i in range(1,r.get('count',0)+1):
        if f'Line {i} · Order and receipt' not in bad: continue
        def field(name): return evidence.get(f'{i}.{name}',{})
        if any(field(k).get('value') for k in ('po','receipt')): continue
        if not all(field(k).get('verified') and field(k).get('value') for k in ('code','description')): continue
        item=field('code')['value']
        orders=[p for p in records.get('orders',[]) if p['vendor_id']==r['vendor']
                and p['buyer_id']==evidence['buyer']['value'] and p['item_code']==item
                and normalize(p['description'])==normalize(field('description')['value'])
                and D(p['open_qty'])>0]
        if not orders: continue
        receipts=defaultdict(list)
        for h in records['receipts']: receipts[key(h)].append(h)
        if field('unit').get('verified') and not field('qty').get('verified'):
            options=[p['po_id']+'/'+h['receipt_id'] for p in orders for h in receipts[key(p)]
                     if _norm_unit(p['unit'])==_norm_unit(field('unit')['value'])==_norm_unit(h['unit']) and D(h['free'])>0]
            if len(options)>1:
                return ('Confirm order','Procurement',
                        f"Line {i}: multiple open records for {item}: "+', '.join(options)+
                        '. Confirm the applicable order and receipt. AP must still verify the printed quantity.')
        if len(orders)!=1 or field('unit').get('verified') or not field('qty').get('verified'): continue
        p=orders[0]
        deliveries=receipts[key(p)]
        # Require independent support for this PO on another line. Compare only
        # the order and its complete delivery history, never the uncertain unit.
        if p['po_id'] not in allocated_orders or not deliveries or any(h['unit']!=p['unit'] for h in deliveries): continue
        received=sum(D(h['counted_qty']) for h in deliveries)
        ordered=D(p['ordered_qty'])
        if received<ordered:
            return ('Ask receiving','Receiving',
                    f"{p['po_id']} line {p['line_id']} ({item}): {received} of {ordered} {p['unit']} received. "
                    f"Short by {ordered-received} {p['unit']} against the order. Confirm delivery. "
                    f"AP must still verify the printed unit and link invoice line {i}.")


def internal_issue(r):
    """Route verified procurement facts internally even if unrelated fields need AP."""
    if r['status']!='Needs review' or r.get('competition') or r.get('link_hold'): return
    bad={c['name']:c['detail'] for c in r['checks'] if not c['ok']}
    if 'Duplicate risk' in bad or 'Procurement sync' in bad: return
    if r.get('vendor_status')=='suspended':
        return ('Review suspension','Procurement',
                f"Vendor {r['vendor']} is suspended. Confirm vendor status before processing. Do not contact the supplier.")
    if not routing_verified(r) or r.get('vendor_status')!='approved': return
    shortages=[name+' '+detail for name,detail in bad.items() if name.startswith('Receipt ')]
    if shortages and not any(k.startswith('Reading') and k.endswith(('.po','.receipt')) for k in bad):
        return ('Ask receiving','Receiving',
                '. '.join(shortages)+'. Confirm the physical count and update the receipt if necessary.')
    if r.get('ambiguous_links'):
        return ('Confirm order','Procurement',
                '. '.join(r['ambiguous_links'])+'. Confirm the applicable order and receipt for each line.')
    return open_record_question(r,bad)


def receipt_gap(r):
    """Monitor only a single known short receipt with no other open controls."""
    follow=r.get('followup') or {}
    if (r.get('status')!='Needs review' or r.get('requested') or r.get('child')
            or r.get('competition') or r.get('control_hold') or r.get('duplicate_matches')
            or (follow and not (follow.get('automatic') and follow.get('state')=='draft'))):
        return None
    failed=[c['name'] for c in r.get('checks',[]) if not c.get('ok')]
    if len(failed)!=1 or not failed[0].startswith('Receipt '):
        return None
    usage=r.get('usage',{}).get(failed[0])
    if not usage or D(usage['requested'])<=D(usage['available']):
        return None
    gap=dict(usage,label=failed[0],missing=str(D(usage['requested'])-D(usage['available'])))
    receipts=r.get('records',{}).get('receipts',[])
    linked=[h for h in receipts if 'Receipt '+' / '.join(receipt(h))==failed[0]]
    if len(linked)==1:
        source=linked[0]
        peers=[h for h in receipts if key(h)==key(source) and receipt(h)!=receipt(source)]
        # Only value a shortage if every billed unit on this receipt costs the same.
        lines=[a for a in r.get('alloc',[]) if receipt(a)==receipt(source)]
        if lines and sum(D(a['qty']) for a in lines)==D(usage['requested']):
            net=sum(D(a['net']) for a in lines)
            if all(D(a['net'])*D(usage['requested'])==net*D(a['qty']) for a in lines):
                gap['exposure']=money((net*D(gap['missing'])/D(usage['requested'])).quantize(D('0.01')))
        gap['prior']=[dict(invoice=a['invoice_number'],qty=a['qty'])
                      for a in r['records'].get('history',[]) if receipt(a)==receipt(source)]
        gap.update(received=source['counted_qty'],used=str(D(source['counted_qty'])-D(source['free'])),
                   po=source['po_id'],line=source['line_id'],
                   alternatives=[dict(ref=' / '.join(receipt(h)),qty=h['free'],unit=h['unit']) for h in peers])
    return gap


def update_assignment(r,now):
    issue=internal_issue(r)
    if r['status']!='Ready' or r.get('competition'):
        r.pop('receipt_resolution',None)
    watch=r.get('receipt_watch')
    if watch:
        gap=receipt_gap(r)
        expired=now>=datetime.fromisoformat(watch['next_check'])
        if expired or not gap or gap['label']!=watch['label'] or not issue or issue[1]!='Receiving':
            r.pop('receipt_watch')
            if r['status']=='Ready' and not r.get('competition') and watch.get('baseline'):
                before=watch['baseline']
                after=r.get('usage',{}).get(watch['label'])
                if (after and after['unit']==before['unit'] and after['requested']==before['requested']
                        and D(after['available'])>=D(after['requested'])):
                    r['receipt_resolution']=dict(label=watch['label'],previous=before['available'],
                        available=after['available'],requested=after['requested'],unit=after['unit'])
            reason=('Receipt confirmed. All invoice checks passed.' if r['status']=='Ready' and not r.get('competition')
                    else 'Receipt follow-up due. Review the outstanding quantity.' if expired and gap
                    else 'Receipt monitoring stopped. Review the updated evidence.')
            r.setdefault('events',[]).append([now.isoformat(),watch['label']+' · '+reason])
        else:
            watch['message']=f"{gap['label']}: {gap['available']} of {gap['requested']} {gap['unit']} available. Waiting for {gap['missing']} more."
    task=dict(action=issue[0],target=issue[1],reason=issue[2]) if issue else None
    if task and task['target']=='Receiving':
        gap=receipt_gap(r)
        if gap and gap.get('po'):
            alternatives=', '.join(a['ref'] for a in gap['alternatives'] if D(a['qty'])>0)
            request=(f"Please confirm whether another receipt ({alternatives}) covers the remaining units."
                     if alternatives else "Please confirm delivery and update the receipt if the goods arrived.")
            task['reason']=(f"{gap['po']} line {gap['line']}, {gap['label']}. "
                            f"{gap['requested']} {gap['unit']} billed, {gap['available']} available. "
                            f"Short by {gap['missing']} {gap['unit']}. {request}")
    previous=r.get('internal_assignment')
    # Only replace our own unsent draft. A manual edit, response or dispatch
    # belongs to the correspondence workflow and must survive a refresh.
    follow=r.get('followup') or {}
    if follow.get('automatic') and follow.get('state')=='draft' and previous!=task:
        r.pop('followup')
    if task and not r.get('followup') and not r.get('requested'):
        ref=r['evidence']['invoice']
        subject=('Invoice '+ref['value']) if ref['verified'] else 'Invoice under review'
        r['followup']=dict(to=task['target'],state='draft',automatic=True,
                           message=subject+' - '+task['reason'],channel='Internal draft',
                           time=now.isoformat(),next_check=None)
    if previous==task: return
    if previous:
        r.pop('internal_assignment')
        r.setdefault('events',[]).append([now.isoformat(),'Closed internal assignment to '+previous['target']])
    if task:
        r['internal_assignment']=task
        r.setdefault('events',[]).append([now.isoformat(),'Assigned to '+task['target']+' - '+task['reason']])
