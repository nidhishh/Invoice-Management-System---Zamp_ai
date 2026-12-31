"""Bounded independent scan crops for a compact GST summary."""
import io
import re
import subprocess
import time

from PIL import Image

from zamp_ap import reader


_LINE = re.compile(
    r'(CGST|SGST|IGST|UTGST|Round[ -]?Off)\s*:?\s*(?:Rs\.?|INR)?\s*'
    r'([+-]?(?:\d+|\d{1,3}(?:,\d{2,3})*,\d{3})\.\d{2})', re.I)


def _accept(original, candidate):
    match = _LINE.fullmatch(candidate)
    if not match:
        return False
    label, value = match.groups()
    if not label.lower().startswith('round') and value.startswith(('-', '+')):
        return False
    # Never discard a competing label or amount. A damaged punctuation
    # mark inside the original amount is not evidence of a decimal point.
    if re.search(r'\b(?:discount|freight|advance|surcharge|fee|charge|cess)\b', original, re.I):
        return False
    known = re.findall(r'\b(?:[CSI]GST|UTGST|Round[ -]?Off)\b', original, re.I)
    if known and [label.casefold()] != [word.casefold() for word in known]:
        return False
    amount = re.search(r'(?<![\d.,:+-])([+-]?[\d,]+\.\d{2})\s*$', original)
    return bool(amount and amount[1].replace(',', '') == value.replace(',', ''))


def _crop(image, bounds, tess, deadline):
    x, y, u, v = bounds
    crop = image.crop((x*image.width, y*image.height, u*image.width, v*image.height))
    crop = crop.resize((3*crop.width, 3*crop.height))
    for threshold, mode in [(120, '11'), (95, '12'), (175, '7')]:
        if deadline - time.monotonic() < 2:
            return
        buf = io.BytesIO()
        crop.point(lambda p: 255 if p > threshold else 0).save(buf, format='PNG')
        result = subprocess.run([tess, 'stdin', 'stdout', '--psm', mode],
                                input=buf.getvalue(), capture_output=True, check=True,
                                timeout=min(5, max(.1, deadline-time.monotonic())))
        text = ' '.join(result.stdout.decode(errors='replace').split())
        if _LINE.fullmatch(text):
            return text


def recover(raw, fields, ocr_rows, deadline):
    """Keep original OCR text and record crop provenance. Never infer tax from totals."""
    tess = reader.find_tesseract()
    if not tess:
        return
    deadline = min(deadline-2, time.monotonic()+25)
    for i, start in enumerate(ocr_rows):
        if not re.search(r'\btaxable\s+value\b', start['text'], re.I):
            continue
        stop = next((j for j in range(i+2, min(i+6, len(ocr_rows)))
                     if re.search(r'\b(?:grand|invoice) total\b', ocr_rows[j]['text'], re.I)), None)
        if stop is None or ocr_rows[stop]['page'] != start['page']:
            continue
        rows = ocr_rows[i+1:stop]
        total_box = ocr_rows[stop].get('box')
        if not total_box or not all(row.get('box') for row in rows):
            continue
        aligned = [row['box'][0] for row in rows if abs(row['box'][0]-total_box[0]) < .05]
        if not aligned:
            continue
        left = max(0, min(aligned)-.015)
        image = None
        for row in rows:
            if time.monotonic()+2 >= deadline:
                return
            if 'tax_column' in row or _LINE.fullmatch(row['text']):
                continue
            _, y, u, v = row['box']
            if abs(u-total_box[2]) > .04 or u<=left or not 0 < v-y < .03:
                continue
            bounds = [left, max(0, y-.0025), min(1, u+.008), min(1, v+.0025)]
            try:
                if image is None:
                    data, _ = reader.preprocess_scan(reader.render(raw, start['page']-1, 2.8), quad=fields.get('photo_quads',{}).get(start['page']))
                    image = Image.open(io.BytesIO(data))
                text = _crop(image, bounds, tess, deadline)
            except (ValueError, OSError, subprocess.SubprocessError):
                return
            if text and _accept(row['text'], text):
                row.update(tax_column=text, tax_box=bounds, tax_source='Targeted OCR')
