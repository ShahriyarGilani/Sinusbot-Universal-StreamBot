import asyncio, io, unittest, tempfile, subprocess
from pathlib import Path
from telegram_probe import parse_link,validate_size,copy_chunks,convert,Refused,CAP
class Test(unittest.TestCase):
 def test_valid(self):
  self.assertEqual(parse_link('https://t.me/channelname/123'),('channelname',123))
  self.assertEqual(parse_link('https://t.me/s/channelname/123'),('channelname',123))
 def test_invalid(self):
  for x in ('https://t.me/c/123/42','https://t.me/+token','https://t.me/joinchat/123','https://t.me/channel/12?x=y','https://t.me.evil.org/channel/12','https://a@t.me/channel/12','http://t.me/channel/12','https://t.me/channel/2147483648'):
   with self.subTest(x=x), self.assertRaises(Refused):parse_link(x)
 def test_sizes(self):
  self.assertEqual(validate_size(CAP),CAP)
  for x in (0,-1,None,CAP+1,True):
   with self.assertRaises(Refused):validate_size(x)
 def test_chunks(self):
  async def chunks():
   yield b'abc';yield b'def'
  f=io.BytesIO(); self.assertEqual(asyncio.run(copy_chunks(chunks(),f,6)),6); self.assertEqual(f.getvalue(),b'abcdef')
  for expected in (5,7):
   with self.assertRaises(Refused):asyncio.run(copy_chunks(chunks(),io.BytesIO(),expected))
 def test_ffmpeg(self):
  with tempfile.TemporaryDirectory() as d:
   src=Path(d)/'voice.ogg';dst=Path(d)/'sample.mp3'
   subprocess.run(['/usr/bin/ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','sine=frequency=440:duration=1','-c:a','libopus',str(src)],check=True)
   self.assertGreater(convert(src,dst),0)
if __name__=='__main__':unittest.main(verbosity=2)
