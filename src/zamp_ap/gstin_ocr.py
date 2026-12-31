"""Independent, role-bound OCR of GSTIN regions on scanned invoices."""
import io
import re
import subprocess
import time

from PIL import Image, ImageOps

from zamp_ap import reader

DIGITS = '0123456789'
ALPHANUM = DIGITS + 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
FORMAT = re.compile(r'[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][A-Z0-9]Z[A-Z0-9]')


def _regions(rows):
    # Accept only a seller header followed by one billing block. A GSTIN
    # label and value can be split across OCR rows on a skewed scan.
    first = [(text, cells) for page, text, cells in rows if page == 1]
    if any(re.search(r'\b(?:ship(?:ped)?\s+to|consignee|dispatch from)\b', text, re.I)
           for text, _ in first):
        return {}
    boundary = [i for i, (text, _) in enumerate(first)
                if re.search(r'\bbill(?:ed)?\s+to\b', text, re.I)]
    if len(boundary) != 1:
        return {}
    found = {}
    for role, lines in [('identity', first[:boundary[0]]), ('buyer', first[boundary[0]+1:])]:
        words = [(t, b) for _, cells in lines for t, b in cells]
        labels = [b for t, b in words if t.upper().rstrip(':') == 'GSTIN']
        ids = [(t, b) for t, b in words if re.fullmatch('[A-Z0-9]{15}', t)]
        if len(labels) != 1 or len(ids) != 1:
            return {}
        token, box = ids[0]
        if not (0 <= box[0]-labels[0][2] <= .06 and
                abs(reader.mid(box, 1)-reader.mid(labels[0], 1)) < .009):
            return {}
        found[role] = (token, box)
    return found


def _read(img, box, tess, deadline):
    def ocr(crop, mode, alphabet, *args):
        buf = io.BytesIO()
        crop.save(buf, format='PNG')
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        result = subprocess.run([tess, 'stdin', 'stdout', '--psm', str(mode),
                                 '-c', 'tessedit_char_whitelist='+alphabet, *args],
                                input=buf.getvalue(), capture_output=True,
                                timeout=min(5, left), check=True)
        return result.stdout.decode('ascii').strip()

    crop = img.crop((int(box[0]*img.width)-3, int(box[1]*img.height)-4,
                     int(box[2]*img.width)+4, int(box[3]*img.height)+4))
    crop = ImageOps.expand(crop.resize((crop.width*3, crop.height*3)), 20, 255)
    chars = [line.split() for line in ocr(crop, 8, ALPHANUM, 'makebox').splitlines()]
    if len(chars) != 15 or any(len(c) != 6 for c in chars):
        return
    value = ''.join(c[0] for c in chars)
    # Reread malformed segments with their own boxes. Never pass the
    # proposed ID to OCR, replace lookalike characters or guess a checksum.
    for start, end, pattern, alphabet in [(0, 2, '[0-9]{2}', DIGITS),
                                          (11, 15, '[A-Z][A-Z0-9]Z[A-Z0-9]', ALPHANUM)]:
        if re.fullmatch(pattern, value[start:end]):
            continue
        left, right = int(chars[start][1]), int(chars[end-1][3])
        part = ImageOps.expand(crop.crop((left, 0, right, crop.height)), 20, 255)
        text = ocr(part, 7, alphabet)
        if not re.fullmatch(pattern, text):
            return
        value = value[:start]+text+value[end:]
    if FORMAT.fullmatch(value):
        return value


def recover(raw, fields, rows, deadline):
    evidence = fields['evidence']
    pending = {k: f for k, f in evidence.items() if k in ('identity', 'buyer')
               and f['page'] == 1 and not f['verified'] and FORMAT.fullmatch(f['value'])}
    if not pending:
        return
    regions = _regions(rows)
    tess = reader.find_tesseract()
    if not regions or not tess or time.monotonic()+3 >= deadline:
        return
    try:
        clean, _ = reader.preprocess_scan(reader.render(raw, 0, 2.8), quad=fields.get('photo_quads',{}).get(1))
        img = Image.open(io.BytesIO(clean))
        for role, field in pending.items():
            original, box = regions[role]
            if FORMAT.fullmatch(original) and original != field['value']:
                continue
            if _read(img, box, tess, deadline-2) == field['value']:
                field.update(verified=True, box=box, source='GSTIN crop OCR', original_ocr=original)
    except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
        return
