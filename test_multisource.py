import ast, json, os, pathlib, tempfile, subprocess, threading, types, socket, sys
P=pathlib.Path(__file__).parent
source=(P/'new/engine.py').read_text()
tree=ast.parse(source)
# Load actual engine implementation without starting an HTTP listener or loading production credentials.
with tempfile.TemporaryDirectory() as d:
 p=pathlib.Path(d);(p/'secret').write_text('a'*64);(p/'cache').mkdir()
 source=source.replace('BASE = "/opt/universal-streambot"',f'BASE = {str(p)!r}').replace('CACHE = "/var/cache/universal-streambot"',f'CACHE = {str(p/"cache")!r}')
 source=source[:source.rindex('\ncleanup_stale_cache()')]
 ns={'__file__':str(P/'new/engine.py'),'__name__':'fixture'}
 exec(compile(source,'engine.py','exec'),ns)
 assert ns['media_policy']()==(set(),set(),[])
 policy=p/'approved-media.json';policy.write_text(json.dumps({'deezer_track_ids':[123, 'bad'],'telegram_post_urls':['https://t.me/FixtureChannel/123','https://invalid.example/test'],'telegram_channels':['FixtureChannel','OtherFixtureChannel','invalid/name']}))
 ids,posts,channels=ns['media_policy']();assert ids=={'123'} and posts=={'https://t.me/FixtureChannel/123'} and channels==['FixtureChannel','OtherFixtureChannel']
 previous=policy.read_text()
 policy.write_text(json.dumps({'deezer_catalog_authorized':True,'telegram_channels':['FixtureChannel','OtherFixtureChannel'],'telegram_authorized_channels':['FixtureChannel'],'catalog_text_search':True}))
 assert ns['media_policy']()==(None,{'channel:fixturechannel'},['FixtureChannel','OtherFixtureChannel'])
 assert ns['catalog_text_search']() is True
 policy.write_text(previous)
 assert ns['catalog_text_search']() is False
 print('PASS: source-level configuration and default text-search mode')
 ref={'title':'Fixture Song','artist':'Fixture Artist','duration':10,'url':'https://open.spotify.com/track/'+'A'*22}
 row={'id':123,'title':'Fixture Song','artist':'Fixture Artist','duration':10,'explicit':False}
 for bad in [{**row,'artist':'Other Artist'},{**row,'title':'Fixture Song Demo'},{**row,'duration':30}]:assert ns['candidate_rank'](bad,ref,'Fixture Artist Fixture Song') is None
 assert ns['candidate_rank'](row,ref,'Fixture Artist Fixture Song')==0
 # Fake only the public Deezer metadata result; actual local CLI subprocess, FFmpeg and ffprobe use a synthetic tone.
 original=ns['bounded_child'];ns['bounded_child']=lambda job,args,*a,**kw:json.dumps([row]).encode() if '--deezer-search' in args else original(job,args,*a,**kw)
 cli=p/'fake-godeez';cli.write_text('''#!/usr/bin/env python3
import os, pathlib, subprocess, sys
assert os.environ['DEEZER_ARL']=='fixture-token'
assert sys.argv[1:4]==['download','track','123']
p=pathlib.Path(os.environ['HOME'])/'Music'/'GoDeez';p.mkdir(parents=True)
subprocess.run(['/usr/bin/ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','sine=frequency=440:duration=10','-c:a','libmp3lame','-b:a','128k',str(p/'fixture.mp3')],check=True)
''');cli.chmod(0o755);ns['GODEEZ']=str(cli);(p/'deezer.arl').write_text('fixture-token')
 job=ns['Job']('fixture','dzsearch:Fixture Artist Fixture Song');job.spotify=ref
 try:ns['deezer_receive'](job,'Fixture Artist Fixture Song',set());raise AssertionError('unapproved media accepted')
 except RuntimeError as e:assert str(e)=='deezer_unavailable'
 assert ns['deezer_lookup'](job,'Fixture Artist Fixture Song',None)['id']==123
 ns['deezer_receive'](job,'Fixture Artist Fixture Song',ids)
 assert pathlib.Path(job.path).stat().st_size>100000 and ns['metadata'](job)['source']=='Deezer'
 ns['remove_job'](job);assert not list((p/'cache').iterdir())
 print('PASS: approved media configuration, matching, fail-closed, fake CLI + real FFmpeg/ffprobe + staging and cleanup')
 # Exercise engine-side search protocol and approved result selection via a synthetic Unix peer.
 sockpath=str(p/'tg.sock');ns['TELEGRAM_SOCKET']=sockpath
 server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);server.bind(sockpath);server.listen(1)
 target=[]
 def peer():
  c,_=server.accept()
  with c:
   req=json.loads(c.recv(4096));assert req['op']=='search' and req['channels']==channels
   c.sendall(json.dumps({'results':[{'url':'https://t.me/OtherFixtureChannel/999','title':row['title'],'artist':row['artist'],'duration':10,'size':10000},{'url':'https://t.me/FixtureChannel/123','title':row['title'],'artist':row['artist'],'duration':10,'size':10000}]}).encode()+b'\n')
 t=threading.Thread(target=peer);t.start();ns['telegram_receive']=lambda job,url:target.append(url)
 job=ns['Job']('tg','tgsearch:Fixture Artist Fixture Song');ns['telegram_search'](job,'Fixture Artist Fixture Song',posts,channels);t.join(3);server.close();assert target==['https://t.me/FixtureChannel/123'];ns['remove_job'](job)
 print('PASS: Telegram search protocol and approved-post selection')
 # Fallback ordering using synthetic resolver and provider implementations.
 calls=[]
 ns['media_policy']=lambda:(ids,posts,channels)
 ns['deezer_receive']=lambda *a:(calls.append('Deezer'),(_ for _ in ()).throw(RuntimeError('unavailable')))[1]
 ns['telegram_search']=lambda *a:(calls.append('Telegram'),(_ for _ in ()).throw(RuntimeError('unavailable')))[1]
 ns['soundcloud_lookup']=lambda *a:(calls.append('SoundCloud'),(_ for _ in ()).throw(RuntimeError('unavailable')))[1]
 ns['youtube_lookup']=lambda *a:(calls.append('YouTube'),'https://www.youtube.com/watch?v=abcdefghijk')[1]
 ns['download_target']=lambda *a,**k:None
 # Direct catalog worker uses a subprocess resolver; replace only its output with a local synthetic process.
 real_popen=subprocess.Popen
 def popen(args,*a,**k):
  if '--spotify-resolve' in args:
   data={'title':'Fixture Song','artist':'Fixture Artist','query':'Fixture Artist Fixture Song official audio','url':'https://open.spotify.com/track/'+'A'*22}
   return real_popen([sys.executable,'-c','print('+repr(json.dumps(data))+')'],*a,**k)
  return real_popen(args,*a,**k)
 ns['subprocess'].Popen=popen
 try:
  job=ns['Job']('chain','https://open.spotify.com/track/'+'A'*22);ns['worker'](job);assert not job.error and calls==['Deezer','Telegram','SoundCloud','YouTube'];ns['remove_job'](job)
 finally:ns['subprocess'].Popen=real_popen
 print('PASS: catalog provider fallback order')
