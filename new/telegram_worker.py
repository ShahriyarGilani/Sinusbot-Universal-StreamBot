#!/usr/bin/env python3
"""One public channel document per private systemd-activated Unix connection."""
import asyncio, fcntl, json, logging, os, select, socket, subprocess, tempfile, threading, time, re
from pathlib import Path
from telegram_probe import STATE, CAP, FORMATS, Refused, parse_link, credentials, validate_size, copy_chunks
MAX_DURATION=1800
MAX_OUTPUT=29_000_000

def convert_media(src,dst):
    p=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y','-threads','1',
       '-protocol_whitelist','file,pipe','-format_whitelist',FORMATS,'-i',str(src),'-map','0:a:0','-vn','-sn','-dn',
       '-t',str(MAX_DURATION),'-ar','44100','-ac','2','-c:a','libmp3lame','-b:a','128k','-write_xing','0',str(dst)],
       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=170)
    if p.returncode or not dst.is_file() or not 4096 <= dst.stat().st_size <= MAX_OUTPUT:
        raise Refused('CONVERSION FAILED')
    return dst.stat().st_size

async def download(url,src):
    from telethon import TelegramClient, types
    username,post_id=parse_link(url)
    api_id,api_hash=credentials(False)
    client=TelegramClient(str(STATE/'account'),api_id,api_hash,receive_updates=False,
                          timeout=12,connection_retries=1,request_retries=1,flood_sleep_threshold=0,auto_reconnect=False)
    client.session.save_entities=False
    try:
        await asyncio.wait_for(client.connect(),35)
        if not await asyncio.wait_for(client.is_user_authorized(),20):
            raise Refused('SESSION NOT AUTHORIZED')
        ch=await asyncio.wait_for(client.get_entity(username),25)
        public=bool(getattr(ch,'username',None) or any(getattr(u,'active',False) for u in (getattr(ch,'usernames',None) or [])))
        if not isinstance(ch,types.Channel) or not ch.broadcast or not public or getattr(ch,'noforwards',False):
            raise Refused('CHANNEL NOT PUBLIC OR PROTECTED')
        msg=await asyncio.wait_for(client.get_messages(ch,ids=post_id),25)
        if not msg or getattr(msg,'noforwards',False) or not isinstance(msg.media,types.MessageMediaDocument):
            raise Refused('MESSAGE UNAVAILABLE OR PROTECTED')
        doc=msg.document
        if not isinstance(doc,types.Document):raise Refused('MEDIA UNAVAILABLE')
        attrs=doc.attributes or []
        if not ((doc.mime_type or '').startswith(('audio/','video/')) or any(isinstance(a,(types.DocumentAttributeAudio,types.DocumentAttributeVideo)) for a in attrs)):
            raise Refused('UNSUPPORTED MEDIA')
        size=validate_size(doc.size)
        audio=next((a for a in attrs if isinstance(a,types.DocumentAttributeAudio)),None)
        fname=next((a.file_name for a in attrs if isinstance(a,types.DocumentAttributeFilename)),None)
        title=getattr(audio,'title',None) or fname or 'Telegram post '+str(post_id)
        artist=getattr(audio,'performer',None) or ''
        # Do not expose message text, account details, or raw exceptions.
        with src.open('xb') as f:
            stream=client.iter_download(doc,request_size=512*1024)
            try:total=await asyncio.wait_for(copy_chunks(stream,f,size),300)
            finally:await stream.close()
        return {'title':str(title)[:180],'artist':str(artist)[:180],'uploader':username,'extractor_key':'Telegram','input_bytes':total}
    finally:await client.disconnect()

