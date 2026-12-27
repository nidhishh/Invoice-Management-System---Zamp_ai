from pathlib import Path
from reportlab.pdfgen.canvas import Canvas
from openpyxl import Workbook
# Package-qualified imports and centralized samples directory for the src/ layout.
from zamp_ap.paths import SAMPLES_DIR
from zamp_ap.procurement import columns,seed
import csv

def invoice(path,ref="INV-42",items=(("PO-A","R-A",30),("PO-B","R-B",10)),rate=1180,advance=None):
    from decimal import Decimal as D
    alt=ref=='INV-45'
    c=Canvas(path if hasattr(path,"write") else str(path),pagesize=(595,842),invariant=1)
    c.setTitle(ref+' / Tax invoice')
    ink='#162944'
    accent='#096957' if alt else '#204bb0'
    def text(x,y,s,size=10,b=False,color=ink,right=False):
        c.setFillColor(color)
        c.setFont('Helvetica-Bold' if b else 'Helvetica',size)
        (c.drawRightString if right else c.drawString)(x,y,s)
    def rect(x,y,w,h,color):
        c.setFillColor(color)
        c.rect(x,y,w,h,fill=1,stroke=0)
    rect(0,830,595,12,accent)
    if alt:
        rect(0,701,595,129,accent)
        text(34,777,'TAX INVOICE',27,True,'#ffffff')
        text(34,739,'Document no: '+ref,13,True,'#ffffff')
        text(559,779,'Kaveri Controls LLP',17,True,'#ffffff',True)
        text(559,758,'Supplier ID: SYN-KC02',10,False,'#ffffff',True)
        text(559,738,'Peenya Industrial Area, Bengaluru',10,False,'#ffffff',True)
        text(35,674,'Issued: 2026-12-22')
        text(557,674,'Currency: INR',right=True)
    else:
        rect(34,757,36,36,accent)
        text(42,766,'M',21,True,'#ffffff')
        text(80,774,'Meridian Drives Pvt Ltd',17,True)
        text(80,756,'Supplier ID: SYN-MD01',10)
        text(34,724,'42 Industrial Estate, Chakan, Pune 410501')
        text(34,706,'billing@meridian.example',9)
        text(560,778,'TAX INVOICE',19,True,accent,True)
        text(560,748,'Invoice no: '+ref,13,True,ink,True)
        text(560,726,'Date: 2026-12-22',right=True)
        text(560,706,'Currency: INR',right=True)
    rect(34,553,527,98,'#f2f6f8')
    for x,title,lines in [(48,'BILL TO',['Arka Mobility Pvt Ltd','Buyer ID: B-01','Finance Office, Hyderabad']),(315,'SHIP TO',['Arka Mobility - Plant 2','Receiving Bay 04','Patancheru, Telangana'])]:
        text(x,630,title,9,True,accent)
        for j,v in enumerate(lines): text(x,610-16*j,v,10,j==0)
    if alt:
        cols=[('Delivery',60),('SKU',57),('Description',104),('Rate',66),('Basis',43),('GST %',44),('Units',39),('UOM',38),('Amount',76)]
    else:
        cols=[('SKU',49),('Description',110),('PO',39),('GRN',37),('Unit',31),('Qty',29),('Rate',61),('Basis',42),('GST %',44),('Gross',85)]
    top=485 if alt else 529
    text(34,top+13,'SUPPLY DETAILS' if alt else 'GOODS SUPPLIED',9,True,accent)
    text(559,top+13,'Amounts in INR',9,False,ink,True)
    rect(34,top-29,527,29,accent if alt else ink)
    c.setStrokeColor('#ccd6e2')
    c.setLineWidth(.6)
    def cells(vals,y,heading=False):
        x=34
        for (title,w),val in zip(cols,vals):
            right=title in ('Rate','Gross','Amount','GST %','Qty','Units')
            text(x+w-6 if right else x+5,y,val,8 if heading else 9,heading,'#ffffff' if heading else ink,right)
            x+=w
    cells([x[0] for x in cols],top-18,True)
    total=D(0)
    rate=D(str(rate))
    for j,(po,grn,q) in enumerate(items):
        y=top-29-36*(j+1)
        x=34
        for _,w in cols:
            c.rect(x,y,w,36)
            x+=w
        gross=rate*q*(D('1.18') if alt else 1)
        total+=gross
        vals=['DC-719','DRV-20','Drive controller',f'{rate:,.2f}','excl','18%',str(q),'EA',f'{gross:,.2f}'] if alt else ['MTR-10','Drive motor assembly',po,grn,'EA',str(q),f'{rate:,.2f}','incl','18%',f'{gross:,.2f}']
        cells(vals,y+14)
    y=240 if alt else y-40
    text(34,y,'PAYMENT TERMS',9,True,accent)
    text(34,y-20,'Net 30 days from invoice date',10)
    text(34,y-40,'Please reference the invoice number',9)
    text(34,y-53,'on all correspondence.',9)
    net=total/D('1.18')
    rect(300,y-85,261,104,'#eff6f4' if alt else '#f2f6fd')
    for j,(label,v) in enumerate(zip(['Taxable value','IGST (18%)','Total due'] if alt else ['Subtotal','Tax (18%)','Invoice total'],[net,total-net,total])):
        text(315,y-j*32,label,10,j==2)
        text(546,y-j*32,f'{v:,.2f}',12,j==2,accent if j==2 else ink,True)
    if advance:
        text(310,163,f'Advance {advance[0]}: {advance[1]:,.2f}')
    c.line(34,89,561,89)
    text(34,68,'Computer generated tax invoice   /   Synthetic demonstration document',9)
    text(560,68,'1 of 1',9,True,ink,True)
    c.save()

