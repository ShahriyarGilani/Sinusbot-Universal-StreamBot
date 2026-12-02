#!/usr/bin/env python3
"""Interactive preflight only. Never run on untrusted remote user input."""
import argparse
import asyncio
import fcntl
import getpass
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

STATE = Path('/var/lib/universal-streambot-telegram')
CAP = 100_000_000
FORMATS = 'mp3,ogg,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,flac,wav,aac'

class Refused(Exception):
    pass

def parse_link(value):
    if len(value) > 1024:
        raise Refused('INVALID PUBLIC POST LINK')
    try:
        p = urlsplit(value.strip())
        if p.scheme != 'https' or p.netloc.lower() != 't.me' or p.query or p.fragment:
            raise ValueError()
        m = re.fullmatch(r'/(?:s/)?([A-Za-z][A-Za-z0-9_]{3,31})/([1-9][0-9]{0,9})/?', p.path)
        if not m or int(m[2]) > 2147483647 or m[1].lower() in {'joinchat','share','addstickers','addemoji','proxy','socks','login','invoice','boost','giftcode'}:
            raise ValueError()
        return m[1], int(m[2])
    except ValueError:
        raise Refused('INVALID PUBLIC POST LINK') from None

def validate_size(size):
    if type(size) is not int or size <= 0:
        raise Refused('MEDIA SIZE UNKNOWN OR EMPTY')
    if size > CAP:
        raise Refused('FILE ABOVE 100 MB; DOWNLOAD NOT STARTED')
    return size

async def copy_chunks(chunks, file, expected):
    validate_size(expected)
    total = 0
    async for chunk in chunks:
        total += len(chunk)
        if total > expected or total > CAP:
            raise Refused('DOWNLOAD SIZE LIMIT EXCEEDED')
        file.write(chunk)
    if total != expected:
        raise Refused('DOWNLOAD INCOMPLETE')
    return total

def credentials(login):
    p = STATE/'api.json'
    if p.exists():
        c = json.loads(p.read_text())
        return int(c['api_id']), c['api_hash']
    if not login:
        raise Refused('RUN LOGIN FIRST')
    if not sys.stdin.isatty():
        raise Refused('INTERACTIVE TTY REQUIRED')
    a = input('API ID: ').strip()
    h = getpass.getpass('API hash (hidden): ').strip()
    if not re.fullmatch(r'[1-9][0-9]{0,9}', a) or not re.fullmatch(r'[0-9a-fA-F]{32}', h):
        raise Refused('INVALID API CREDENTIAL FORMAT')
    with p.open('x') as f:
        json.dump({'api_id': int(a), 'api_hash': h}, f)
    return int(a), h

def convert(src, dst):
    # Only conventional local audio/video containers, never remote playlists.
    args = ['/usr/bin/ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y',
            '-protocol_whitelist','file,pipe','-format_whitelist',FORMATS,
            '-i',str(src),'-map','0:a:0','-vn','-sn','-dn','-t','10',
            '-ar','44100','-ac','2','-c:a','libmp3lame','-b:a','128k',str(dst)]
    r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=60)
    if r.returncode or not dst.is_file() or dst.stat().st_size == 0:
        raise Refused('FFMPEG CONVERSION FAILED OR NO AUDIO')
    return dst.stat().st_size

