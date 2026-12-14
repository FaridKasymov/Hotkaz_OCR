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

let previewImage = '';
const photoPanel = document.getElementById('photo-panel');
const passportPhoto = document.getElementById('passport-photo');
function showPhoto(data) {
  previewImage = data || '';
  passportPhoto.style.backgroundImage = data ? `url("${data}")` : '';
  photoPanel.classList.toggle('hidden', !data);
}
passportPhoto.addEventListener('mousemove', event => {
  const box = passportPhoto.getBoundingClientRect();
  passportPhoto.style.backgroundPosition = `${100*(event.clientX-box.left)/box.width}% ${100*(event.clientY-box.top)/box.height}%`;
});
passportPhoto.addEventListener('mouseleave', () => passportPhoto.style.backgroundPosition = 'center');
async function previewFile(file) {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, 1500/Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(bitmap.width*scale); canvas.height = Math.round(bitmap.height*scale);
  canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height); bitmap.close();
  const data = canvas.toDataURL('image/jpeg', .88);
  showPhoto(data);
  await chrome.storage.session.set({ocrPreview:data});
}
chrome.storage.session.get('ocrPreview').then(saved => showPhoto(saved.ocrPreview));
const OCR_URL = "http://127.0.0.1:8765/ocr";
const labels = [
  ["surname", "Фамилия"], ["given", "Имя"], ["patronymic", "Отчество"],
  ["birth", "Дата рождения"], ["gender", "Пол"], ["country", "Государство"], ["birthplace", "Место рождения"],
  ["series", "Серия"], ["number", "Номер"], ["issued_by", "Кем выдан — код подразделения"],
  ["issued", "Дата выдачи"], ["department", "Код подразделения"]
];
let fields = null;
let alternatives = {};
const status = document.getElementById("status");
const recognizeButton = document.getElementById("recognize");
const fillButton = document.getElementById("fill");
const photoInput = document.getElementById("photo");
const newDocumentButton = document.getElementById("new-document");
let storageWork = Promise.resolve();

function storeFields(value) {
  const snapshot = value ? { ...value } : null;
  const alternateSnapshot = { ...alternatives };
  storageWork = storageWork.then(() => snapshot
    ? chrome.storage.session.set({ ocrFields: snapshot, ocrAlternatives: alternateSnapshot })
    : chrome.storage.session.remove(["ocrFields", "ocrAlternatives"]));
  return storageWork;
}

function clearDocument() {
  fields = null;
  alternatives = {};
  showPhoto('');
  void chrome.storage.session.remove('ocrPreview');
  void storeFields(null);
  photoInput.value = "";
  document.getElementById("fields").replaceChildren();
  document.getElementById("result").classList.add("hidden");
}

chrome.storage.session.get(["ocrFields", "ocrAlternatives"]).then(saved => {
  if (saved.ocrFields && !fields && !photoInput.files.length) {
    fields = saved.ocrFields;
    alternatives = saved.ocrAlternatives || {};
    renderFields();
    status.textContent = "Восстановлен предыдущий результат. Сверьте поля перед использованием.";
  }
});

