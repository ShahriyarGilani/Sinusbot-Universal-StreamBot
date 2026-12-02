import ast, json, pathlib, tempfile, types
p=pathlib.Path(__file__).parent
source=(p/'new/engine.py').read_text(); tree=ast.parse(source)
names={'words','telegram_url','candidate_rank','telegram_search'}
import re, unicodedata, time, socket
from urllib.parse import urlsplit
ns=dict(re=re,unicodedata=unicodedata,time=types.SimpleNamespace(monotonic=time.monotonic,sleep=lambda _:None),json=json,urlsplit=urlsplit,VERSION_WORDS={'remix','demo','instrumental'},TELEGRAM_SOCKET='fixture',check_cancelled=lambda job:None)
exec(compile(ast.Module(body=[x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name in names],type_ignores=[]),'fixture','exec'),ns)
rows=[dict(url='https://t.me/FixtureChannel/'+str(i+1),title='Fixture Song',artist='Fixture Artist',duration=100,size=kb*12500) for i,kb in enumerate([816,324,136,192,256,129])]
rows.append(dict(rows[-1],url='https://t.me/OtherChannel/7',size=128*12500))
rows.append(dict(rows[-1],url='https://t.me/FixtureChannel/8',artist='Wrong Artist',size=128*12500))
class FakeSocket:
 def __enter__(self):return self
 def __exit__(self,*a):pass
 def settimeout(self,*a):pass
 def connect(self,*a):pass
 def sendall(self,*a):pass
 def recv(self,*a):return json.dumps({'results':rows}).encode()+b'\n'
ns['socket']=types.SimpleNamespace(socket=lambda *a:FakeSocket(),AF_UNIX=1,SOCK_STREAM=1,timeout=TimeoutError)
selected=[];ns['telegram_receive']=lambda job,url:selected.append(url)
job=types.SimpleNamespace(id='fixture',apple=None,spotify=None,provider='')
ns['telegram_search'](job,'Fixture Artist Fixture Song',{'channel:fixturechannel'},['FixtureChannel']);assert selected==['https://t.me/FixtureChannel/6'];assert job.provider=='Telegram'
print('PASS: bitrate priority, wrong-artist not selected, source approval retained')
