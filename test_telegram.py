import json, pathlib, os, sys, time, urllib.request, urllib.error, subprocess, socket, threading, tempfile
from urllib.parse import urlencode
P=pathlib.Path(__file__).parent
with tempfile.TemporaryDirectory() as td:
 p=pathlib.Path(td); (p/'secret').write_text('a'*64);(p/'cache').mkdir();(p/'state').mkdir();sockpath=p/'tg.sock'
 src=P/'new/engine.py';s=src.read_text().replace('BASE = "/opt/universal-streambot"',f'BASE = {str(p)!r}').replace('CACHE = "/var/cache/universal-streambot"',f'CACHE = {str(p/"cache")!r}').replace('TELEGRAM_SOCKET = "/run/usb-telegram.sock"',f'TELEGRAM_SOCKET = {str(sockpath)!r}')
 with socket.socket() as b:b.bind(('127.0.0.1',0));port=b.getsockname()[1]
 s=s.replace('PORT = 18765',f'PORT = {port}');(p/'engine.py').write_text(s)
 # Actual helper conversion and framed socket protocol, with a fake network downloader.
 fixture=p/'fixture.py';fixture.write_text('''import sys, pathlib, subprocess
sys.path.insert(0,sys.argv[1])
import telegram_worker as w
w.STATE=pathlib.Path(sys.argv[2])
async def fake(url,src):
 subprocess.run(['/usr/bin/ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','sine=frequency=440:duration=2','-f','ogg','-c:a','libopus',str(src)],check=True)
 return {'title':'Voice fixture','artist':'','uploader':'channelname','extractor_key':'Telegram','input_bytes':src.stat().st_size}
w.download=fake
sys.exit(w.main())
''')
 server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);server.bind(str(sockpath));server.listen(1)
 cancelled=threading.Event();failures=[]
 def serve():
  # For the first request use the real worker's protocol and real FFmpeg.
  try:
   c,_=server.accept()
   q=subprocess.Popen([sys.executable,str(fixture),str(P/'new'),str(p/'state')],stdin=c,stdout=c,stderr=subprocess.PIPE);c.close();q.communicate(timeout=20)
   assert q.returncode==0
   # Test a long audio payload using repeated real MP3 frames; no 30-min network transfer.
   c,_=server.accept()
   with c:
    assert c.recv(2048).endswith(b'\n')
    n=16000*1300
    c.sendall(json.dumps({'size':n,'meta':{'title':'Long fixture','extractor_key':'Telegram','duration':1300}}).encode()+b'\n')
    sample=p/'short.mp3'
    subprocess.run(['/usr/bin/ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','sine=frequency=440:duration=1','-c:a','libmp3lame','-b:a','128k','-ac','2','-ar','44100','-write_xing','0',str(sample)],check=True)
    frames=sample.read_bytes(); remain=n
    while remain:
     d=frames[:remain];c.sendall(d);remain-=len(d)
   # Cancel while waiting for metadata; confirm the socket closes.
   c,_=server.accept()
   with c:
    assert c.recv(2048).endswith(b'\n');c.settimeout(8);assert c.recv(1)==b'';cancelled.set()
   # Refused/failed job never exposes audio.
   c,_=server.accept()
   with c:
    c.recv(2048);c.sendall(b'{"error":"telegram_unavailable"}\n')
  except BaseException as e:failures.append(e)
 t=threading.Thread(target=serve,daemon=True);t.start()
 proc=subprocess.Popen([sys.executable,str(p/'engine.py')],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
 base=f'http://127.0.0.1:{port}';secret='a'*64
 def get(path,method='GET',expected=200):
  try:
   with urllib.request.urlopen(urllib.request.Request(base+path,method=method),timeout=15) as r:assert r.status==expected;return r.read()
  except urllib.error.HTTPError as e:assert e.code==expected,(e.code,expected);return e.read()
 def control(path,id,method='GET',**kwargs):return json.loads(get('/'+secret+'/'+path+'?'+urlencode({'id':id,**kwargs}),method))
 def wait(id,state):
  for _ in range(150):
   x=control('status',id)
   if x['state']==state:return x
   if x['state']=='failed' and state!='failed':raise AssertionError(x)
   time.sleep(.1)
  raise AssertionError(x)
 try:
  for _ in range(50):
   try:get('/health');break
   except OSError:time.sleep(.1)
  for url in ['https://t.me/c/123/4','https://t.me/channelname/12?x=y','https://t.me/joinchat/123','https://t.me.evil.org/channelname/12','https://t.me/channelname/2147483648']:
   get('/'+secret+'/prepare?'+urlencode({'id':'bad','input':url}),'POST',400)
  link='https://t.me/channelname/123';ticket=control('prepare','tg1','POST',input=link)['ticket'];s=wait('tg1','done');assert s['meta']['source']=='Telegram' and s['meta']['title']=='Voice fixture' and s['ready']
  assert len(get('/stream/'+ticket+'?id=tg1&g=0'))==s['bytes'];control('cancel','tg1','POST')
  ticket=control('prepare','tg2','POST',input=link)['ticket'];s=wait('tg2','done');assert s['meta']['duration']==1300
  assert len(get('/stream/'+ticket+'?id=tg2&g=1&resume=1&pos=1200'))>1_500_000
  get('/stream/'+ticket+'?id=tg2&g=2&resume=1&pos=1800',expected=400);control('cancel','tg2','POST')
  control('prepare','tg3','POST',input=link);time.sleep(.2);control('cancel','tg3','POST');assert cancelled.wait(4)
  control('prepare','tg4','POST',input=link);s=wait('tg4','failed');assert s['error']=='telegram_unavailable' and not s['ready'];control('cancel','tg4','POST')
  t.join(3);assert not failures,failures;assert not list((p/'cache').iterdir())
  print('PASS: Telegram URL rejection, actual local helper socket and FFmpeg, full staged audio, long-track seek, cancellation, failure, cleanup')
 finally:
  proc.terminate();print(proc.communicate(timeout=10)[0]);server.close()