function renderFields() {
  const list = document.getElementById("fields");
  list.replaceChildren();
  for (const [key, label] of labels) {
    const wrapper = document.createElement("div");
    wrapper.className = "field";
    const caption = document.createElement("label");
    caption.textContent = label;
    caption.htmlFor = `field-${key}`;
    const row = document.createElement("div");
    if (key === 'gender') {
      caption.removeAttribute('for'); caption.id = 'gender-caption';
      const group = document.createElement('div'); group.className = 'gender-selector';
      group.setAttribute('role', 'radiogroup'); group.setAttribute('aria-labelledby', caption.id);
      const normalized = String(fields.gender || '').toLowerCase().replace(/[^а-яa-z]/g, '');
      const selected = /^(м|муж|мужской|m)$/.test(normalized) ? 'Мужской'
        : /^(ж|жен|женский|f)$/.test(normalized) ? 'Женский' : '';
      fields.gender = selected;
      for (const value of ['Мужской','Женский']) {
        const option = document.createElement('label'); option.className = 'gender-option';
        const radio = document.createElement('input'); radio.type='radio'; radio.name='ocr-gender';
        radio.value=value; radio.checked=selected===value;
        radio.addEventListener('change',()=>{ if(radio.checked){fields.gender=value;void storeFields(fields);} });
        const text=document.createElement('span');text.textContent=value;
        option.append(radio,text);group.append(option);
      }
      wrapper.append(caption,group);list.append(wrapper);continue;
    }
    const input = document.createElement("input");
    input.id = `field-${key}`;
    input.value = key === "country" ? "РОССИЙСКАЯ ФЕДЕРАЦИЯ" : fields[key] || "";
    if (key === "country") input.readOnly = true;
    input.autocomplete = "off";
    input.addEventListener("input", () => {
      fields[key] = input.value;
      void storeFields(fields);
    });
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "copy";
    copy.textContent = "Копировать";
    copy.setAttribute("aria-label", `Копировать: ${label}`);
    copy.addEventListener("click", async () => {
      if (input.value) {
        await navigator.clipboard.writeText(input.value);
        status.textContent = `Скопировано поле «${label}».`;
      }
    });
    row.append(input, copy);
    wrapper.append(caption, row);
    if (alternatives[key] && alternatives[key] !== input.value) {
      const alternate = document.createElement("button");
      alternate.type = "button";
      alternate.className = "copy";
      alternate.textContent = `Другой вариант OCR: ${alternatives[key]}`;
      alternate.addEventListener("click", () => {
        const old = fields[key] || "";
        fields[key] = alternatives[key];
        alternatives[key] = old;
        void storeFields(fields);
        renderFields();
      });
      wrapper.append(alternate);
    }
    list.append(wrapper);
  }
  document.getElementById("result").classList.remove("hidden");
}

newDocumentButton.addEventListener("click", () => {
  clearDocument();
  status.textContent = "Предыдущий результат удалён. Выберите другое фото.";
  photoInput.click();
});

photoInput.addEventListener("change", async () => {
  if (!photoInput.files.length) return;
  showPhoto('');
  await chrome.storage.session.remove('ocrPreview');
  try { await previewFile(photoInput.files[0]); } catch (_) {
    status.textContent = 'Предпросмотр недоступен для этого формата. Используйте JPG или PNG.';
  }
  fields = null;
  alternatives = {};
  await storeFields(null);
  document.getElementById("result").classList.add("hidden");
  status.textContent = "Фото выбрано. Нажмите «Распознать локально».";
});

recognizeButton.addEventListener("click", async () => {
  const file = photoInput.files[0];
  if (!file) { status.textContent = "Сначала выберите фотографию паспорта."; return; }
  if (file.size > 15 * 1024 * 1024) { status.textContent = "Файл больше 15 МБ."; return; }
  showOcrProgress(0, 'Загрузка фото');
  document.getElementById('ocr-progress').classList.remove('hidden');
  recognizeButton.disabled = true;
  newDocumentButton.disabled = true;
  photoInput.disabled = true;
  document.getElementById("result").classList.add("hidden");
  fields = null;
  alternatives = {};
  await storeFields(null);
  status.textContent = "Распознаю на этом компьютере…";
  try {
    const body = new FormData();
    body.append("image", file, file.name);
    const response = await fetch(OCR_URL + '?progress=1', { method: "POST", body, cache: "no-store" });
    const result = await readOcrResponse(response, showOcrProgress);
    if (!response.ok) throw new Error(result.error || "OCR не завершился.");
    fields = result.fields;
    fields.issued_by = fields.department || "";
    alternatives = result.alternatives || {};
    await storeFields(fields);
    renderFields();
    const found = Object.values(fields || {}).filter(Boolean).length;
    status.textContent = found
      ? `Распознано полей: ${found}. Сверьте и исправьте результат перед заполнением анкеты.`
      : "Поля не распознаны. Сделайте фото разворота целиком, без бликов, с чётким текстом.";
  } catch (error) {
    status.textContent = error instanceof TypeError
      ? "Нет связи с локальным OCR на этом компьютере. Запустите программу и повторите."
      : String(error.message || "OCR не завершился.");
  } finally {
    document.getElementById('ocr-progress').classList.add('hidden');
    recognizeButton.disabled = false;
    newDocumentButton.disabled = false;
    photoInput.disabled = false;
  }
});

