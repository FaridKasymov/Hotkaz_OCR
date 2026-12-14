"""Offline Russian internal-passport MRZ validation. No storage or logging."""
import io
import re
import subprocess
from datetime import date
from PIL import Image, ImageOps


def check(value):
    return str(sum((0 if c == '<' else int(c) if c.isdigit() else ord(c)-55) * (7,3,1)[i%3]
                   for i,c in enumerate(value)) % 10)


def parse_line(line):
    line = re.sub(r'\s', '', line.upper())
    if len(line) != 44 or line[10:13] != 'RUS':
        return {}
    if not re.fullmatch(r'\d{10}RUS\d{7}[MF]<{7}\d{13}<\d{2}', line):
        return {}
    if any(check(value) != digit for value,digit in (
        (line[:9],line[9]), (line[13:19],line[19]),
        (line[28:42],line[42]), (line[:10]+line[13:20]+line[21:43],line[43]))):
        return {}
    # The century is ambiguous; use the current century only for non-future dates.
    def decode(s):
        year = 2000 + int(s[:2])
        if year > date.today().year: year -= 100
        d = date(year,int(s[2:4]),int(s[4:6]))
        if d > date.today(): raise ValueError('future date')
        return d.strftime('%d.%m.%Y')
    try:
        return dict(series=line[:3]+line[28],number=line[3:9],birth=decode(line[13:19]),
                    issued=decode(line[29:35]),department=line[35:38]+'-'+line[38:41],
                    gender='Мужской' if line[20]=='M' else 'Женский')
    except ValueError:
        return {}


def read_mrz(tesseract, image, tessdata):
    with Image.open(io.BytesIO(image)) as im:
        im = ImageOps.exif_transpose(im).convert('L')
        if im.width > im.height: return {}
        if im.width > 2400:
            im.thumbnail((2400, 3600), Image.Resampling.LANCZOS)
        for top, bottom in ((.89,.97), (.905,.95), (.82,1.0), (.86,.96)):
            crop = ImageOps.autocontrast(im.crop((0,int(im.height*top),im.width,int(im.height*bottom))))
            factor = min(3.0, 3000 / crop.width)
            crop = crop.resize((round(crop.width*factor),round(crop.height*factor)))
            data=io.BytesIO(); crop.save(data,format='PNG')
            for psm in (6,11):
                try:
                    result=subprocess.run([tesseract,'stdin','stdout','--tessdata-dir',str(tessdata),'-l','eng',
                    '--psm',str(psm),'-c','tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789<'],
                    input=data.getvalue(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=12)
                except subprocess.TimeoutExpired:
                    continue
                for line in result.stdout.decode('utf-8','replace').splitlines():
                    found=parse_line(line)
                    if found: return found
    return {}