async def search_media(query, channels):
    from telethon import TelegramClient, types, errors
    if not isinstance(query,str) or not 2<=len(query)<=150 or any(ord(c)<32 for c in query): raise Refused('INVALID QUERY')
    if not isinstance(channels,list) or not 1<=len(channels)<=10 or any(not isinstance(x,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{3,31}',x) for x in channels): raise Refused('INVALID CHANNELS')
    api_id,api_hash=credentials(False)
    client=TelegramClient(str(STATE/'account'),api_id,api_hash,receive_updates=False,timeout=12,connection_retries=1,request_retries=1,flood_sleep_threshold=0,auto_reconnect=False)
    client.session.save_entities=False
    results=[]
    try:
        await asyncio.wait_for(client.connect(),35)
        if not await asyncio.wait_for(client.is_user_authorized(),20): raise Refused('SESSION NOT AUTHORIZED')
        for username in channels:
            try:
                ch=await asyncio.wait_for(client.get_entity(username),20)
                if not isinstance(ch,types.Channel) or not ch.broadcast or not getattr(ch,'username',None) or getattr(ch,'noforwards',False): continue
                messages=await asyncio.wait_for(client.get_messages(ch,search=query,limit=10),20)
                for msg in messages:
                    if getattr(msg,'noforwards',False) or not isinstance(msg.document,types.Document): continue
                    doc=msg.document; audio=next((x for x in doc.attributes if isinstance(x,types.DocumentAttributeAudio)),None)
                    if not audio or not 0<audio.duration<=MAX_DURATION or not 0<doc.size<=CAP: continue
                    results.append({'url':'https://t.me/'+username+'/'+str(msg.id),'title':str(audio.title or '')[:180],'artist':str(audio.performer or '')[:180],'duration':audio.duration,'size':doc.size})
            except errors.FloodWaitError: break
            except (asyncio.TimeoutError,ValueError,errors.RPCError): continue
        return results
    finally: await client.disconnect()

def serve(conn):
    conn.settimeout(8)
    buf=bytearray()
    while b'\n' not in buf:
        chunk=conn.recv(1024)
        if not chunk or len(buf)+len(chunk)>2048:raise Refused('INVALID REQUEST')
        buf.extend(chunk)
    if buf.count(b'\n')!=1 or not buf.endswith(b'\n'):raise Refused('INVALID REQUEST')
    url=buf[:-1].decode('utf-8')
    request=json.loads(url) if url.startswith('{') else None
    if request is None: parse_link(url)
    elif not isinstance(request,dict) or request.get('op')!='search': raise Refused('INVALID REQUEST')
    # Peer closure cancels the worker even during download or FFmpeg. systemd kills
    # remaining children in the service cgroup and removes the private temp area.
    def monitor():
        while True:
            try:
                if select.select([conn],[],[],1)[0]:os._exit(0)
            except OSError:os._exit(0)
    threading.Thread(target=monitor,daemon=True).start()
    if request is not None:
        with (STATE/'probe.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            rows=asyncio.run(search_media(request.get('query'),request.get('channels')))
        conn.sendall(json.dumps({'results':rows},ensure_ascii=False).encode()+b'\n')
        return
    with (STATE/'probe.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with tempfile.TemporaryDirectory(prefix='usb-tg-') as tmp:
            src=Path(tmp)/'input.media';dst=Path(tmp)/'output.mp3'
            meta=asyncio.run(download(url,src));n=convert_media(src,dst);src.unlink()
            meta['duration']=min(MAX_DURATION,n/16000)
            header=json.dumps({'size':n,'meta':meta},ensure_ascii=False).encode()+b'\n'
            conn.sendall(header)
            with dst.open('rb') as f:
                while chunk:=f.read(65536):conn.sendall(chunk)
            print('TELEGRAM MEDIA COMPLETE: input_bytes=%d output_bytes=%d'%(meta['input_bytes'],n),file=__import__('sys').stderr,flush=True)

def main():
    os.umask(0o077);logging.disable(logging.CRITICAL)
    with socket.socket(fileno=os.dup(0)) as conn:
        try:serve(conn)
        except Exception as e:
            # Never include raw exception text or account data.
            print('TELEGRAM MEDIA FAILED:',type(e).__name__,file=__import__('sys').stderr,flush=True)
            try:conn.sendall(b'{"error":"telegram_unavailable"}\n')
            except OSError:pass
            return 1
    return 0
if __name__=='__main__':raise SystemExit(main())
