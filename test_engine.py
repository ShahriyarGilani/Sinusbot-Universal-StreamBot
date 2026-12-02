import json, tempfile, pathlib, os, sys, time, urllib.request, urllib.error, subprocess, socket, re
from urllib.parse import urlencode
src=pathlib.Path(__file__).parent/'new'/'engine.py'
with tempfile.TemporaryDirectory() as td:
 p=pathlib.Path(td); (p/'secret').write_text('a'*64);(p/'cookies.txt').write_text('# test fixture\n'); (p/'cache').mkdir(); (p/'venv/bin').mkdir(parents=True)
 stub=p/'venv/bin/yt-dlp'; stub.write_text('''#!/usr/bin/env python3
import sys,json,wave,io,math,struct,time,pathlib
args=sys.argv[1:]; u=args[-1]
if u.startswith('ytsearch5:'):sys.exit(0)
if u.startswith('scsearch5:'):
 if any(x in u for x in ('emptyfixture','Only a title')):sys.exit(0)
 if 'partialfixture' in u:
  print(json.dumps({'title':'partialfixture','url':'https://soundcloud.com/fixture/partialfixture'}));sys.exit(0)
 if 'fallbackfixture' in u:
  print(json.dumps({'title':'fallbackfixture','url':'https://soundcloud.com/fixture/badtrack'}));sys.exit(0)
 if 'Apple Fixture' in u:
  print(json.dumps({'title':'Apple Fixture Demo','artist':'Fixture artist','duration':180,'url':'https://soundcloud.com/fixture/demo'}))
  print(json.dumps({'title':'Apple Fixture','artist':'Fixture artist','duration':322,'url':'https://soundcloud.com/fixture/original'}));sys.exit(0)
 if 'Mr. Brightside' in u:
  print(json.dumps({'title':'Mr. Brightside remix','uploader':'The Killers','url':'https://soundcloud.com/fixture/remix'}))
  print(json.dumps({'title':'Mr. Brightside','uploader':'The Killers','url':'https://soundcloud.com/fixture/original'}));sys.exit(0)
 print(json.dumps({'title':'Fixture title','uploader':'Fixture artist','url':'https://soundcloud.com/fixture/track'}));sys.exit(0)
if 'badtrack' in u:
 print('ERROR: video unavailable',file=sys.stderr);sys.exit(1)
if 'limit429' in u:
 print('HTTP Error 429: Too Many Requests',file=sys.stderr);sys.exit(1)
if 'slowtrack' in u:
 time.sleep(20)
path=pathlib.Path(args[args.index('--print-to-file')+2]);path.write_text(json.dumps({'title':'Fixture title','artist':'Fixture artist','uploader':'Uploader','duration':3,'extractor_key':('Soundcloud' if 'soundcloud.com' in u else 'Youtube')})+'\\n')
b=io.BytesIO()
with wave.open(b,'wb') as w:
 w.setnchannels(1);w.setsampwidth(2);w.setframerate(44100);w.writeframes(b'\\x00\\x00'*(44100*(30 if 'partialfixture' in u else 3)))
if args[args.index('-o')+1]=='-':sys.stdout.buffer.write(b.getvalue())
else:pathlib.Path(args[args.index('-o')+1].replace('%(ext)s','wav')).write_bytes(b.getvalue())
if 'partialfixture' in u:
 sys.stdout.flush();time.sleep(3);sys.exit(1)
'''); stub.chmod(0o755)
 with socket.socket() as sock:
  sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
 source=src.read_text().replace('BASE = "/opt/universal-streambot"',f'BASE = {str(p)!r}').replace('CACHE = "/var/cache/universal-streambot"',f'CACHE = {str(p/"cache")!r}').replace('PORT = 18765',f'PORT = {port}')
 # Replace only the network fetch in the child resolver; real FFmpeg and HTTP engine are used.
 fixture = '''def spotify_fetch(url, accept, limit):
    if url.startswith("https://itunes.apple.com/lookup?"):
        if "id=1440903439" in url:
            return json.dumps({"results":[{"kind":"song","trackId":1440903439,"trackName":"Apple Fixture","artistName":"Fixture artist","trackTimeMillis":322000,"collectionName":"Album","trackExplicitness":"cleaned"}]})
        return json.dumps({"results":[]})
    if "AAAAAAAAAAAAAAAAAAAAAA" in url:
        raise OSError("fixture unavailable")
    if "BBBBBBBBBBBBBBBBBBBBBB" in url:
        if "oembed?" in url:
            return json.dumps({"provider_name":"Spotify","title":"Only a title"})
        return "<title>Spotify</title>"
    if "CCCCCCCCCCCCCCCCCCCCCC" in url:
        time.sleep(20)
    assert url.startswith("https://open.spotify.com/")
    return '<title>Mr. Brightside - Song, Lyrics, and Music Video by The Killers | Spotify</title><meta property="og:title" content="Mr. Brightside">'
'''
 source=source.replace('if len(sys.argv) > 1 and sys.argv[1] == "--spotify-resolve":',fixture+'\nif len(sys.argv) > 1 and sys.argv[1] == "--spotify-resolve":')
 (p/'test.py').write_text(source)
 credentials=p/'credentials'; credentials.mkdir(); (p/'secret').rename(credentials/'secret'); (p/'cookies.txt').rename(credentials/'cookies.txt')
 engine_log=(p/'engine.log').open('w+')
 proc=subprocess.Popen([sys.executable,str(p/'test.py')],stdout=engine_log,stderr=subprocess.STDOUT,text=True,env={**os.environ,"CREDENTIALS_DIRECTORY":str(credentials)})
 base=f'http://127.0.0.1:{port}'; secret='a'*64
 def get(path,method='GET',expected=200):
  req=urllib.request.Request(base+path,method=method)
  try:
   with urllib.request.urlopen(req,timeout=12) as res:
    assert res.status==expected; return res.read()
  except urllib.error.HTTPError as ex:
   assert ex.code==expected,(ex.code,expected,path);return ex.read()
 def control(path,id,method='GET',**kwargs):
  return json.loads(get('/'+secret+'/'+path+'?'+urlencode({'id':id,**kwargs}),method))
 def wait(id,state):
  for _ in range(100):
   x=control('status',id)
   if x['state']==state:return x
   time.sleep(.1)
  raise AssertionError(x)
 try:
  for _ in range(50):
   try:get('/health');break
   except OSError:time.sleep(.1)
  assert b'OK' in get('/health')
  get('/bad/prepare?id=x&input=test','POST',403)
  get('/'+secret+'/prepare?'+urlencode({'id':'x','input':'https://www.youtube.com/redirect?q=http://127.0.0.1'}),'POST',400)
  t=control('prepare','a1','POST',input='ytsearch1:music name')['ticket']; assert len(t)==48
  assert control('prepare','a1','POST',input='ytsearch1:music name')['ticket']==t
  s=wait('a1','done');assert s['meta']['title']=='Fixture title'; assert s['meta']['duration']==3;assert s['ready'] and 4096 <= s['bytes'] < 128*1024
  route=f'/stream/{t}?id=a1&g=0'; assert get(route,'HEAD')==b'';data=get(route);assert len(data)>40000
  resumed=get(f'/stream/{t}?id=a1&g=1&resume=1&pos=1');assert 20000<len(resumed)<len(data)
  control('cancel','a1','POST');get(route,expected=403);assert control('status','a1')['state']=='missing'
  assert not list((p/'cache').iterdir())
  get('/'+secret+'/prepare?'+urlencode({'id':'a1','input':'ytsearch1:music name'}),'POST',410)
  control('prepare','b1','POST',input='ytsearch1:badtrack');assert wait('b1','failed')['error']=='unavailable';control('cancel','b1','POST')
  control('prepare','c1','POST',input='ytsearch1:slowtrack');time.sleep(.2);assert control('status','c1')['ready'] is False;control('cancel','c1','POST');assert not list((p/'cache').iterdir())
  sp='https://open.spotify.com/track/3n3Ppam7vgaVa1iaRUc9Lp?si=fixture'
  for bad in ['https://open.spotify.com/playlist/3n3Ppam7vgaVa1iaRUc9Lp','https://open.spotify.com.evil.example/track/3n3Ppam7vgaVa1iaRUc9Lp','https://user@open.spotify.com/track/3n3Ppam7vgaVa1iaRUc9Lp','https://open.spotify.com:444/track/3n3Ppam7vgaVa1iaRUc9Lp','https://open.spotify.com/track/../../foo']:
   get('/'+secret+'/prepare?'+urlencode({'id':'bad','input':bad}),'POST',400)
  t=control('prepare','sp1','POST',input=sp)['ticket'];s=wait('sp1','done');assert s['meta']['spotify_title']=='Mr. Brightside';assert s['meta']['spotify_artist']=='The Killers';assert s['meta']['spotify_url']==sp.split('?')[0];assert s['meta']['source']=='Soundcloud';assert get('/stream/'+t+'?id=sp1&g=0');control('cancel','sp1','POST')
  control('prepare','sp2','POST',input='https://open.spotify.com/track/BBBBBBBBBBBBBBBBBBBBBB');s=wait('sp2','failed');assert s['error'] in ('unavailable','download_failed');control('cancel','sp2','POST')
  control('prepare','sp3','POST',input='https://open.spotify.com/track/AAAAAAAAAAAAAAAAAAAAAA');assert wait('sp3','failed')['error']=='spotify_unavailable';control('cancel','sp3','POST')
  control('prepare','sp4','POST',input='https://open.spotify.com/track/CCCCCCCCCCCCCCCCCCCCCC');time.sleep(.4);control('cancel','sp4','POST');assert not list((p/'cache').iterdir())
  apple='https://music.apple.com/us/album/fixture/1440903339?i=1440903439'
  for bad in ['https://music.apple.com/us/album/fixture/1440903339','https://music.apple.com.evil.example/us/song/1440903439','https://music.apple.com/us/album/fixture/1440903339?i=1&i=2','https://user@music.apple.com/us/song/1440903439']:
   get('/'+secret+'/prepare?'+urlencode({'id':'bad','input':bad}),'POST',400)
  control('prepare','apple1','POST',input=apple);s=wait('apple1','done');assert s['meta']['apple_title']=='Apple Fixture' and s['meta']['source']=='Soundcloud';control('cancel','apple1','POST')
  control('prepare','apple2','POST',input='https://music.apple.com/us/song/1');assert wait('apple2','failed')['error']=='apple_unavailable';control('cancel','apple2','POST')
  print('PASS: Apple direct track lookup, invalid album rejection and metadata failure')
  print('PASS: Spotify URL rejection, metadata extraction, oEmbed fallback, unavailable metadata and cancellation')
  for jid,inp,expected in [('auto','autosearch:music name','Soundcloud'),('sc','scsearch1:music name','Soundcloud'),('yt','ytsearch1:music name','Youtube'),('ytm','ytmsearch:music name','YouTube Music'),('fb','autosearch:fallbackfixture','Youtube'),('empty','autosearch:emptyfixture','Youtube')]:
   control('prepare',jid,'POST',input=inp);s=wait(jid,'done');assert s['meta']['source']==expected,(inp,s);control('cancel',jid,'POST')
  control('prepare','scbad','POST',input='scsearch1:emptyfixture');assert wait('scbad','failed')['error']=='unavailable';control('cancel','scbad','POST')
  control('prepare','partial','POST',input='autosearch:partialfixture')
  for _ in range(100):
   if control('status','partial')['ready']:break
   time.sleep(.1)
  else:raise AssertionError('No initial partial audio')
  assert wait('partial','failed')['error']=='download_failed';control('cancel','partial','POST')
  print('PASS: no fallback after ready')
  print('PASS: auto SoundCloud first, explicit SoundCloud/YouTube/YouTube Music, fallback before playback, no explicit fallback')
  control('prepare','d1','POST',input='ytsearch1:limit429');assert wait('d1','failed')['error']=='youtube_limited';control('cancel','d1','POST')
  control('prepare','e1','POST',input='ytsearch1:music name');assert wait('e1','failed')['error']=='youtube_limited';control('cancel','e1','POST')
  control('prepare','coolsc','POST',input=sp);assert wait('coolsc','done')['meta']['source']=='Soundcloud';control('cancel','coolsc','POST')
  control('prepare','coolauto','POST',input='autosearch:music name');assert wait('coolauto','done')['meta']['source']=='Soundcloud';control('cancel','coolauto','POST')
  control('prepare','f1','POST',input='https://soundcloud.com/miles-dll/late-night-disco');assert wait('f1','done')['state']=='done';control('cancel','f1','POST')
  control('prepare','g1','POST',input='https://clips.twitch.tv/FaintLightGullWholeWheat');assert wait('g1','done')['state']=='done';control('cancel','g1','POST')
  print('PASS: auth, URL rejection, search dispatch, metadata, ticket, HEAD, audio, resume, cancellation, stale replay, failure, cooldown, SoundCloud and Twitch fake media')
 finally:
  proc.terminate();proc.wait(timeout=10);engine_log.seek(0);print(engine_log.read());engine_log.close()