fillButton.addEventListener("click", async () => {
  if (!fields) return;
  fillButton.disabled = true;
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const isSkalaRG = /^https:\/\/new\.skalaepgu\.ru\/People\/NewPerson(?:$|[?#])/i.test(tab?.url || "");
    if (!tab?.id || !isSkalaRG) {
      status.textContent = "Откройте страницу постановки на учёт в СКАЛА и снова нажмите кнопку.";
      return;
    }
    const [execution] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, world: "MAIN", func: fillVisibleForm, args: [fields]
    });
    const result = execution?.result;
    if (!result?.skalaRG) {
      status.textContent = "Структура анкеты СКАЛА не совпала с известной. Автозаполнение остановлено; используйте кнопки «Копировать».";
    } else {
      const missing = [...new Set(result.unmatched || [])].map(key =>
        labels.find(item => item[0] === key)?.[1] || key).join(", ");
      status.textContent = `Заполнено полей: ${result.filled}. ${missing ? `Проверьте вручную: ${missing}. ` : ""}Сверьте все значения с паспортом.`;
    }
  } catch (_error) {
    status.textContent = "Не удалось заполнить вкладку. Проверьте, открыта ли анкета СКАЛА.";
  } finally {
    fillButton.disabled = false;
  }
});

async function fillVisibleForm(values) {
  const clean = (text) => String(text || "").toLowerCase().replace(/ё/g, "е").replace(/[^а-яa-z0-9 ]/g, " ").replace(/\s+/g, " ").trim();
  const similarity = (left, right) => {
    if (left === right) return 1;
    if (!left || !right) return 0;
    let previous = Array.from({ length: right.length + 1 }, (_, index) => index);
    for (let i = 1; i <= left.length; i++) {
      const current = [i];
      for (let j = 1; j <= right.length; j++) {
        current[j] = Math.min(
          current[j - 1] + 1,
          previous[j] + 1,
          previous[j - 1] + (left[i - 1] === right[j - 1] ? 0 : 1)
        );
      }
      previous = current;
    }
    return 1 - previous[right.length] / Math.max(left.length, right.length);
  };
  // The saved Russian-citizen SKALA form has stable RG_ controls and Kendo widgets.
  // Use only those controls here, so a representative's similar fields stay untouched.
  if (document.querySelector("#edit-person-container #RG_surname") &&
      document.querySelector("#edit-person-container #RG_name")) {
    const outcome = { filled: 0, unmatched: [], skalaRG: true };
    const container = document.getElementById('edit-person-container');
    const lookup = id => {
      const el = document.getElementById(id);
      return el && container.contains(el) ? el : null;
    };
    const widgetFor = (id, name) => {
      try { return window.jQuery?.(`#${id}`).data(name); } catch (_) { return null; }
    };
    const control = id => {
      const el = lookup(id);
      return el && !el.disabled && !el.matches(':disabled') && !el.readOnly && el.getClientRects().length ? el : null;
    };
    const notify = el => {
      el.dispatchEvent(new Event('input', {bubbles:true}));
      el.dispatchEvent(new Event('change', {bubbles:true}));
      el.dispatchEvent(new Event('blur', {bubbles:true}));
    };
    const setText = (id, value, key) => {
      const el = control(id);
      if (!value || !el || String(el.value || '').trim()) {
        if (value) outcome.unmatched.push(key);
        return false;
      }
      const widget = widgetFor(id, 'kendoTextBox');
      if (typeof widget?.value === 'function') {
        widget.value(value);
        widget.trigger?.('change');
      } else {
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
        if (setter) setter.call(el, value); else el.value = value;
      }
      notify(el);
      if (String(el.value || '').trim()) { outcome.filled++; return true; }
      outcome.unmatched.push(key);
      return false;
    };
    const setDate = (id, value, key) => {
      if (!value) return;
      const el = lookup(id);
      const match = /^(\d{1,2})[.\/\-](\d{1,2})[.\/\-](\d{4})$/.exec(String(value).trim());
      const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value).trim());
      const parts = match ? [Number(match[3]), Number(match[2]), Number(match[1])]
        : iso ? [Number(iso[1]), Number(iso[2]), Number(iso[3])] : null;
      const picker = widgetFor(id, 'kendoDatePicker');
      // Empty Kendo masks may contain punctuation, underscores or format letters.
      const existing = /[1-9]/.test(String(el?.value || ''));
      if (!el || el.disabled || existing || !parts || picker?.options?.enable === false ||
          picker?.options?.readonly === true || (!picker && el.readOnly)) {
        outcome.unmatched.push(key); return;
      }
      const [year, month, day] = parts;
      const date = new Date(year, month - 1, day);
      if (year < 1900 || date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) {
        outcome.unmatched.push(key); return;
      }
      if (typeof picker?.value === 'function') {
        picker.value(date);
        picker.trigger?.('change');
      } else {
        const text = el.type === 'date' ? `${year}-${String(month).padStart(2,'0')}-${String(day).padStart(2,'0')}`
          : `${String(day).padStart(2,'0')}.${String(month).padStart(2,'0')}.${year}`;
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
        if (setter) setter.call(el, text); else el.value = text;
      }
      notify(el);
      if (/[1-9]/.test(el.value || '')) outcome.filled++;
      else outcome.unmatched.push(key);
    };
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    const countryName = 'РОССИЙСКАЯ ФЕДЕРАЦИЯ';
    const countryWidget = widgetFor('RG_birth_country', 'kendoComboBox');
    if (countryWidget) {
      try {
        const ds = countryWidget.dataSource;
        let countries = Array.from(ds?.view?.() || []);
        if (!countries.some(item => clean(item.text) === clean(countryName)) && typeof ds?.fetch === 'function') {
          await Promise.race([Promise.resolve(ds.fetch()), delay(4000).then(()=>{throw new Error('country timeout');})]);
          countries = Array.from(ds.view?.() || []);
        }
        const country = countries.find(item => clean(item.text) === clean(countryName))
          || countries.find(item => clean(item.text) === 'россия');
        if (country && country.value !== undefined) {
          countryWidget.value(country.value);
          countryWidget.trigger?.('change');
          const el = lookup('RG_birth_country'); if(el) notify(el);
          outcome.filled++;
          await delay(120);
        } else outcome.unmatched.push('country');
      } catch (_) { outcome.unmatched.push('country'); }
    } else {
      const el = control('RG_birth_country_input') || control('RG_birth_country');
      if (el && (!el.value || clean(el.value) === 'россия')) {
        el.value=countryName;notify(el);outcome.filled++;
      } else if (!el || clean(el.value)!==clean(countryName)) outcome.unmatched.push('country');
    }
    setText("RG_surname", values.surname, "surname");
    setText("RG_name", values.given, "given");
    setText("RG_middlename", values.patronymic, "patronymic");
    setDate("RG_birthday", values.birth, "birth");
    if (values.gender) {
      const gender = clean(values.gender);
      const code = /^(м|муж|мужской|m)$/.test(gender) ? 'M'
        : /^(ж|жен|женский|f)$/.test(gender) ? 'F' : '';
      const radios = Array.from(container.querySelectorAll('input[name="radio_gender"]'));
      const selected = radios.find(el => el.checked);
      const radio = radios.find(el => el.value === code && !el.disabled && !el.matches(':disabled'));
      if (radio && (!selected || selected === radio)) {
        if (!radio.checked) radio.click();
        notify(radio);
        if (radio.checked) outcome.filled++; else outcome.unmatched.push('gender');
      } else outcome.unmatched.push('gender');
    }
    let series = String(values.series || '').replace(/\s/g, '');
    let number = String(values.number || '').replace(/\s/g, '');
    if (/^\d{10}$/.test(number) && (!series || series === number.slice(0, 4))) {
      series = number.slice(0, 4); number = number.slice(4);
    } else if (/^\d{6}$/.test(series) && /^\d{4}$/.test(number)) {
      [series, number] = [number, series];
    }
    if (/^\d{4}$/.test(series)) setText("RG_series", series, "series");
    else if (values.series) outcome.unmatched.push("series");
    if (/^\d{6}$/.test(number)) setText("RG_number", number, "number");
    else if (values.number) outcome.unmatched.push("number");
    setDate("RG_DUL_period_from", values.issued, "issued");
    let localityTarget = null;
    if (values.birthplace) {
      const confusable = {'A':'А','B':'В','C':'С','E':'Е','H':'Н','K':'К','M':'М','O':'О','P':'Р','T':'Т','X':'Х','Y':'У'};
      let place=String(values.birthplace).toUpperCase().replace(/[ABCEHKMOPTXY]/g,c=>confusable[c])
        .replace(/Ё/g,'Е').replace(/МЕСТО\s+РОЖДЕНИЯ/g,'')
        .replace(/[.,:;\n\r]+/g,' ').replace(/\s+/g,' ').trim();
      const region = /(?:^|\s)([А-Я-]+\s+(?:ОБЛАСТИ|ОБЛАСТЬ|ОБЛ|КРАЯ|КРАЙ)|РЕСПУБЛИК[АИ]\s+[А-Я-]+)(?=\s|$)/.exec(place);
      if(region){setText('RG_region',region[1],'birthplace');place=(place.slice(0,region.index)+' '+place.slice(region.index+region[0].length)).replace(/\s+/g,' ').trim();}
      // Locality may follow the region instead of starting the OCR text.
      const marker=/(?:^|\s)(ПОСЕЛОК ГОРОДСКОГО ТИПА|РАБОЧИЙ ПОСЕЛОК|ГОРОД|ГОРОДА|ГОР|Г|ДЕРЕВНЯ|ДЕР|Д|СЕЛО|С|ПГТ|ПОСЕЛОК|ПОС|РП|ХУТОР|ХУТ|СТАНИЦА|СТ|АУЛ|КИШЛАК)\s+(.+)$/.exec(place);
      if(marker){
        const name=marker[2].replace(/\s+[А-Я-]+\s+(?:РАЙОНА|РАЙОН|Р-Н|Р-НА).*$/,'').trim();
        if(/^[А-Я0-9-]+(?:\s+[А-Я0-9-]+)*$/.test(name)){
          const city=/^(ГОРОД|ГОРОДА|ГОР|Г)$/.test(marker[1]);
          localityTarget={id:city?'RG_city':'RG_town',value:city?name:marker[1]+' '+name};
          for(let i=0;i<20&&!control(localityTarget.id);i++)await delay(50);
          setText(localityTarget.id,localityTarget.value,'birthplace');
        } else outcome.unmatched.push('birthplace');
      } else outcome.unmatched.push('birthplace');
    }
    const departmentCode = String(values.department || values.issued_by || '').trim();
    if (/^\d{3}-\d{3}$/.test(departmentCode)) {
      const widget = window.jQuery?.("#RG_DUL_authority").data("kendoComboBox");
      const input = widget?.input?.[0] || control("RG_DUL_authority_input");
      if (input && !input.disabled && !input.readOnly && !String(input.value || '').trim() && !widget?.value?.()) {
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
        if (setter) setter.call(input, departmentCode); else input.value = departmentCode;
        input.dispatchEvent(new Event('input', {bubbles:true}));
        if (typeof widget?.search === 'function') widget.search(departmentCode);
        outcome.filled++;
      }
      // A search query is not a selected authority: the user must select the result.
      outcome.unmatched.push('issued_by');
    } else if (values.issued_by) {
      const widget = window.jQuery?.("#RG_DUL_authority").data("kendoComboBox");
      const candidates = widget?.dataSource?.view?.() || [];
      const ranked = Array.from(candidates).map((item, index) => ({
        index, score: similarity(clean(item.text), clean(values.issued_by))
      })).sort((a, b) => b.score - a.score);
      if (widget && !widget.value() && ranked[0]?.score >= 0.85 &&
          ranked[0].score - (ranked[1]?.score || 0) >= 0.12) {
        widget.select(ranked[0].index);
        widget.trigger("change");
        if (widget.value()) outcome.filled++;
        else outcome.unmatched.push("issued_by");
      } else {
        outcome.unmatched.push("issued_by");
      }
    }

    if(localityTarget){
      await delay(150);
      const el=control(localityTarget.id);
      if(el&&!String(el.value||'').trim())setText(localityTarget.id,localityTarget.value,'birthplace');
      if(!el||!String(el.value||'').trim())outcome.unmatched.push('birthplace');
    }
    return outcome;
  }
  return { filled: 0, unmatched: Object.keys(values), skalaRG: false };
}

 document.getElementById('reload-extension').addEventListener('click', async () => {
   try { await storageWork; chrome.runtime.reload(); }
   catch (_) { status.textContent = 'Не удалось сохранить результат. Повторите перезапуск.'; }
 });
