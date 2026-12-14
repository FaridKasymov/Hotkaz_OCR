"""Windows smoke check using an entirely synthetic passport layout."""
import json,subprocess,time,urllib.request,os
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
root=Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0,str(root/'app'))
from mrz import check, parse_line
font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',27)
mono=ImageFont.truetype('C:/Windows/Fonts/cour.ttf',29)
im=Image.new('RGB',(1000,1400),'white');d=ImageDraw.Draw(im)
for xy,text in [((150,60),'РОССИЙСКАЯ ФЕДЕРАЦИЯ'),((280,115),'ГУ МВД РОССИИ'),((280,170),'ТЕСТОВОЕ ПОДРАЗДЕЛЕНИЕ'),((160,280),'01.01.2020'),((650,280),'123-456'),((480,775),'ТЕСТОВЫЙ'),((450,875),'ТЕСТ'),((450,930),'ТЕСТОВИЧ'),((350,1000),'МУЖ.'),((570,1000),'01.01.1950'),((420,1060),'ГОР. ТЕСТ')]:d.text(xy,text,font=font,fill='black')
head='123456789';birth='500101';extra='4200101123456<'
line=head+check(head)+'RUS'+birth+check(birth)+'M'+'<'*7+extra+check(extra)
line+=check(line[:10]+line[13:20]+line[21:43])
d.text((30,1210),'PNRUSTESTOVYI<<TEST<TESTOVICH<<<<<<<<<<<<<<<',font=mono,fill='black')
d.text((30,1280),line,font=mono,fill='black')
import io
buf=io.BytesIO();im.save(buf,format='PNG');image=buf.getvalue()
exe=root/'dist/LocalPassportOCR.Server/LocalPassportOCR.Server.exe'
env=os.environ.copy();env['OCR_PORT']='8767'
log=(root/'build/windows-synthetic-startup.txt').open('wb')
p=subprocess.Popen([str(exe)],env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
try:
 url='http://127.0.0.1:8767/'
 for _ in range(60):
  if p.poll() is not None: raise RuntimeError('Windows process exited before server startup')
  try:
   urllib.request.urlopen(url,timeout=2).close();break
  except Exception:time.sleep(1)
 else:raise RuntimeError('Windows server did not start')
 boundary='SyntheticLayoutBoundary'
 body=('--'+boundary+'\r\nContent-Disposition: form-data; name="image"; filename="synthetic.png"\r\nContent-Type: image/png\r\n\r\n').encode()+image+('\r\n--'+boundary+'--\r\n').encode()
 req=urllib.request.Request(url+'ocr?progress=1',data=body,headers={'Content-Type':'multipart/form-data; boundary='+boundary})
 with urllib.request.urlopen(req,timeout=400) as r:events=[json.loads(line) for line in r]
 assert not any('error' in e for e in events),'Synthetic detailed processing failed'
 assert events[-1].get('progress')==100 and 'result' in events[-1]
 steps=[e['progress'] for e in events if 'progress' in e]
 assert 45 in steps and any(45<x<65 for x in steps),'Detailed field path not exercised'
 parsed=parse_line(line)
 assert parsed['series']=='1234' and parsed['number']=='456789', 'MRZ parser did not reconstruct synthetic number'
 damaged=line[:-1]+str((int(line[-1])+1)%10)
 assert not parse_line(damaged), 'Damaged MRZ accepted'
 if events[-1]['result']['mrz_verified']:
  assert events[-1]['result']['fields']['series']=='1234' and events[-1]['result']['fields']['number']=='456789'
 print('MRZ parser and damaged-line rejection passed; OCR fallback completed:',not events[-1]['result']['mrz_verified'])
 assert steps==sorted(steps),'Progress moved backwards'
 print('Windows detailed passport processing: passed; stage 45 passed; streamed result received.')
finally:
 p.terminate();p.wait(timeout=10)
 log.close()
 print((root/'build/windows-synthetic-startup.txt').read_text(errors='replace')[-2000:])