def scan(root):
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    # Import render helper from the zamp_ap package.
    from zamp_ap.reader import render
    from io import BytesIO
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        original=Path(d)/'original.pdf'
        invoice(original,'INV-46',[('PO-B','R-B',8)])
        image=Image.open(BytesIO(render(original.read_bytes(),0,2.5))).convert('L')
        image=image.rotate(.65,resample=Image.Resampling.BICUBIC,fillcolor=255)
        image=Image.blend(image,Image.effect_noise(image.size,36),.055)
        png=BytesIO()
        image.save(png,format='PNG')
        c=Canvas(str(root/'INV-46-scan.pdf'),pagesize=(595,842))
        c.drawImage(ImageReader(png),0,0,595,842)
        c.save()

def advance_example(root):
    from openpyxl import load_workbook
    book=load_workbook(root/'procurement.xlsx')
    book['Advances'].append(['ADV-7','V1','PO-B',5000,1000,'INR'])
    book.save(root/'procurement-advances.xlsx')
    invoice(root/'INV-57-advance.pdf','INV-57',[('PO-B','R-B',10)],advance=('ADV-7',4000))

if __name__=="__main__":
    # Write regenerated synthetic fixtures to the repo-root samples/ folder.
    root=SAMPLES_DIR
    (root/'csv').mkdir(parents=True,exist_ok=True)
    book=Workbook()
    book.remove(book.active)
    for k,v in columns.items():
        sheet=book.create_sheet(k)
        with (root/'csv'/(k+'.csv')).open('w',newline='') as f:
            writer=csv.writer(f)
            for row in [v.split(),*seed[k]]:
                sheet.append(row)
                writer.writerow(row)
    book.save(root/'procurement.xlsx')
    invoice(root/'INV-42.pdf')
    invoice(root/'INV-43.pdf','INV-43',[('PO-A','R-A',30)])
    invoice(root/'INV-44.pdf','INV-44',[('PO-A','R-A',10)],1416)
    invoice(root/'INV-45-unfamiliar.pdf','INV-45',[('','DC-719',6)],2000)
    invoice(root/'INV-44-R1.pdf','INV-44-R1',[('PO-A','R-A',10)])
    advance_example(root)
    scan(root)
