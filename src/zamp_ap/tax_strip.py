"""Bounded reread of adjacent GST percentage and IGST amount columns."""
import io
import re
import subprocess
import time
from statistics import median
from PIL import Image, ImageOps
from zamp_ap import reader

def despeckle(image, centers, pitch):
    """Remove tiny compact marks above the baseline, retaining signs and decimal dots."""
    pixels=image.load()
    for y in range(image.height):
        for x in range(image.width):
            if pixels[x,y]!=0: continue
            stack=[(x,y)]
            blob=[]
            while stack:
                a,b=stack.pop()
                if not (0<=a<image.width and 0<=b<image.height) or pixels[a,b]!=0:continue
                pixels[a,b]=1
                blob.append((a,b))
                stack.extend([(a+1,b),(a-1,b),(a,b+1),(a,b-1)])
            xs,ys=zip(*blob)
            w,h=max(xs)-min(xs)+1,max(ys)-min(ys)+1
            if (max(w,h)<=pitch*.13 and w<=1.5*h and
                    any(-pitch*.42 < min(ys)-center < -pitch*.03 for center in centers)):
                for a,b in blob:pixels[a,b]=255
    return image


def recover(raw, fields, rows, deadline):
    count=fields['count']
    if not 2<=count<=20 or time.monotonic()+5>=deadline: return
    headers=[cells for page,_,cells in rows if page==1 and 'IGST' in reader.taxable_columns(cells)]
    if len(headers)!=1: return
    columns={t.lower().strip(' .|:'):b for t,b in headers[0]}
    evidence=fields['evidence']
    totals=[evidence[f'{i}.gross'] for i in range(1,count+1)]
    if not all(t['verified'] and t.get('box') and t['page']==1 and t.get('amount_kind')=='taxable' for t in totals): return
    centers=[reader.mid(t['box'],1) for t in totals]
    gaps=[b-a for a,b in zip(centers,centers[1:])]
    pitch=median(gaps)
    if not .009<pitch<.06 or any(abs(g-pitch)>.18*pitch for g in gaps): return
    if not 0<centers[0]-reader.mid(columns['gst%'],1)<1.6*pitch: return
    tess=reader.find_tesseract()
    if not tess: return
    try:
        clean,_=reader.preprocess_scan(reader.render(raw,0,2.8), quad=fields.get('photo_quads',{}).get(1))
        im=Image.open(io.BytesIO(clean))
        left=max(t['box'][2] for t in totals)+.002
        right=min(1,columns['igst'][2]+.012)
        if not left<columns['gst%'][0]<columns['igst'][0] or right-left>.38: return
        top=round((centers[0]-.48*pitch)*im.height)
        bottom=round((centers[-1]+.45*pitch)*im.height)
        crop=im.crop((round(left*im.width),top,round(right*im.width),bottom))
        binary=crop.point(lambda p:255 if p>145 else 0)
        despeckle(binary,[c*im.height-top for c in centers],pitch*im.height)
        buf=io.BytesIO()
        ImageOps.expand(binary.resize((binary.width*2,binary.height*2)),20,255).save(buf,format='PNG')
        result=subprocess.run([tess,'stdin','stdout','--psm','6','-c',
            'tessedit_char_whitelist=0123456789.,+-'],input=buf.getvalue(),capture_output=True,
            timeout=max(.01,min(8,deadline-time.monotonic()-2)),check=True)
        lines=result.stdout.decode('ascii').strip().splitlines()
    except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
        return
    fields['tax_strip_readings']=lines
    _apply(fields,lines,centers,pitch,left,columns['gst%'][2])


def _apply(fields,lines,centers,pitch,left,right):
    count=fields['count']
    evidence=fields['evidence']
    totals=[evidence[f'{i}.gross'] for i in range(1,count+1)]
    if len(lines)!=count: return
    for i,(total,line,y) in enumerate(zip(totals,lines,centers),1):
        match=re.fullmatch(r'(\d{1,2}(?:\.\d+)?)\s+(\d{1,3}(?:,\d{3})*|\d+)\.(\d{2})',line)
        percent=evidence[f'{i}.percent']
        if not match or percent['page']!=1 or match[1]!=percent['value']: continue
        value=match[2].replace(',','')+'.'+match[3]
        if total.get('line_taxes') and total['line_taxes']!={'IGST':value}:
            fields['components'].append(f'Conflicting GST readings for line {i}')
            continue
        total.update(line_taxes={'IGST':value},tax_source='GST column OCR')
        if not percent['verified']:
            percent.update(verified=True,source='GST column OCR',
                           box=[left,y-pitch*.45,right,y+pitch*.45])
