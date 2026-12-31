"""Read ruled GST tables by separating physical cells before OCR."""
import csv
import io
import re
import subprocess
import time

from PIL import Image

from zamp_ap import reader


def _rules(img, fraction):
    profile = img.point(lambda p: 255 if p < 180 else 0).resize(
        (1, img.height), Image.Resampling.BOX)
    groups = []
    for pos, value in enumerate(profile.tobytes()):
        if value <= 255*fraction:
            continue
        if not groups or pos > groups[-1][-1]+2:
            groups.append([])
        groups[-1].append(pos)
    return [round(sum(g)/len(g)) for g in groups]


def _grid(img, header_y, count):
    horizontal = _rules(img, .4)
    top = max((y for y in horizontal if y < header_y), default=None)
    if top is None:
        return
    ys = [y for y in horizontal if y >= top][:count+2]
    # A shaded header sometimes lacks a bottom border. Infer only the
    # separator between header and first row from regular body spacing.
    if len(ys) >= 3 and abs(ys[1]-top-2*(ys[2]-ys[1])) <= 3:
        ys.insert(1, round((top+ys[1])/2))
        ys = ys[:count+2]
    gaps = [b-a for a, b in zip(ys, ys[1:])]
    if (len(ys) != count+2 or not top < header_y < ys[1] or
            min(gaps) < 24 or max(gaps)-min(gaps) > 4):
        return
    table = img.crop((0, top, img.width, ys[-1]))
    xs = _rules(table.transpose(Image.Transpose.TRANSPOSE), .5)
    if 9 <= len(xs) <= 16 and min(b-a for a, b in zip(xs, xs[1:])) > 14:
        return xs, ys


def _spaced(img, xs, ys):
    stride = max(b-a for a, b in zip(ys, ys[1:]))+16
    out = Image.new('L', (xs[-1]-xs[0]+len(xs)*40, (len(ys)-1)*stride), 255)
    for i, y in enumerate(ys[:-1]):
        for j, x in enumerate(xs[:-1]):
            cell = img.crop((x+4, y+5, xs[j+1]-4, ys[i+1]-5))
            out.paste(cell, (x-xs[0]+20+j*40, i*stride+10))
    return out, stride


def _ocr(img, stride, xs, scale, tess, deadline):
    buf = io.BytesIO()
    img.resize((img.width*scale, img.height*scale)).save(buf, format='PNG')
    left = deadline-time.monotonic()
    if left <= 0:
        raise TimeoutError
    output = subprocess.run([tess, 'stdin', 'stdout', '--psm', '6', 'tsv'],
                            input=buf.getvalue(), check=True, capture_output=True,
                            timeout=min(10, left))
    rows = [['']*(len(xs)-1) for _ in range(img.height//stride)]
    for w in csv.DictReader(io.StringIO(output.stdout.decode(errors='replace')),
                            delimiter='\t', quoting=csv.QUOTE_NONE):
        if not w['text'].strip():
            continue
        x = (int(w['left'])+int(w['width'])/2)/scale
        i = int((int(w['top'])+int(w['height'])/2)/scale/stride)
        for j in range(len(xs)-1):
            if xs[j]-xs[0]+j*40 <= x < xs[j+1]-xs[0]+(j+1)*40:
                rows[i][j] = (rows[i][j]+' '+w['text']).strip()
                break
    return rows


def _amount(text):
    # An isolated quote is a frequent speckle. Preserve every digit and sign.
    text = re.sub(r'^"\s+', '', text)
    # Allow a single OCR space strictly after a valid thousands/lakh comma (e.g. "1,76, 766.00")
    # while still rejecting malformed spaces inside digit groups or around decimals.
    if re.fullmatch(r'(?:\d+|\d{1,3}(?:,\s?\d{2,3})*,\s?\d{3})\.\d{2}', text):
        return re.sub(r',\s?', '', text)


def _apply(fields, rows, xs, ys, width, height):
    labels = {'description':'description', 'hsn/sac':'code', 'hsn':'code',
              'qty':'qty', 'unit':'unit', 'uom':'unit', 'rate':'rate',
              'taxable':'gross', 'gst%':'percent', 'cgst':'CGST', 'sgst':'SGST', 'igst':'IGST'}
    names = [labels.get(x.lower().strip(' .,;')) for x in rows[0]]
    taxes = set(names) & {'CGST', 'SGST', 'IGST'}
    keys = {'description', 'code', 'qty', 'unit', 'rate', 'gross', 'percent'}
    if taxes not in ({'CGST','SGST'}, {'IGST'}) or any(names.count(k)!=1 for k in keys|taxes):
        return
    for i, row in enumerate(rows[1:], 1):
        values = {k: row[names.index(k)] for k in keys|taxes}
        group = {k: fields['evidence'][f'{i}.{k}'] for k in keys}
        if any(f['page'] != 1 or (f['verified'] and f.get('box') and not
               ys[i] < height*reader.mid(f['box'], 1) < ys[i+1]) for f in group.values()):
            continue
        # Require independent row identification even if no words in the
        # original segmentation were usable. Never borrow a neighboring cell.
        if any(not values[k] or values[k] != group[k]['value'] for k in ('description','code','unit')):
            continue
        for k, item in group.items():
            text = _amount(values[k]) if k in ('gross','rate') else values[k]
            if not text or text != item['value']:
                continue
            j = names.index(k)
            box = [xs[j]/width, ys[i]/height, xs[j+1]/width, ys[i+1]/height]
            if not item['verified']:
                item.update(verified=True, source='Ruled cell OCR', box=box)
            if k == 'gross':
                item['amount_kind'] = 'taxable'
                item.setdefault('line_taxes', {})
                found = {name: _amount(values[name]) for name in taxes}
                if all(found.values()):
                    if item.get('line_taxes') and item['line_taxes'] != found:
                        fields['components'].append(f'Conflicting GST readings for line {i}')
                    else:
                        item.update(amount_kind='taxable', line_taxes=found, tax_source='Ruled cell OCR')


def recover(raw, fields, rows, deadline, *, render_scale=2.8):
    count = fields['count']
    headers = [reader.mid(box, 1) for page, text, cells in rows if page == 1
               and 'taxable' in text.lower() for word, box in cells
               if word.lower() in ('hsn', 'hsn/sac')]
    if not 1 <= count <= 30 or len(headers)!=1 or time.monotonic()+5 >= deadline:
        return
    tess = reader.find_tesseract()
    if not tess:
        return
    try:
        clean, _ = reader.preprocess_scan(reader.render(raw, 0, render_scale), quad=fields.get('photo_quads',{}).get(1))
        img = Image.open(io.BytesIO(clean))
        grid = _grid(img, headers[0]*img.height, count)
        if not grid:
            return
        xs, ys = grid
        spaced, stride = _spaced(img, xs, ys)
        for scale in (2, 3):
            cells = _ocr(spaced, stride, xs, scale, tess, deadline-2)
            fields.setdefault('cell_readings', []).append(cells)
            if scale == 2:
                first = cells[0]
            else:
                # Retry reads the same physical cells. Keep a previously
                # resolved description heading if only trailing noise differs.
                header = [a if a.strip(' .,;').lower() == 'description'
                          and b.lower().startswith('description ') else b
                          for a, b in zip(first, cells[0])]
                cells = [header] + cells[1:]
            _apply(fields, cells, xs, ys, img.width, img.height)
    except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
        return