async def run(mode):
    from telethon import TelegramClient, types, errors
    user_link = None
    if mode != 'login':
        user_link = parse_link(input('Public Telegram post URL: '))
    api_id, api_hash = credentials(mode == 'login')
    client = TelegramClient(str(STATE/'account'), api_id, api_hash, receive_updates=False,
                            timeout=12, connection_retries=1, request_retries=1,
                            flood_sleep_threshold=0, auto_reconnect=False)
    client.session.save_entities = False
    try:
        await asyncio.wait_for(client.connect(), 35)
        if not await asyncio.wait_for(client.is_user_authorized(), 20):
            if mode != 'login':
                raise Refused('SESSION NOT AUTHORIZED; RUN LOGIN')
            phone = getpass.getpass('Telegram phone including country code (hidden): ')
            await asyncio.wait_for(client.send_code_request(phone), 30)
            code = getpass.getpass('Telegram login code (hidden): ')
            try:
                await asyncio.wait_for(client.sign_in(phone=phone, code=code), 30)
            except errors.SessionPasswordNeededError:
                password = getpass.getpass('Telegram two-step verification password (hidden): ')
                await asyncio.wait_for(client.sign_in(password=password), 30)
        if not await asyncio.wait_for(client.is_user_authorized(), 20):
            raise Refused('LOGIN FAILED')
        print('TELEGRAM AUTHORIZED', flush=True)
        if mode == 'login':
            return
        username, post_id = user_link
        channel = await asyncio.wait_for(client.get_entity(username), 25)
        public = bool(getattr(channel,'username',None) or any(getattr(u,'active',False) for u in (getattr(channel,'usernames',None) or [])))
        if not isinstance(channel,types.Channel) or not channel.broadcast or not public:
            raise Refused('ONLY PUBLIC BROADCAST CHANNELS ALLOWED')
        if getattr(channel,'noforwards',False):
            raise Refused('PROTECTED CHANNEL REFUSED')
        msg = await asyncio.wait_for(client.get_messages(channel, ids=post_id), 25)
        if not msg or getattr(msg,'noforwards',False) or not isinstance(msg.media,types.MessageMediaDocument):
            raise Refused('MESSAGE UNAVAILABLE, PROTECTED OR NOT MEDIA')
        doc = msg.document
        if not isinstance(doc,types.Document):
            raise Refused('NO DOWNLOADABLE DOCUMENT')
        attrs = doc.attributes or []
        mime = doc.mime_type or ''
        if not (mime.startswith(('audio/','video/')) or any(isinstance(a,(types.DocumentAttributeAudio,types.DocumentAttributeVideo)) for a in attrs)):
            raise Refused('UNSUPPORTED MEDIA TYPE')
        size = validate_size(doc.size)
        kind = 'voice' if any(isinstance(a,types.DocumentAttributeAudio) and a.voice for a in attrs) else 'video_note' if any(isinstance(a,types.DocumentAttributeVideo) and a.round_message for a in attrs) else 'audio_or_video'
        print('MEDIA ACCEPTED:', kind, 'bytes:',size, 'cap:',CAP,flush=True)
        if mode == 'inspect':
            return
        with tempfile.TemporaryDirectory(prefix='usb-tg-') as tmp:
            src, dst = Path(tmp)/'input.media', Path(tmp)/'sample.mp3'
            with src.open('xb') as f:
                stream = client.iter_download(doc, request_size=512*1024)
                try:
                    total = await asyncio.wait_for(copy_chunks(stream,f,size),240)
                finally:
                    await stream.close()
            print('DOWNLOAD PASSED:',total,'bytes',flush=True)
            out = convert(src,dst)
            print('FFMPEG PASSED: 128kbps MP3 sample bytes:',out,flush=True)
        print('TEMPORARY MEDIA REMOVED',flush=True)
    finally:
        await client.disconnect()

def main():
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['login','inspect','test'])
    args=parser.parse_args()
    if not sys.stdin.isatty():
        raise SystemExit('INTERACTIVE TTY REQUIRED')
    try:
        with (STATE/'probe.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            asyncio.run(run(args.mode))
        print('PREFLIGHT PASSED',flush=True)
    except Refused as e:
        print('REFUSED:',e,flush=True);sys.exit(1)
    except (Exception,KeyboardInterrupt) as e:
        # Do not print exception details: they may contain private credentials.
        print('FAILED:',type(e).__name__,flush=True);sys.exit(1)

if __name__=='__main__':
    main()
