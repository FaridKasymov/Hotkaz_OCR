#!/usr/bin/env python3
"""Local passport OCR review prototype. Uploaded images are processed in memory only."""
from __future__ import annotations

import json
import csv
import io
import os
import re
import shutil
import subprocess
import threading
import time
import sys
from datetime import datetime
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from PIL import Image, ImageOps, ImageFilter
import cv2
import numpy as np
from mrz import read_mrz
import diagnostics

os.environ["OMP_THREAD_LIMIT"] = "1"
OCR_CONTEXT = threading.local()
OCR_SLOT = threading.Lock()

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DATA_ROOT = ROOT / ("work" if getattr(sys, "frozen", False) else "ocr-data")
MAX_UPLOAD = 15 * 1024 * 1024
ALLOWED = {"image/jpeg", "image/png", "image/tiff", "image/heic", "image/heif", "image/bmp"}
TESSDATA = DATA_ROOT / "tessdata"
TESSDATA_BEST = DATA_ROOT / "tessdata_best"
PADDLE_MODEL = DATA_ROOT / "models" / "eslav_PP-OCRv5_rec_mobile.onnx"
PADDLE_LOCK = threading.Lock()
PADDLE_ENGINE = None
Image.MAX_IMAGE_PIXELS = 25_000_000

PAGE = r'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Локальный OCR паспорта</title><style>
:root{font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#17212b;background:#f3f6f8}*{box-sizing:border-box}
body{margin:0;padding:32px 18px}.wrap{max-width:920px;margin:auto}.card{background:white;border:1px solid #dce3e8;border-radius:16px;padding:24px;margin:16px 0;box-shadow:0 4px 18px #1a2b3a0a}
h1{font-size:26px;margin:0 0 8px}.sub{color:#52616c;margin:0}.privacy{background:#edf7f1;border-color:#d2e9da;color:#245536}.row{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
input[type=file]{max-width:100%;padding:8px;border:1px solid #ccd5dc;border-radius:8px}button{border:0;border-radius:8px;padding:11px 17px;background:#155eef;color:#fff;font-weight:600;cursor:pointer}button.secondary{background:#e9eef3;color:#18222b}button:disabled{opacity:.5;cursor:wait}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}.field label{display:block;font-weight:600;font-size:14px;margin-bottom:5px}.field input,.field select{width:100%;padding:11px;border:1px solid #cbd5dc;border-radius:8px;font:inherit;background:#fff}.hint{font-size:13px;color:#65747e}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f6f8fa;border-radius:10px;padding:16px;min-height:68px;margin-bottom:0}.status{min-height:25px;color:#53616b}img.preview{display:none;max-width:100%;max-height:360px;object-fit:contain;border-radius:8px}.hidden{display:none!important}
.wrap{max-width:1320px;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:0 20px}.wrap>h1,.wrap>.sub,.wrap>.privacy{grid-column:1/-1}.wrap>section{min-width:0}#photo-view{overflow:hidden;border-radius:8px}img.preview{max-height:650px;width:100%;height:auto;object-fit:contain;cursor:zoom-in}#photo-view:hover img.preview{transform:scale(2.5)}@media(max-width:900px){.wrap{display:block}}
@media(max-width:620px){body{padding:18px 12px}.card{padding:18px}.grid{grid-template-columns:1fr}}
.sex-selector{display:flex;gap:4px;padding:4px;background:#e6edf7;border:1px solid #d5deeb;border-radius:10px}.sex-selector label{position:relative;flex:1;cursor:pointer;margin:0}.sex-selector input{position:absolute;opacity:0;width:1px!important;height:1px}.sex-selector span{display:block;text-align:center;padding:9px;border-radius:7px}.sex-selector input:checked+span{background:#155eef;color:white}.sex-selector input:focus-visible+span{outline:2px solid #0a3b9c}</style></head><body><main class="wrap">
<h1>Проверка распознавания паспорта</h1><p class="sub">Загрузите изображение, просмотрите распознанный текст и вручную сверьте поля с документом.</p>
<section class="card privacy"><b>Обработка только на этом компьютере.</b> Фото и результат не сохраняются на сервере и не передаются в интернет. Используйте тестовый или обезличенный документ.</section>
<section class="card"><form id="form"><div class="row"><input id="file" name="image" type="file" accept="image/*" required><button id="submit">Распознать локально</button></div><p class="hint">JPG, PNG, TIFF, HEIC или BMP; максимум 15 МБ.</p></form><p class="status" id="status" aria-live="polite"></p><progress id="ocr-progress" class="hidden" aria-label="Распознавание паспорта" style="width:100%;height:14px"></progress><div id="photo-view"><img class="preview" id="preview" alt="Предпросмотр загруженного изображения"></div><p class="hint">Наведите мышь на фото для увеличения участка под курсором.</p></section>
<section class="card hidden" id="result"><div class="row" style="justify-content:space-between"><h2 style="margin:0">Распознанные поля</h2><span id="engine" class="hint"></span></div><p class="hint">Поля можно исправить вручную. Перед использованием обязательно сверьте их с паспортом.</p><button class="secondary hidden" id="replace-manual" type="button">Заменить ручные правки результатом OCR</button>
<h3>Сведения о лице</h3><div class="grid">
<div class="field"><label for="surname">Фамилия</label><input id="surname" autocomplete="off"><button id="surname-alt" class="secondary hidden" type="button" style="margin-top:6px"></button></div><div class="field"><label for="given">Имя</label><input id="given" autocomplete="off"></div>
<div class="field"><label for="patronymic">Отчество</label><input id="patronymic" autocomplete="off"></div><div class="field"><label for="birth">Дата рождения</label><input id="birth" placeholder="ДД.ММ.ГГГГ" autocomplete="off"></div>
<div class="field"><label for="gender">Пол</label><select id="gender" class="hidden" tabindex="-1" aria-hidden="true"><option value="">Выберите после сверки</option><option value="Мужской">Мужской</option><option value="Женский">Женский</option></select><div class="sex-selector" role="radiogroup" aria-label="Пол"><label><input type="radio" name="local-gender" value="Мужской"><span>Мужской</span></label><label><input type="radio" name="local-gender" value="Женский"><span>Женский</span></label></div></div><div class="field"><label for="country">Государство</label><input id="country" value="РОССИЙСКАЯ ФЕДЕРАЦИЯ" readonly></div><div class="field"><label for="birthplace">Место рождения</label><input id="birthplace" autocomplete="off"></div>
</div><h3>Документ</h3><div class="grid">
<div class="field"><label for="series">Серия</label><input id="series" autocomplete="off"></div><div class="field"><label for="number">Номер</label><input id="number" autocomplete="off"></div>
<div class="field"><label for="issued_by">Кем выдан — код подразделения</label><input id="issued_by" autocomplete="off"></div><div class="field"><label for="issued">Дата выдачи</label><input id="issued" placeholder="ДД.ММ.ГГГГ" autocomplete="off"></div>
<div class="field"><label for="department">Код подразделения</label><input id="department" placeholder="000-000" autocomplete="off"></div>
</div><h3>Весь распознанный текст</h3><pre id="raw"></pre><div class="row" style="margin-top:16px"><button class="secondary" id="clear" type="button">Очистить результат</button></div></section>
</main><script>
async function readOcrResponse(response, update) {
  if (!response.ok || !(response.headers.get('content-type') || '').includes('ndjson')) {
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Ошибка OCR');
    return data;
  }
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = '', result;
  try {
    while (true) {
      const {value, done} = await reader.read();
      buffer += decoder.decode(value, {stream: !done});
      const lines = buffer.split('\n'); buffer = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (event.error) throw new Error(event.error);
        if (event.progress !== undefined) update(event.progress, event.stage || 'Готово');
        if (event.result) result = event.result;
      }
      if (done) break;
    }
  } finally { reader.releaseLock(); }
  if (!result) throw new Error('Соединение прервано. Повторите распознавание.');
  return result;
}
function showOcrProgress(value, stage) {
  const bar = document.getElementById('ocr-progress');
  bar.max = 100; bar.value = value;
  document.getElementById('status').textContent = `${value}% — ${stage}`;
}

const form=document.querySelector('#form'),file=document.querySelector('#file'),status=document.querySelector('#status'),preview=document.querySelector('#preview'),result=document.querySelector('#result');
let previewUrl,ocrRequest=0,ocrBusy=false,lastOcrFields=null;
const dirtyFields=new Set();
const editableFields=['surname','given','patronymic','birth','gender','birthplace','series','number','issued_by','issued','department'];
function setFieldValue(field,value){document.getElementById(field).value=value||'';if(field==='gender')document.querySelectorAll('[name=local-gender]').forEach(r=>r.checked=r.value===value);}
function refreshReplaceButton(){document.querySelector('#replace-manual').classList.toggle('hidden',ocrBusy||!lastOcrFields||![...dirtyFields].some(field=>lastOcrFields[field]));}
function markManual(field){dirtyFields.add(field);refreshReplaceButton();}
function clearResultFields(){for(const el of document.querySelectorAll('#result input,#result select')){if(el.type==='radio')el.checked=false;else el.value=''}document.querySelector('#country').value='РОССИЙСКАЯ ФЕДЕРАЦИЯ';document.querySelector('#raw').textContent='';document.querySelector('#engine').textContent='';document.querySelector('#surname-alt').classList.add('hidden');dirtyFields.clear();lastOcrFields=null;refreshReplaceButton();}
for(const field of editableFields){if(field!=='gender')document.getElementById(field).addEventListener('input',()=>markManual(field));}
document.querySelector('#photo-view').addEventListener('mousemove',e=>{const box=document.querySelector('#photo-view').getBoundingClientRect();preview.style.transformOrigin=`${100*(e.clientX-box.left)/box.width}% ${100*(e.clientY-box.top)/box.height}%`;});
document.querySelectorAll('[name=local-gender]').forEach(r=>r.addEventListener('change',()=>{document.querySelector('#gender').value=r.value;markManual('gender');}));
file.addEventListener('change',()=>{ocrRequest++;if(previewUrl)URL.revokeObjectURL(previewUrl);clearResultFields();result.classList.toggle('hidden',!file.files[0]);if(file.files[0]){previewUrl=URL.createObjectURL(file.files[0]);preview.src=previewUrl;preview.style.display='block';status.textContent='Фото выбрано. Запустите распознавание.';}else{previewUrl=null;preview.removeAttribute('src');preview.style.display='none';status.textContent='';}});
form.addEventListener('submit',async e=>{
  e.preventDefault();
  const source=file.files[0];if(!source)return;
  const request=++ocrRequest;
  result.classList.remove('hidden');
  const button=document.querySelector('#submit');button.disabled=true;ocrBusy=true;refreshReplaceButton();
  showOcrProgress(0,'Загрузка фото');document.querySelector('#ocr-progress').classList.remove('hidden');
  status.textContent='Распознаю изображение на этом компьютере…';
  try{
    const response=await fetch('/ocr?progress=1',{method:'POST',body:new FormData(form)});
    const data=await readOcrResponse(response,(value,stage)=>{if(request===ocrRequest)showOcrProgress(value,stage);});
    if(request!==ocrRequest||source!==file.files[0])return;
    if(!response.ok)throw Error(data.error||'Не удалось обработать изображение');
    lastOcrFields={...data.fields,issued_by:data.fields.department||''};
    for(const key of editableFields)if(!dirtyFields.has(key))setFieldValue(key,lastOcrFields[key]);
    refreshReplaceButton();
    const alt=document.querySelector('#surname-alt');alt.textContent=data.alternatives?.surname?'Другой вариант: '+data.alternatives.surname:'';
    alt.classList.toggle('hidden',!data.alternatives?.surname);
    document.querySelector('#engine').textContent=data.engine;document.querySelector('#raw').textContent=data.text||'Текст не распознан';
    status.textContent=data.warning||'Готово. Сверьте и при необходимости исправьте каждое поле.';
    if(dirtyFields.size)status.textContent+=' Ручные правки сохранены.';
  }catch(err){if(request===ocrRequest&&source===file.files[0])status.textContent=err.message;}
  finally{button.disabled=false;ocrBusy=false;refreshReplaceButton();document.querySelector('#ocr-progress').classList.add('hidden');}
});
document.querySelector('#replace-manual').addEventListener('click',()=>{if(!lastOcrFields)return;for(const field of [...dirtyFields])if(lastOcrFields[field]){setFieldValue(field,lastOcrFields[field]);dirtyFields.delete(field);}refreshReplaceButton();status.textContent='Доступные варианты OCR подставлены вместо ручных правок. Сверьте поля с документом.';});
document.querySelector('#surname-alt').addEventListener('click',()=>{const input=document.querySelector('#surname'),alt=document.querySelector('#surname-alt');const previous=input.value;input.value=alt.textContent.replace('Другой вариант: ','');alt.textContent='Другой вариант: '+previous;markManual('surname');});
document.querySelector('#clear').addEventListener('click',()=>{ocrRequest++;clearResultFields();result.classList.add('hidden');status.textContent='Результат удалён из памяти страницы.';file.value='';preview.removeAttribute('src');preview.style.display='none';if(previewUrl)URL.revokeObjectURL(previewUrl);previewUrl=null;});
</script></body></html>'''


def normalize_passport_number(fields: dict) -> None:
    """Split a complete printed number, and reject incomplete/ambiguous values."""
    series = re.sub(r"\s", "", str(fields.get("series") or ""))
    number = re.sub(r"\s", "", str(fields.get("number") or ""))
    if re.fullmatch(r"\d{10}", number):
        if not series or series == number[:4]:
            series, number = number[:4], number[4:]
        else:
            number = ""
    elif re.fullmatch(r"\d{10}", series):
        if not number or number == series[4:]:
            series, number = series[:4], series[4:]
        else:
            series = ""
    elif re.fullmatch(r"\d{6}", series) and re.fullmatch(r"\d{4}", number):
        series, number = number, series
    fields["series"] = series if re.fullmatch(r"\d{4}", series) else ""
    fields["number"] = number if re.fullmatch(r"\d{6}", number) else ""


def extract_fields(text: str, tesseract: str | None = None, upright_image: bytes | None = None,
                   source_image: bytes | None = None, progress=None, verified=None) -> dict[str, str]:
    fields = {"surname": "", "given": "", "patronymic": "", "birth": "",
              "series": "", "number": "", "issued": "", "issued_by": "",
              "birthplace": "", "gender": "", "department": ""}
    normalized = text.replace("\u00a0", " ")
    m = re.search(r"(?<!\d)(\d{2})\s?(\d{2})\s?(\d{6})(?!\d)", normalized)
    if m:
        fields["series"] = m.group(1) + m.group(2)
        fields["number"] = m.group(3)
    m = re.search(r"(?<!\d)(\d{3})\s?[−–—-]\s?(\d{3})(?!\d)", normalized)
    if m:
        fields["department"] = f"{m.group(1)}-{m.group(2)}"
    for line in normalized.splitlines():
        low = line.lower()
        date = re.search(r"(?<!\d)(\d{2}[.\-/]\d{2}[.\-/]\d{4})(?!\d)", line)
        if date and ("рожден" in low or "рождения" in low):
            fields["birth"] = date.group(1)
        if date and "выдачи" in low:
            fields["issued"] = date.group(1)
    dates = re.findall(r"(?<!\d)(\d{2}[.\-/]\d{2}[.\-/]\d{4})(?!\d)", normalized)
    if len(dates) == 2 and not fields["birth"] and not fields["issued"]:
        try:
            ordered = sorted(dates, key=lambda value: datetime.strptime(value.replace("/", ".").replace("-", "."), "%d.%m.%Y"))
            fields["birth"], fields["issued"] = ordered
        except ValueError:
            pass
    male = bool(re.search(r"\bМУЖ\.?\b", normalized, flags=re.IGNORECASE))
    female = bool(re.search(r"\bЖЕН\.?\b", normalized, flags=re.IGNORECASE))
    if male != female:
        fields["gender"] = "Мужской" if male else "Женский"
    verified = verified or {}
    fields.update(verified)
    required = set(fields) - set(verified)
    # The UI and SKALA use the department code instead of authority prose.
    if fields.get('department'):
        required.discard('issued_by')
    if tesseract:
        precise = {}
        uncertain = set()
        # Prefer the OCR-selected upright, deskewed variant for fixed-layout zones.
        # The original image remains a fallback for unusual crops or failed rectification.
        for index, image in enumerate((upright_image, source_image)):
            if not image:
                continue
            if progress: progress(45 + index * 10, "Чтение полей паспорта")
            needed = required - (set(precise) - uncertain)
            if not needed: break
            OCR_CONTEXT.field_confidence = {}
            for key, value in read_precise_layout_fields(tesseract, image, needed).items():
                if value and key not in precise:
                    precise[key] = value
                if key in {'surname', 'given', 'patronymic'}:
                    if getattr(OCR_CONTEXT, 'field_confidence', {}).get(key, 0) < 90:
                        uncertain.add(key)
                    else:
                        if key in uncertain: precise[key] = value
                        uncertain.discard(key)
            if all(precise.get(key) for key in ("surname", "given", "patronymic", "birth",
                                                "issued", "issued_by", "birthplace")) and (
                    precise.get("gender") or fields["gender"]):
                break
        legacy = {}
        for index, image in enumerate((upright_image, source_image)):
            if not image:
                continue
            if progress: progress(65 + index * 8, "Проверка полей паспорта")
            needed = (required - set(precise) | uncertain) - set(legacy)
            if not needed: break
            fallback = read_layout_fields(tesseract, image, fields["series"] + fields["number"], needed)
            for key, value in fallback.items():
                if value and key not in legacy and plausible_field(key, value):
                    legacy[key] = value
            if all(legacy.get(key) or precise.get(key) or fields[key] for key in fields):
                break
        for key in fields:
            if key in ("surname", "given", "patronymic"):
                candidates = [value for value in (precise.get(key), legacy.get(key), fields[key])
                              if value and plausible_field(key, value)]
                if candidates:
                    fields[key] = max(candidates, key=len)
            elif key == "birthplace":
                candidates = [value for value in (precise.get(key), legacy.get(key), fields[key])
                              if value and plausible_field(key, value)]
                with_region = [value for value in (legacy.get(key), precise.get(key), fields[key])
                               if value and plausible_field(key, value) and re.search(
                    r"[А-ЯЁ-]+(?:СКОЙ|СКАЯ|СКОГО) (?:ОБЛАСТИ|ОБЛ|КРАЯ|КРАЙ)$", value)]
                fields[key] = with_region[0] if with_region else (candidates[0] if candidates else "")
            elif key == "issued_by":
                fields[key] = next((value for value in (precise.get(key), legacy.get(key), fields[key])
                                    if value and plausible_field(key, value)), "")
            elif key in ("birth", "issued", "gender"):
                fields[key] = precise.get(key) or legacy.get(key) or fields[key]
            else:
                fields[key] = legacy.get(key) or fields[key]
    fields.update(verified)
    return fields


def paddle_surname(image: bytes, current: str) -> tuple[str, str]:
    """Use a bundled, offline Russian PP-OCRv5 model as a second reading of the name line."""
    global PADDLE_ENGINE
    if not PADDLE_MODEL.is_file():
        return current, ""
    try:
        from rapidocr import RapidOCR, ModelType, OCRVersion, LangRec
        with Image.open(io.BytesIO(image)) as opened:
            picture = np.asarray(ImageOps.exif_transpose(opened).convert("RGB"))
        if not .60 <= picture.shape[1] / picture.shape[0] <= .90:
            return current, ""
        boxes = ((.52, .54, .78, .575), (.50, .545, .76, .575), (.50, .545, .80, .59),
                 (.50, .55, .80, .61), (.50, .575, .80, .61))
        readings: dict[str, list[float]] = {}
        with PADDLE_LOCK:
            if PADDLE_ENGINE is None:
                PADDLE_ENGINE = RapidOCR(params={
                    "Global.use_det": False, "Global.use_cls": False,
                    "Global.use_rec": True, "Global.log_level": "error",
                    "Rec.lang_type": LangRec.ESLAV, "Rec.model_type": ModelType.MOBILE,
                    "Rec.ocr_version": OCRVersion.PPOCRV5,
                    "Rec.model_path": str(PADDLE_MODEL),
                })
            for x1, y1, x2, y2 in boxes:
                crop = picture[round(y1 * picture.shape[0]):round(y2 * picture.shape[0]),
                               round(x1 * picture.shape[1]):round(x2 * picture.shape[1])]
                if crop.size == 0:
                    continue
                result = PADDLE_ENGINE(crop)
                for line, score in zip(result.txts or (), result.scores or ()):
                    if score < .5:
                        continue
                    converted = str(line).upper().translate(str.maketrans({
                        "A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н",
                        "K": "К", "M": "М", "O": "О", "P": "Р", "T": "Т",
                        "X": "Х", "Y": "У", "3": "З", "b": "Ь",
                    }))
                    for word in re.findall(r"[А-ЯЁ]{4,25}", converted):
                        if word not in {"РОССИИ", "ФАМИЛИЯ"}:
                            readings.setdefault(word, []).append(float(score))
        if not readings:
            return current, ""
        def rank(item: tuple[str, list[float]]) -> tuple[int, int, float]:
            word, scores = item
            distance = sum(a != b for a, b in zip(word, current)) if len(word) == len(current) else 99
            return (-distance, len(scores), max(scores))
        candidate, scores = max(readings.items(), key=rank)
        if candidate == current:
            return current, ""
        # A one-letter disagreement seen in multiple crops is useful, but still
        # requires the operator's visual check before any SKALA form is filled.
        if current and len(candidate) == len(current) and sum(a != b for a, b in zip(candidate, current)) == 1 and len(scores) >= 2:
            return candidate, current
        if not current and len(scores) >= 2 and max(scores) >= .6:
            return candidate, ""
        return current, candidate if len(scores) >= 2 else ""
    except Exception:
        return current, ""


def plausible_field(field: str, value: str) -> bool:
    value = value.upper().strip()
    if field == "issued_by":
        return len(value) >= 15 and len(re.findall(
            r"ОТДЕЛ|УФМС|МВД|МИГРАЦ|РОССИИ|ПОЛИЦ|ОБЛАСТ|ОКРУГ|РАЙОН", value)) >= 2
    if field == "birthplace":
        return bool(re.match(
            r"^(?:ГОР|ГОРОД|Г|ДЕР|ДЕРЕВНЯ|СЕЛО|С|ПГТ|ПОС|ПОСЕЛОК|ХУТ|СТАНИЦА|АУЛ)\s+[А-ЯЁ]", value))
    if field in ("surname", "given", "patronymic"):
        return bool(re.fullmatch(r"[А-ЯЁ-]{3,25}", value))
    return True


def run_field_ocr(command, **kwargs):
    deadline = getattr(OCR_CONTEXT, 'field_deadline', None)
    if deadline and time.monotonic() >= deadline:
        OCR_CONTEXT.partial = True
        return subprocess.CompletedProcess(command, 124, stdout=b'')
    kwargs['timeout'] = min(60, max(1, deadline-time.monotonic())) if deadline else 60
    try:
        return subprocess.run(command, **kwargs)
    except subprocess.TimeoutExpired:
        OCR_CONTEXT.partial = True
        return subprocess.CompletedProcess(command, 124, stdout=b'')


def read_layout_fields(tesseract: str, image: bytes, fallback_serial: str = "", needed=None) -> dict[str, str]:
    """Read the fixed text zones of a two-page Russian internal passport."""
    with Image.open(io.BytesIO(image)) as im:
        if not 0.60 <= im.width / im.height <= 0.90:
            return {}
        regions = {
            "issued_by": (0.25, 0.08, 0.93, 0.21, 6),
            "issued": (0.16, 0.195, 0.47, 0.255, 6),
            "surname": (0.38, 0.55, 0.91, 0.61, 7),
            "given": (0.40, 0.62, 0.91, 0.67, 7),
            "patronymic": (0.39, 0.65, 0.92, 0.71, 6),
            "gender": (0.35, 0.69, 0.57, 0.75, 7),
            "birth": (0.58, 0.695, 0.88, 0.755, 6),
            "birthplace": (0.38, 0.735, 0.93, 0.81, 6),
        }
        found = {}
        for field, (x1, y1, x2, y2, psm) in regions.items():
            if needed is not None and field not in needed: continue
            crop = im.crop((round(x1 * im.width), round(y1 * im.height),
                            round(x2 * im.width), round(y2 * im.height)))
            if field in ("issued", "birth"):
                crop = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)
            numeric = field in ("issued", "birth")
            if numeric:
                data = io.BytesIO()
                crop.save(data, format="PNG")
                command = [tesseract, "stdin", "stdout", "--tessdata-dir", str(TESSDATA),
                           "-l", "eng", "--psm", str(psm),
                           "-c", "tessedit_char_whitelist=0123456789."]
                result = run_field_ocr(command, input=data.getvalue(),
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        timeout=20, check=False)
                if result.returncode:
                    continue
                decoded = result.stdout.decode("utf-8", "replace")
            else:
                decoded = read_russian_crop(tesseract, crop, psm, field)
            if numeric:
                date = re.search(r"(?<!\d)\d{2}\.\d{2}\.\d{4}(?!\d)", decoded)
                if date:
                    try:
                        datetime.strptime(date.group(), "%d.%m.%Y")
                        found[field] = date.group()
                    except ValueError:
                        pass
                continue
            words = re.findall(r"[А-ЯЁа-яё]+", decoded)
            words = [word for word in words if len(word) > 1]
            if field in ("surname", "given", "patronymic"):
                candidates = [word for word in words if len(word) >= 3 and word.upper() not in
                              {"ФАМИЛИЯ", "ИМЯ", "ОТЧЕСТВО", "ПОДПИСЬ"}]
                if candidates:
                    found[field] = max(candidates, key=len).upper()
            elif field == "issued_by" and len(words) >= 2:
                found[field] = " ".join(words).upper()
            elif field == "birthplace" and words:
                found[field] = " ".join(words).upper()
            elif field == "gender":
                if re.search(r"МУЖ", decoded.upper()):
                    found[field] = "Мужской"
                elif re.search(r"ЖЕН", decoded.upper()):
                    found[field] = "Женский"
        # A photo with margins shifts dates away from the fixed passport template.
        for field, box in {
            "issued": (0.13, 0.18, 0.55, 0.34),
            "birth": (0.51, 0.66, 0.90, 0.79),
        }.items():
            if field in found or (needed is not None and field not in needed):
                continue
            x1, y1, x2, y2 = box
            crop = im.crop((round(x1 * im.width), round(y1 * im.height),
                            round(x2 * im.width), round(y2 * im.height)))
            crop = ImageOps.autocontrast(crop.convert("L")).resize(
                (crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)
            data = io.BytesIO()
            crop.save(data, format="PNG")
            for psm in (11, 6):
                result = run_field_ocr([tesseract, "stdin", "stdout", "--tessdata-dir", str(TESSDATA),
                                         "-l", "eng", "--psm", str(psm),
                                         "-c", "tessedit_char_whitelist=0123456789."],
                                        input=data.getvalue(), stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, timeout=20, check=False)
                if result.returncode:
                    continue
                for date in re.findall(r"(?<!\d)\d{2}\.\d{2}\.\d{4}(?!\d)",
                                       result.stdout.decode("utf-8", "replace")):
                    try:
                        datetime.strptime(date, "%d.%m.%Y")
                        found[field] = date
                        break
                    except ValueError:
                        continue
                if field in found:
                    break
        if needed is not None and not ({"series", "number"} & set(needed)):
            return found
        margin = im.crop((round(0.88 * im.width), round(0.06 * im.height),
                          round(0.99 * im.width), round(0.80 * im.height))).rotate(90, expand=True)
        data = io.BytesIO()
        margin.save(data, format="PNG")
        matches: list[tuple[str, int]] = []
        for psm in (6, 7, 11):
            result = run_field_ocr([tesseract, "stdin", "stdout", "--tessdata-dir", str(TESSDATA),
                                     "-l", "eng", "--psm", str(psm),
                                     "-c", "tessedit_char_whitelist=0123456789"],
                                    input=data.getvalue(), stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=20, check=False)
            if not result.returncode:
                text = result.stdout.decode("utf-8", "replace")
                match = re.fullmatch(r"\s*(?:\d\s*){10}", text)
                if match:
                    matches.append((re.sub(r"\D", "", match.group()), psm))
        if matches:
            candidates = {value for value, _ in matches}
            number = fallback_serial if fallback_serial in candidates else max(
                candidates, key=lambda value: (sum(item == value for item, _ in matches),
                                               max(mode for item, mode in matches if item == value)))
            found["series"], found["number"] = number[:4], number[4:]
        return found


def read_russian_crop(tesseract: str, crop: Image.Image, psm: int, field: str) -> str:
    """Use the accurate local Russian model on small printed text zones."""
    model_dir = TESSDATA_BEST if (TESSDATA_BEST / "rus.traineddata").is_file() else TESSDATA
    gray = ImageOps.autocontrast(crop.convert("L"), cutoff=1)
    gray = gray.resize((gray.width * 2, gray.height * 2), Image.Resampling.LANCZOS)
    enhanced = gray.filter(ImageFilter.UnsharpMask(radius=1.1, percent=130, threshold=2))
    candidates = []
    for picture, mode in ((enhanced, psm), (gray, 7 if field in ("surname", "given", "patronymic") else psm)):
        data = io.BytesIO()
        picture.save(data, format="PNG")
        result = run_field_ocr([tesseract, "stdin", "stdout", "--tessdata-dir", str(model_dir),
                                 "--oem", "1", "-l", "rus", "--psm", str(mode), "tsv"],
                                input=data.getvalue(), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=30, check=False)
        if result.returncode:
            continue
        rows = csv.DictReader(io.StringIO(result.stdout.decode("utf-8", "replace")), delimiter="\t")
        lines: dict[tuple[str, str, str, str], list[str]] = {}
        confidence = []
        for row in rows:
            word = (row.get("text") or "").strip()
            if not word:
                continue
            try:
                score = float(row.get("conf", "-1"))
            except ValueError:
                continue
            if score < 0:
                continue
            key = (row["page_num"], row["block_num"], row["par_num"], row["line_num"])
            lines.setdefault(key, []).append(word)
            if re.search(r"[А-ЯЁа-яё]{2,}", word):
                confidence.append(score)
        decoded = "\n".join(" ".join(words) for words in lines.values())
        words = re.findall(r"[А-ЯЁа-яё]{2,}", decoded)
        quality = (sum(confidence) / len(confidence) if confidence else 0) + min(len(words), 5) * 2
        candidates.append((quality, decoded))
        if quality >= 82:
            break
    return max(candidates, default=(0, ""), key=lambda item: item[0])[1]


def read_precise_layout_fields(tesseract: str, image: bytes, needed=None) -> dict[str, str]:
    """Read narrow passport lines, suppressing blue security printing where useful."""
    zones = {
        "issued_by": [(.25, .073, .90, .185, 6), (.25, .08, .93, .21, 6)],
        "issued": [(.16, .185, .49, .245, 7), (.13, .18, .55, .34, 6)],
        "surname": [(.46, .54, .84, .575, 7), (.40, .57, .91, .61, 7)],
        "given": [(.44, .615, .84, .655, 7), (.40, .64, .91, .68, 7)],
        "patronymic": [(.43, .657, .84, .695, 7), (.39, .68, .92, .715, 7)],
        "gender": [(.35, .70, .51, .74, 7), (.34, .70, .58, .76, 7)],
        "birth": [(.55, .695, .85, .745, 7), (.51, .70, .90, .78, 6)],
        "birthplace": [(.42, .738, .85, .779, 7), (.38, .755, .93, .82, 6)],
    }
    with Image.open(io.BytesIO(image)) as opened:
        im = ImageOps.exif_transpose(opened).convert("RGB")
        # Passport data pages are a portrait spread in the supported Russian template.
        # Correct camera perspective before applying normalized zone coordinates.
        im = straighten_document(im)
        if im.width > im.height:
            im = im.rotate(90, expand=True)
        if not .60 <= im.width / im.height <= .90:
            return {}
        pixels = np.asarray(im)
    found = {}
    for field_index, (field, boxes) in enumerate(zones.items()):
        if needed is not None and field not in needed: continue
        report = getattr(OCR_CONTEXT, 'field_progress', None)
        if report:
            labels = {'issued_by':'Кем выдан', 'issued':'Дата выдачи', 'surname':'Фамилия',
                      'given':'Имя', 'patronymic':'Отчество', 'gender':'Пол',
                      'birth':'Дата рождения', 'birthplace':'Место рождения'}
            report(45 + field_index, 'Чтение поля: ' + labels[field])
        if field == "issued_by":
            issuer = read_issuer_lines(tesseract, pixels)
            if issuer:
                found[field] = issuer
                continue
        if field == "birthplace":
            place = read_birthplace_lines(tesseract, pixels)
            if place:
                found[field] = place
                continue
        choices: list[tuple[float, str]] = []
        numeric = field in ("issued", "birth")
        for x1, y1, x2, y2, psm in boxes:
            crop = pixels[round(y1 * pixels.shape[0]):round(y2 * pixels.shape[0]),
                          round(x1 * pixels.shape[1]):round(x2 * pixels.shape[1])]
            if crop.size == 0:
                continue
            gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
            channels = (("gray", gray), ("red", crop[:, :, 0])) if field == "issued_by" else (
                ("red", crop[:, :, 0]), ("gray", gray))
            for _, channel in channels:
                factor = min(3.0, max(1.0, 2000 / channel.shape[1]))
                enlarged = cv2.resize(channel, None, fx=factor, fy=factor,
                                      interpolation=cv2.INTER_CUBIC)
                encoded = cv2.imencode(".png", enlarged)[1].tobytes()
                lang = "eng" if numeric else "rus"
                model = TESSDATA if numeric else (
                    TESSDATA_BEST if (TESSDATA_BEST / "rus.traineddata").is_file() else TESSDATA)
                command = [tesseract, "stdin", "stdout", "--tessdata-dir", str(model),
                           "--oem", "1", "-l", lang, "--psm", str(psm)]
                if numeric:
                    command += ["-c", "tessedit_char_whitelist=0123456789."]
                result = run_field_ocr(command + ["tsv"], input=encoded,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        timeout=30, check=False)
                if result.returncode:
                    continue
                words = []
                confidence = []
                for row in csv.DictReader(io.StringIO(result.stdout.decode("utf-8", "replace")),
                                          delimiter="\t"):
                    word = (row.get("text") or "").strip()
                    if not word:
                        continue
                    words.append(word)
                    try:
                        score = float(row.get("conf", "-1"))
                        if score >= 0:
                            confidence.append(score)
                    except ValueError:
                        pass
                decoded = " ".join(words).upper()
                average = sum(confidence) / len(confidence) if confidence else 0
                value = ""
                quality = 0.0
                if numeric:
                    match = re.search(r"(?<!\d)\d{2}\.\d{2}\.\d{4}(?!\d)", decoded)
                    if match:
                        try:
                            datetime.strptime(match.group(), "%d.%m.%Y")
                            value, quality = match.group(), 100 + average
                        except ValueError:
                            pass
                elif field == "gender":
                    male = bool(re.search(r"МУЖ", decoded))
                    female = bool(re.search(r"ЖЕН", decoded))
                    if male != female:
                        value, quality = ("Мужской" if male else "Женский"), 100 + average
                elif field in ("surname", "given", "patronymic"):
                    candidates = [word for word in re.findall(r"[А-ЯЁ-]{3,25}", decoded)
                                  if word not in {"ФАМИЛИЯ", "ИМЯ", "ОТЧЕСТВО", "ПОДПИСЬ"}]
                    if candidates:
                        value = max(candidates, key=len)
                        quality = average + len(value) * 2
                elif field == "issued_by":
                    value = " ".join(re.findall(r"[А-ЯЁ-]{2,}", decoded))
                    if plausible_field(field, value):
                        hits = len(re.findall(r"ОТДЕЛ|УФМС|МВД|МИГРАЦ|РОССИИ|ПОЛИЦ|ОБЛАСТ|ОКРУГ|РАЙОН", value))
                        quality = average + min(hits, 5) * 25
                    else:
                        value = ""
                elif field == "birthplace":
                    value = " ".join(re.findall(r"[А-ЯЁ-]+", decoded))
                    value = re.sub(r"^МЕСТО РОЖДЕНИЯ\s+", "", value)
                    if plausible_field(field, value):
                        quality = average + 100
                    else:
                        value = ""
                if value:
                    choices.append((quality, value))
                    if (numeric or field == "gender" or quality >= 160 or
                            (field == "birthplace" and average >= 70) or
                            (field in ("surname", "given", "patronymic") and average >= 80)):
                        break
            if choices and (numeric or field == "gender" or choices[-1][0] >= 160 or
                            (field == "birthplace" and choices[-1][0] >= 170) or
                            (field in ("surname", "given", "patronymic") and choices[-1][0] >= 90)):
                break
        if choices:
            quality, value = max(choices, key=lambda item: item[0])
            found[field] = value
            if field in {'surname', 'given', 'patronymic'}:
                if not hasattr(OCR_CONTEXT, 'field_confidence'): OCR_CONTEXT.field_confidence = {}
                OCR_CONTEXT.field_confidence[field] = quality - len(value) * 2
    return found


def read_issuer_lines(tesseract: str, pixels: np.ndarray) -> str:
    """Read the issuing authority line by line, avoiding the stamp and date row."""
    height, width = pixels.shape[:2]
    model = TESSDATA_BEST if (TESSDATA_BEST / "rus.traineddata").is_file() else TESSDATA
    rows = ((.32, .070, .78, .105), (.28, .108, .82, .140), (.18, .140, .90, .176))
    best: tuple[float, str] = (0, "")
    for shift in (0, .025, .050):
        parts = []
        total = 0.0
        for line_index, (x1, y1, x2, y2) in enumerate(rows):
            crop = pixels[int((y1 + shift) * height):int((y2 + shift) * height),
                          int(x1 * width):int(x2 * width)]
            if crop.size == 0:
                continue
            candidates: list[tuple[float, str]] = []
            for channel in (cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), crop[:, :, 0]):
                factor = min(3.0, max(1.0, 2000 / channel.shape[1]))
                enlarged = cv2.resize(channel, None, fx=factor, fy=factor,
                                      interpolation=cv2.INTER_CUBIC)
                encoded = cv2.imencode(".png", enlarged)[1].tobytes()
                result = run_field_ocr([tesseract, "stdin", "stdout", "--tessdata-dir",
                                         str(model), "--oem", "1", "-l", "rus", "--psm", "7", "tsv"],
                                        input=encoded, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, timeout=30, check=False)
                if result.returncode:
                    continue
                words = []
                confidence = []
                for row in csv.DictReader(io.StringIO(result.stdout.decode("utf-8", "replace")),
                                          delimiter="\t"):
                    word = (row.get("text") or "").strip()
                    if not word:
                        continue
                    words.append(word)
                    try:
                        score = float(row.get("conf", "-1"))
                        if score >= 0:
                            confidence.append(score)
                    except ValueError:
                        pass
                line = " ".join(re.findall(r"[А-ЯЁ-]+", " ".join(words).upper()))
                line = re.sub(r"^ООТДЕЛ", "ОТДЕЛ", line)
                keyword = (
                    r"ОТДЕЛ|УФМС|МВД|УПРАВЛЕНИЕ|ПОЛИЦ" if line_index == 0 else
                    r"ОБЛАСТ|КРАЙ|РЕСПУБЛИК|РОССИИ" if line_index == 1 else
                    r"ОКРУГ|РАЙОН|ГОР|ГОРОД|Р-Н"
                )
                if re.search(keyword, line):
                    average = sum(confidence) / len(confidence) if confidence else 0
                    candidates.append((average + 25 * len(re.findall(keyword, line)), line))
            if candidates:
                score, line = max(candidates, key=lambda item: item[0])
                parts.append(line)
                total += score
        phrase = " ".join(parts)
        if len(parts) >= 2 and plausible_field("issued_by", phrase) and total > best[0]:
            best = (total, phrase)
        if len(parts) == 3 and total >= 300:
            break
    return best[1]


def read_birthplace_lines(tesseract: str, pixels: np.ndarray) -> str:
    """Read a settlement and an optional region from separate printed lines."""
    height, width = pixels.shape[:2]
    model = TESSDATA
    best: tuple[float, str] = (0, "")
    for shift in (0, .025):
        parts = []
        total = 0.0
        for index, (x1, y1, x2, y2) in enumerate((
                (.42, .720, .82, .760), (.42, .750, .82, .790))):
            crop = pixels[int((y1 + shift) * height):int((y2 + shift) * height),
                          int(x1 * width):int(x2 * width)]
            if crop.size == 0:
                continue
            options = []
            for channel in (crop[:, :, 0], cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)):
                factor = min(3.0, max(1.0, 2000 / channel.shape[1]))
                enlarged = cv2.resize(channel, None, fx=factor, fy=factor,
                                      interpolation=cv2.INTER_CUBIC)
                encoded = cv2.imencode(".png", enlarged)[1].tobytes()
                result = run_field_ocr([tesseract, "stdin", "stdout", "--tessdata-dir",
                                         str(model), "--oem", "1", "-l", "rus", "--psm", "7", "tsv"],
                                        input=encoded, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, timeout=30, check=False)
                if result.returncode:
                    continue
                words = []
                confidence = []
                for row in csv.DictReader(io.StringIO(result.stdout.decode("utf-8", "replace")),
                                          delimiter="\t"):
                    word = (row.get("text") or "").strip()
                    if word:
                        words.append(word)
                        try:
                            score = float(row.get("conf", "-1"))
                            if score >= 0:
                                confidence.append(score)
                        except ValueError:
                            pass
                line = " ".join(re.findall(r"[А-ЯЁ-]+", " ".join(words).upper()))
                if index == 0:
                    start = re.search(
                        r"(?:^| )(?:ГОР|ГОРОД|Г|ДЕР|ДЕРЕВНЯ|СЕЛО|С|ПГТ|ПОС|ПОСЕЛОК|ХУТ|СТАНИЦА|АУЛ) [А-ЯЁ]", line)
                    if start:
                        line = line[start.start():].strip()
                    if not plausible_field("birthplace", line):
                        continue
                elif not re.search(
                        r"[А-ЯЁ-]+(?:СКОЙ|СКАЯ|СКОГО) (?:ОБЛАСТИ|ОБЛ|КРАЯ|КРАЙ)$", line):
                    continue
                average = sum(confidence) / len(confidence) if confidence else 0
                options.append((average + (100 if index == 0 else 60), line))
                break
            if options:
                score, line = max(options, key=lambda item: item[0])
                parts.append(line)
                total += score
            elif index == 0:
                break
        phrase = " ".join(parts)
        if parts and plausible_field("birthplace", phrase):
            score = total + (100 if len(parts) == 2 else 0)
            if score > best[0]:
                best = (score, phrase)
        if len(parts) == 2 and best[0] >= 300:
            break
    return best[1]


def straighten_document(image: Image.Image) -> Image.Image:
    """Crop and rectify a visible passport page when its outline is clear."""
    rgb = np.asarray(image.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    mask = (gray < 245).astype(np.uint8) * 255
    kernel_size = max(5, round(min(gray.shape) * 0.016) | 1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                            np.ones((kernel_size, kernel_size), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return image
    contour = max(contours, key=cv2.contourArea)
    area_ratio = cv2.contourArea(contour) / (gray.shape[0] * gray.shape[1])
    if not 0.35 < area_ratio < 0.97:
        return image
    points = cv2.boxPoints(cv2.minAreaRect(contour)).astype(np.float32)
    sums = points.sum(axis=1)
    diffs = points[:, 0] - points[:, 1]
    tl, tr, br, bl = points[np.argmin(sums)], points[np.argmax(diffs)], points[np.argmax(sums)], points[np.argmin(diffs)]
    width = round(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl)))
    height = round(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr)))
    if width < 200 or height < 200:
        return image
    target = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl]), target)
    corrected = cv2.warpPerspective(rgb, matrix, (width, height), borderValue=(255, 255, 255))
    return Image.fromarray(corrected)


def image_variants(image: bytes) -> list[bytes]:
    with Image.open(io.BytesIO(image)) as opened:
        original = ImageOps.exif_transpose(opened).convert("RGB")
        corrected = straighten_document(original)
        variants = []
        for source, angles in ((original, (0, 180)), (corrected, (0, 90, 180, 270))):
            base = source.convert("L")
            if max(base.size) > 2400:
                base.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
            if max(base.size) < 1400:
                factor = 1400 / max(base.size)
                base = base.resize((round(base.width * factor), round(base.height * factor)), Image.Resampling.LANCZOS)
            base = ImageOps.autocontrast(base, cutoff=1).filter(
                ImageFilter.UnsharpMask(radius=1.2, percent=130, threshold=3))
            for angle in angles:
                out = io.BytesIO()
                base.rotate(angle, expand=True).save(out, format="PNG")
                variants.append(out.getvalue())
        return variants


def ocr_variant(tesseract: str, image: bytes, psm: int = 11) -> tuple[str, float]:
    result = subprocess.run([tesseract, "stdin", "stdout", "--tessdata-dir", str(TESSDATA),
                             "-l", "rus+eng", "--psm", str(psm), "tsv"],
                            input=image, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=45, check=False)
    if result.returncode:
        raise RuntimeError("Tesseract не смог прочитать изображение")
    rows = csv.DictReader(io.StringIO(result.stdout.decode("utf-8", "replace")), delimiter="\t")
    lines: dict[tuple[str, str, str, str], list[str]] = {}
    scores = []
    for row in rows:
        word = row.get("text", "").strip()
        if not word:
            continue
        try:
            confidence = float(row.get("conf", "-1"))
        except ValueError:
            continue
        if confidence < 0:
            continue
        key = (row["page_num"], row["block_num"], row["par_num"], row["line_num"])
        lines.setdefault(key, []).append(word)
        if len(word) > 1:
            scores.append(confidence)
    text = "\n".join(" ".join(words) for words in lines.values())
    return text, (sum(scores) / len(scores)) if scores else 0.0


def recognize(tesseract: str, image: bytes, progress=None, fast=False) -> tuple[str, bytes]:
    candidates = []
    variants = image_variants(image)
    if fast: variants = variants[:1]
    for index, variant in enumerate(variants):
        if progress: progress(10 + round(30 * index / len(variants)), "Выбор ориентации и чтение текста")
        text, confidence = ocr_variant(tesseract, variant)
        signal = min(len(re.findall(r"[А-Яа-яЁёA-Za-z0-9]{3,}", text)), 60)
        passport_terms = len(re.findall(r"РОССИЙСК|ФАМИЛ|ОТЧЕСТВ|ВЫДАН|BIRTH|PASSPORT", text.upper()))
        dates = len(re.findall(r"\d{2}[.\-/]\d{2}[.\-/]\d{4}", text))
        candidates.append((confidence + signal * 0.45 + min(passport_terms, 5) * 5 + min(dates, 2) * 3, text, variant))
    _, best_text, best_image = max(candidates, key=lambda item: item[0])
    block_text, block_confidence = ("", 0) if fast else ocr_variant(tesseract, best_image, psm=6)
    if block_confidence > 0 and len(block_text.strip()) > len(best_text.strip()) * 1.2:
        best_text = block_text
    if not re.search(r"(?<!\d)\d{2}\s?\d{2}\s?\d{6}(?!\d)", best_text):
        for _, other_text, _ in sorted(candidates, reverse=True, key=lambda item: item[0]):
            m = re.search(r"(?<!\d)\d{2}\s?\d{2}\s?\d{6}(?!\d)", other_text)
            if m:
                best_text += "\n" + m.group(0)
                break
    return best_text, best_image


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalPassportOCR"

    def log_message(self, *_args) -> None:
        pass  # Prevent request details, including uploaded filenames, from entering logs.

    def send_bytes(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/":
            self.send_bytes(200, PAGE.encode(), "text/html; charset=utf-8")
            return
        self.send_bytes(404, b"Not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:
        self.streaming = False
        if self.path not in ("/ocr", "/ocr?progress=1"):
            self.reply(404, {"error": "Страница не найдена"})
            return
        origin = self.headers.get("Origin", "")
        if origin and origin != f"http://127.0.0.1:{self.server.server_port}" and not origin.startswith("chrome-extension://"):
            self.reply(403, {"error": "Запрос разрешён только локальной форме и расширению"})
            return
        if not OCR_SLOT.acquire(blocking=False):
            self.reply(429, {"error": "OCR уже распознаёт документ. Дождитесь завершения и повторите запрос."})
            return
        request_started = time.monotonic()
        completed = False
        diagnostics.record("ocr_start")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_UPLOAD + 65536:
                self.reply(413, {"error": "Файл пустой или превышает ограничение 15 МБ"})
                return
            content_type = self.headers.get("Content-Type", "")
            if not content_type.lower().startswith("multipart/form-data"):
                self.reply(400, {"error": "Выберите файл изображения"})
                return
            raw = self.rfile.read(length)
            envelope = (f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n").encode() + raw
            message = BytesParser(policy=policy.default).parsebytes(envelope)
            upload = next((p for p in message.iter_parts() if p.get_param("name", header="content-disposition") == "image"), None)
            if upload is None:
                self.reply(400, {"error": "Выберите файл изображения"})
                return
            image = upload.get_payload(decode=True) or b""
            mime = upload.get_content_type()
            if not image or len(image) > MAX_UPLOAD:
                self.reply(413, {"error": "Файл пустой или превышает ограничение 15 МБ"})
                return
            if mime not in ALLOWED or not image_signature_ok(mime, image):
                self.reply(415, {"error": "Поддерживаются только JPG, PNG, TIFF, HEIC и BMP"})
                return
            bundled_tesseract = ROOT / "tesseract" / "tesseract.exe"
            tesseract = str(bundled_tesseract) if bundled_tesseract.is_file() else shutil.which("tesseract")
            if not tesseract:
                self.reply(503, {"error": "Установите Tesseract OCR, затем перезапустите приложение."})
                return
            if not (TESSDATA / "rus.traineddata").exists() or not (TESSDATA / "eng.traineddata").exists():
                self.reply(503, {"error": "Не найдены локальные языковые модели Russian и English."})
                return
            if self.path.endswith('?progress=1'):
                self.send_response(200)
                self.send_header('Content-Type', 'application/x-ndjson; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.streaming = True
            OCR_CONTEXT.partial = False
            OCR_CONTEXT.field_deadline = None
            OCR_CONTEXT.field_progress = self.progress
            self.progress(10, 'Фото загружено, подготовка изображения')
            self.progress(12, 'Проверка MRZ перед чтением полей')
            stage_started = time.monotonic()
            mrz_fields = read_mrz(tesseract, image, TESSDATA)
            diagnostics.record("mrz_first", duration_ms=round((time.monotonic() - stage_started) * 1000))
            stage_started = time.monotonic()
            text, upright_image = recognize(tesseract, image, self.progress, fast=bool(mrz_fields))
            diagnostics.record("orientation", duration_ms=round((time.monotonic() - stage_started) * 1000))
            if not mrz_fields:
                self.progress(40, 'Проверка MRZ на выровненном снимке')
                stage_started = time.monotonic()
                mrz_fields = read_mrz(tesseract, upright_image, TESSDATA)
                diagnostics.record("mrz_retry", duration_ms=round((time.monotonic() - stage_started) * 1000))
            OCR_CONTEXT.field_deadline = time.monotonic() + 180
            stage_started = time.monotonic()
            fields = extract_fields(text, tesseract, upright_image, image, self.progress, verified=mrz_fields)
            diagnostics.record("fields", duration_ms=round((time.monotonic() - stage_started) * 1000))
            OCR_CONTEXT.field_deadline = None
            self.progress(85, 'Проверка распознанных значений')
            alternatives = {}
            for key, value in mrz_fields.items():
                if fields.get(key) and fields[key] != value:
                    alternatives[key] = fields[key]
                fields[key] = value
            self.progress(95, "Дополнительная проверка фамилии")
            if PADDLE_MODEL.is_file():
                stage_started = time.monotonic()
                fields["surname"], alternate = paddle_surname(image, fields["surname"])
                diagnostics.record("surname", duration_ms=round((time.monotonic() - stage_started) * 1000))
                if alternate:
                    alternatives["surname"] = alternate
            normalize_passport_number(fields)
            engine = "Tesseract rus+eng + PaddleOCR v5 (локально)" if PADDLE_MODEL.is_file() else "Tesseract rus+eng (локально)"
            self.reply(200, {"text": text, "engine": engine,
                             "fields": fields, "alternatives": alternatives, "mrz_verified": bool(mrz_fields), "warning": "Часть полей не успела распознаться. Проверьте незаполненные поля вручную." if OCR_CONTEXT.partial else ""})
            completed = True
        except subprocess.TimeoutExpired:
            diagnostics.record("ocr_error_timeout")
            self.reply(500, {"error": "Распознавание превысило время ожидания. Попробуйте снимок меньшего размера."})
        except (ValueError, TimeoutError, RuntimeError, json.JSONDecodeError):
            diagnostics.record("ocr_error_processing")
            self.reply(500, {"error": "OCR не завершился. Проверьте формат изображения и попробуйте ещё раз."})
        except Exception:
            diagnostics.record("ocr_error_other")
            self.reply(500, {"error": "Не удалось обработать изображение."})
        finally:
            diagnostics.record("ocr_finish", duration_ms=round((time.monotonic() - request_started) * 1000), success=completed)
            OCR_SLOT.release()

    def progress(self, value: int, stage: str) -> None:
        value = max(value, getattr(self, 'last_progress', 0))
        self.last_progress = value
        if getattr(self, 'streaming', False):
            self.wfile.write((json.dumps({'progress': value, 'stage': stage}, ensure_ascii=False) + '\n').encode())
            self.wfile.flush()

    def reply(self, status: int, obj: dict) -> None:
        if getattr(self, 'streaming', False):
            event = {'progress': 100, 'result': obj} if status == 200 else {'error': obj.get('error', 'Ошибка OCR')}
            self.wfile.write((json.dumps(event, ensure_ascii=False) + '\n').encode())
            self.wfile.flush()
            self.close_connection = True
            return
        self.send_bytes(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")


def image_signature_ok(mime: str, data: bytes) -> bool:
    signatures = {
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/tiff": data.startswith((b"II*\x00", b"MM\x00*")),
        "image/bmp": data.startswith(b"BM"),
        "image/heic": len(data) > 12 and data[4:8] == b"ftyp",
        "image/heif": len(data) > 12 and data[4:8] == b"ftyp",
    }
    return signatures.get(mime, False)


if __name__ == "__main__":
    port = int(os.environ.get("OCR_PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    diagnostics.start()
    print(f"Local OCR ready: http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        diagnostics.stop()
