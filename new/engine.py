import os
import json
import shutil
import re
import time
import signal
import secrets
import tempfile
import threading
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs, urlencode
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request
from html.parser import HTMLParser
import sys
import socket
import unicodedata

BASE = "/opt/universal-streambot"
YTDLP = BASE + "/venv/bin/yt-dlp"
DENO = BASE + "/bin/deno"
CACHE = "/var/cache/universal-streambot"
PORT = 18765
START_BUFFER = 128 * 1024
MIN_AUDIO = 4096

# Resolve public Spotify track metadata only. Never fetch Spotify audio.
# Child process is bounded by the parent's cancellable timeout.
class SpotifyNoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def spotify_id(url):
    try:
        p = urlsplit(url)
        if (len(url) > 2048 or p.scheme != "https" or p.hostname != "open.spotify.com"
                or p.username is not None or p.password is not None or p.port not in (None, 443)
                or "\\" in url or any(ord(c) < 33 or ord(c) == 127 for c in url)):
            return None
        m = re.fullmatch(r"/(?:intl-[a-zA-Z]{2}(?:-[a-zA-Z]{2})?/)?track/([A-Za-z0-9]{22})/?", p.path)
        return m.group(1) if m else None
    except (ValueError, UnicodeError):
        return None


def spotify_text(value):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if ord(c) >= 32 and ord(c) != 127 else " " for c in value).split())[:220]


class SpotifyPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            key = attrs.get("property") or attrs.get("name") or ""
            if key in ("og:title", "music:musician_description"):
                self.meta.setdefault(key, spotify_text(attrs.get("content")))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title and len(self.title) < 4096:
            self.title += data[:4096]


def spotify_page_metadata(raw):
    page = SpotifyPage()
    page.feed(raw)
    title = page.meta.get("og:title", "")
    artist = page.meta.get("music:musician_description", "")
    # English public page title, e.g. "Mr. Brightside - Song, Lyrics, and Music Video by The Killers | Spotify".
    match = re.fullmatch(r"(.+?)\s+-\s+(?:song(?:, lyrics,? and music video| and lyrics)?|track)\s+by\s+(.+?)\s*\|\s*Spotify", spotify_text(page.title), re.I)
    if match:
        title = spotify_text(match.group(1))
        artist = artist or spotify_text(match.group(2))
    if title.lower() in ("spotify", "web player", "spotify – web player", "spotify - web player"):
        title = ""
    return title, artist


def spotify_fetch(url, accept, limit):
    opener = build_opener(ProxyHandler({}), SpotifyNoRedirect())
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; StreamBot/0.5.8)",
                               "Accept": accept, "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "identity"})
    with opener.open(req, timeout=6) as response:
        return response.read(limit).decode("utf-8", "replace")


def resolve_spotify(track_id):
    if not re.fullmatch(r"[A-Za-z0-9]{22}", track_id):
        raise ValueError("Invalid Spotify track ID")
    url = "https://open.spotify.com/track/" + track_id
    title = artist = ""
    try:
        title, artist = spotify_page_metadata(spotify_fetch(url, "text/html", 1024 * 1024))
    except (OSError, ValueError, UnicodeError):
        pass
    if not title:
        try:
            data = json.loads(spotify_fetch("https://open.spotify.com/oembed?" + urlencode({"url": url}), "application/json", 65536))
            if data.get("provider_name", "").lower() == "spotify":
                title = spotify_text(data.get("title"))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    if not title:
        raise ValueError("Spotify metadata unavailable")
    # A title-only match is explicitly identified to the user; no claimed exact match.
    query = spotify_text((artist[:65] + " " + title[:70]).strip())[:135] + " official audio"
    return {"title": title, "artist": artist, "query": query, "url": url}


if len(sys.argv) > 1 and sys.argv[1] == "--spotify-resolve":
    try:
        if len(sys.argv) != 3:
            raise ValueError("Expected track ID")
        print(json.dumps(resolve_spotify(sys.argv[2]), ensure_ascii=False))
    except Exception:
        print("Spotify metadata unavailable", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)


def apple_track(url):
    try:
        p = urlsplit(url)
        if (len(url) > 2048 or p.scheme != "https" or p.hostname != "music.apple.com"
                or p.username is not None or p.password is not None or p.port not in (None, 443)
                or "\\" in url or any(ord(c) < 33 or ord(c) == 127 for c in url)):
            return None
        m = re.fullmatch(r"/([a-zA-Z]{2})/(album|song)/(?:[^/]+/)?([1-9][0-9]{0,19})/?", p.path)
        if not m:
            return None
        ids = parse_qs(p.query, keep_blank_values=True).get("i", [])
        if m[2] == "album":
            if len(ids) != 1:
                return None
            track_id = ids[0]
        else:
            if ids:
                return None
            track_id = m[3]
        if not re.fullmatch(r"[1-9][0-9]{0,19}", track_id):
            return None
        return m[1].upper(), track_id
    except (ValueError, UnicodeError):
        return None


def resolve_apple(country, track_id):
    if not re.fullmatch(r"[A-Z]{2}", country) or not re.fullmatch(r"[1-9][0-9]{0,19}", track_id):
        raise ValueError("Invalid Apple track ID")
    data = json.loads(spotify_fetch("https://itunes.apple.com/lookup?" + urlencode({"id":track_id,"country":country}), "application/json", 262144))
    track = next((x for x in data.get("results", []) if isinstance(x,dict) and str(x.get("trackId")) == track_id and x.get("kind") == "song"), None)
    if not track:
        raise ValueError("Apple metadata unavailable")
    title, artist = spotify_text(track.get("trackName")), spotify_text(track.get("artistName"))
    duration = track.get("trackTimeMillis")
    if not title or not artist or type(duration) not in (float,int) or not 0 < duration <= 600000:
        raise ValueError("Apple metadata unavailable")
    query = spotify_text(artist[:65] + " " + title[:70])[:135] + " official audio"
    return {"title":title,"artist":artist,"duration":duration/1000,"album":spotify_text(track.get("collectionName")),
            "explicitness":spotify_text(track.get("trackExplicitness")),"query":query,
            "url":"https://music.apple.com/"+country.lower()+"/song/"+track_id,"provider":"Apple Music"}


if len(sys.argv) > 1 and sys.argv[1] == "--apple-resolve":
    try:
        if len(sys.argv) != 4:
            raise ValueError("Expected country and track ID")
        print(json.dumps(resolve_apple(sys.argv[2],sys.argv[3]),ensure_ascii=False))
    except Exception:
        print("Apple metadata unavailable",file=sys.stderr)
        sys.exit(1)
    sys.exit(0)


if len(sys.argv)>1 and sys.argv[1]=="--deezer-search":
    try:
        query=sys.argv[2]
        if not 2<=len(query)<=150: raise ValueError()
        data=json.loads(spotify_fetch("https://api.deezer.com/search?"+urlencode({"q":query,"limit":10}),"application/json",262144))
        rows=[]
        for x in data.get("data",[])[:10]:
            if not x.get("readable") or type(x.get("id")) is not int: continue
            rows.append({"id":x["id"],"title":spotify_text(x.get("title")),"artist":spotify_text(x.get("artist",{}).get("name")),"duration":x.get("duration",0),"explicit":x.get("explicit_lyrics")})
        print(json.dumps(rows,ensure_ascii=False))
    except Exception: sys.exit(1)
    sys.exit(0)

CREDENTIALS = os.environ.get("CREDENTIALS_DIRECTORY") or BASE
with open(os.path.join(CREDENTIALS, "secret"), encoding="utf-8") as f:
    SECRET = f.read().strip()

HOSTS = {
    "instagram.com", "www.instagram.com",
    "soundcloud.com", "www.soundcloud.com",
    "m.soundcloud.com", "on.soundcloud.com",
    "tiktok.com", "www.tiktok.com",
    "vm.tiktok.com", "vt.tiktok.com",
    "clips.twitch.tv",
    "twitch.tv", "www.twitch.tv"
}

LOCK = threading.Lock()
CURRENT = None
CANCELLED = {}
YOUTUBE_COOLDOWN = 0.0


YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be"
}

HOSTS.update(YOUTUBE_HOSTS)


TELEGRAM_SOCKET = "/run/usb-telegram.sock"

def telegram_url(url):
    # Exact public post shape, no private invites, query strings or fragments.
    try:
        p = urlsplit(url)
        if p.scheme != "https" or p.netloc.lower() != "t.me" or p.query or p.fragment or len(url)>1024:
            return False
        m = re.fullmatch(r"/(?:s/)?([A-Za-z][A-Za-z0-9_]{3,31})/([1-9][0-9]{0,9})/?", p.path)
        return bool(m and int(m[2]) <= 2147483647 and m[1].lower() not in {"joinchat","share","addstickers","addemoji","proxy","socks","login","invoice","boost","giftcode"} and not any(ord(c)<33 or ord(c)==127 for c in url))
    except (ValueError,UnicodeError):
        return False


def media_limit(url):
    return 1800 if telegram_url(url) or spotify_id(url) or apple_track(url) or url.startswith("tgsearch:") else 600


def telegram_receive(job, target=None):
    # Only the local helper sees the Telethon session. Stage output before exposing it.
    deadline=time.monotonic()+615
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn, tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        conn.settimeout(1)
        try:
            conn.connect(TELEGRAM_SOCKET)
            conn.sendall((target or job.url).encode()+b"\n")
        except OSError:
            raise RuntimeError("telegram_unavailable")
        def receive():
            while True:
                check_cancelled(job)
                if time.monotonic()>=deadline:raise RuntimeError("telegram_unavailable")
                try:return conn.recv(65536)
                except socket.timeout:continue
                except OSError:raise RuntimeError("telegram_unavailable")
        buf=bytearray()
        while b"\n" not in buf:
            b=receive()
            if not b:raise RuntimeError("telegram_unavailable")
            buf.extend(b)
            if b"\n" not in buf and len(buf)>8192:raise RuntimeError("telegram_unavailable")
        line,rest=buf.split(b"\n",1)
        try:
            if len(line)>8192:raise ValueError()
            header=json.loads(line);size=header["size"];meta=header["meta"]
            if type(size) is not int or not MIN_AUDIO<=size<=29_000_000 or not isinstance(meta,dict) or meta.get("extractor_key")!="Telegram":raise ValueError()
        except (ValueError,KeyError,TypeError):raise RuntimeError("telegram_unavailable")
        path=os.path.join(tmp,"telegram.mp3")
        total=0
        with open(path,"xb") as f:
            chunk=rest
            while True:
                check_cancelled(job)
                total+=len(chunk)
                if total>size:raise RuntimeError("telegram_unavailable")
                f.write(chunk)
                if total==size:break
                chunk=receive()
                if not chunk:raise RuntimeError("telegram_unavailable")
        check_cancelled(job)
        with open(job.meta,"w",encoding="utf-8") as f:
            json.dump(meta,f,ensure_ascii=False);f.write("\n")
        os.replace(path,job.path)
        print("TELEGRAM READY:",job.id,"bytes:",size,flush=True)


SEARCH_PREFIXES = {"autosearch:": "auto", "scsearch1:": "sc", "ytsearch1:": "yt", "ytmsearch:": "ytm", "dzsearch:": "dz", "tgsearch:": "tg"}

def search_input(url):
    for prefix, provider in SEARCH_PREFIXES.items():
        if url.startswith(prefix):
            q = url[len(prefix):].strip()
            if 2 <= len(q) <= 150 and not any(ord(c) < 32 or ord(c) == 127 for c in q) and not re.search(r'https?:|://|\[URL|^www\.|^(?:auto|sc|yt|ytm|dz|tg)search', q, re.I):
                return provider, q
    return None

def valid_input(url):
    if search_input(url):
        return True
    return telegram_url(url) or bool(spotify_id(url)) or bool(apple_track(url)) or valid_url(url)


def canonical_url(url):
    try:
        if len(url) > 2048 or any(ord(c) < 33 or ord(c) == 127 for c in url) or "\\" in url:
            return None
        p = urlsplit(url)
        host, path = p.hostname, p.path
        if p.scheme != "https" or host not in HOSTS or p.username or p.password or p.port not in (None, 443):
            return None
        # No arbitrary redirects, playlist endpoints or untrusted query arguments.
        if host in YOUTUBE_HOSTS:
            if host == "youtu.be":
                vid = path.strip("/")
            elif path == "/watch":
                vid = parse_qs(p.query).get("v", [""])[0]
            else:
                m = re.fullmatch(r"/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})/?", path)
                vid = m.group(1) if m else ""
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                return "https://" + ("music.youtube.com" if host == "music.youtube.com" else "www.youtube.com") + "/watch?v=" + vid
            return None
        if host.endswith("instagram.com"):
            allowed = re.fullmatch(r"/(?:p|reels?|tv)/[A-Za-z0-9_-]+/?", path)
        elif host in {"on.soundcloud.com", "vm.tiktok.com", "vt.tiktok.com"}:
            allowed = re.fullmatch(r"/[A-Za-z0-9_-]+/?", path)
        elif host.endswith("soundcloud.com"):
            allowed = re.fullmatch(r"/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/?", path)
        elif host.endswith("tiktok.com"):
            allowed = re.fullmatch(r"/(?:@[A-Za-z0-9_.-]+/video/[0-9]+|t/[A-Za-z0-9_-]+)/?", path)
        elif host == "clips.twitch.tv":
            allowed = re.fullmatch(r"/[A-Za-z0-9_-]+/?", path)
        else:
            allowed = re.fullmatch(r"/(?:videos/[0-9]+|[A-Za-z0-9_]+/clip/[A-Za-z0-9_-]+)/?", path)
        return "https://" + host + path if allowed else None
    except (ValueError, UnicodeError):
        return None


def valid_url(url):
    return canonical_url(url) is not None


def stop_process(p):
    if p is None:
        return

    try:
        os.killpg(p.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass

    try:
        p.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()


class Job:
    def __init__(self, job_id, url):
        self.id = job_id
        self.url = url
        self.done = threading.Event()
        self.cancelled = threading.Event()
        self.readers = 0
        self.ticket = secrets.token_hex(24)
        self.error = ""
        self.spotify = None
        self.apple = None
        self.exposed = False
        self.provider = ""
        self.created = time.monotonic()

        fd, self.path = tempfile.mkstemp(
            suffix=".mp3", dir=CACHE
        )
        os.close(fd)
        self.meta = self.path + ".json"


def check_cancelled(job):
    if job.cancelled.is_set():
        raise RuntimeError("Job cancelled")


def wait_process(p, job, timeout):
    deadline = time.monotonic() + timeout

    while True:
        check_cancelled(job)

        remaining = deadline - time.monotonic()

        if remaining <= 0:
            raise TimeoutError("Process timeout")

        try:
            return p.wait(timeout=min(0.25, remaining))
        except subprocess.TimeoutExpired:
            pass


def prune_cancelled():
    now = time.monotonic()

    for job_id, expires in list(CANCELLED.items()):
        if expires <= now:
            del CANCELLED[job_id]


def cleanup_stale_cache():
    for name in os.listdir(CACHE):
        path = os.path.join(CACHE, name)
        if re.fullmatch(r"tmp[a-z0-9_]{8}", name) and os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
            continue
        if not re.fullmatch(r"tmp[a-z0-9_]{8}\.mp3(?:\.json)?", name):
            continue

        path = os.path.join(CACHE, name)

        if os.path.isfile(path) and not os.path.islink(path):
            os.unlink(path)
            print("Removed stale cache:", name, flush=True)


def remove_job(job):
    for path in (job.path, job.meta):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def metadata(job):
    try:
        with open(job.meta, encoding="utf-8") as f:
            raw = json.loads(f.readline(65536))
        def clean(v):
            return " ".join(str(v or "").split())[:220] if v != "NA" else ""
        duration = raw.get("duration")
        return {"title": clean(raw.get("title")),
                "artist": clean(raw.get("artist")),
                "uploader": clean(raw.get("uploader")),
                "duration": min(media_limit(job.url), duration) if isinstance(duration, (int, float)) and 0 < duration else None,
                "source": job.provider or clean(raw.get("extractor_key")),
                **({"apple_title":job.apple["title"],"apple_artist":job.apple["artist"],"apple_url":job.apple["url"]} if job.apple else {}),
                **({"spotify_title": job.spotify["title"], "spotify_artist": job.spotify["artist"],
                    "spotify_url": job.spotify["url"]} if job.spotify else {})}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def classify_error(text, fallback):
    t = text.lower()
    if re.search(r"http(?: error)?[ :]+429\b", t) or "too many requests" in t or ("confirm you" in t and "not a bot" in t):
        return "youtube_limited"
    if "cookies" in t and ("expired" in t or "no longer valid" in t or "sign in" in t):
        return "youtube_auth"
    if "private video" in t or "video unavailable" in t or "not available" in t:
        return "unavailable"
    return fallback


def download_target(job, target, host, initial_timeout=None):
    global YOUTUBE_COOLDOWN
    source = encoder = error_log = None
    is_youtube = host in YOUTUBE_HOSTS
    job.provider = "YouTube Music" if host == "music.youtube.com" else ""
    try:
        check_cancelled(job)
        if is_youtube and time.monotonic() < YOUTUBE_COOLDOWN:
            raise RuntimeError("youtube_limited")
        args = [
            YTDLP,
            "--ignore-config",
            "--proxy", "",
            "--no-cache-dir",
            "--no-plugin-dirs",
            "--use-extractors", "default,-generic",
            "--no-simulate",
            "--print-to-file", "before_dl:%(.{title,artist,uploader,duration,extractor_key})j", job.meta,
            "--js-runtimes", "deno:" + DENO,
            "--no-playlist",
            "--playlist-items", "1",
            "--match-filter", "!is_live",
            "--socket-timeout", "15",
            "--retries", "1",
            "--fragment-retries", "2",
            "--abort-on-unavailable-fragments",
            "--no-progress",
            "-f", "bestaudio/best[height<=480]/best"
        ]

        ff = [
            "/usr/bin/ffmpeg",
            "-hide_banner",
            "-loglevel", "error",
            "-nostdin",
            "-threads", "1"
        ]

        output = [
            "-map", "0:a:0",
            "-vn",
            "-t", "600",
            "-ac", "2",
            "-ar", "44100",
            "-c:a", "libmp3lame",
            "-b:a", "128k",
            "-write_xing", "0",
            "-flush_packets", "1",
            "-f", "mp3",
            "-y", job.path
        ]

        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            error_log = tempfile.TemporaryFile(dir=tmp)

            if host in YOUTUBE_HOSTS:
                check_cancelled(job)

                cookie_source = os.path.join(
                    CREDENTIALS, "cookies.txt"
                )

                cookie_copy = os.path.join(
                    tmp, "youtube-cookies.txt"
                )

                if not os.path.isfile(cookie_source):
                    raise RuntimeError(
                        "youtube_auth"
                    )

                try:
                    shutil.copyfile(
                        cookie_source,
                        cookie_copy
                    )

                    os.chmod(cookie_copy, 0o600)

                except OSError:
                    raise RuntimeError(
                        "youtube_auth"
                    )

                args[args.index("-f") + 1] = "bestaudio/best"

                args[args.index("--retries") + 1] = "0"

                args[args.index("--socket-timeout") + 1] = "20"

                args.extend([
                    "--force-ipv4",
                    "--cookies", cookie_copy,
                    "--extractor-retries", "0"
                ])

                print(
                    "YOUTUBE: Authenticated IPv4 request",
                    job.id,
                    flush=True
                )


            if host.endswith("twitch.tv"):
                source = subprocess.Popen(
                    args + [
                        "--max-filesize", "30M",
                        "-o", tmp + "/media.%(ext)s",
                        "--", target
                    ],
                    stderr=error_log, cwd=tmp, start_new_session=True
                )

                if wait_process(source, job, 90) != 0:
                    raise RuntimeError("download_failed")

                files = [
                    os.path.join(tmp, name)
                    for name in os.listdir(tmp)
                    if name.startswith("media.")
                    and not name.endswith((".part", ".ytdl"))
                    and os.path.isfile(os.path.join(tmp, name))
                ]

                if len(files) != 1:
                    raise RuntimeError("Invalid media file")

                check_cancelled(job)
                encoder = subprocess.Popen(
                    ff + ["-i", files[0]] + output,
                    start_new_session=True
                )

            else:
                source = subprocess.Popen(
                    args + ["-o", "-", "--", target],
                    stdout=subprocess.PIPE,
                    stderr=error_log,
                    cwd=tmp,
                    start_new_session=True
                )

                check_cancelled(job)
                encoder = subprocess.Popen(
                    ff + ["-i", "pipe:0"] + output,
                    stdin=source.stdout,
                    start_new_session=True
                )

                source.stdout.close()

            if initial_timeout:
                deadline = time.monotonic() + initial_timeout
                while encoder.poll() is None and os.path.getsize(job.path) < START_BUFFER:
                    check_cancelled(job)
                    if time.monotonic() >= deadline:
                        raise RuntimeError("download_failed")
                    time.sleep(0.1)
            if wait_process(encoder, job, 180) != 0:
                raise RuntimeError("conversion_failed")
            check_cancelled(job)
            size = os.path.getsize(job.path)
            if size < 4096:
                raise RuntimeError("no_audio")
            if not host.endswith("twitch.tv"):
                # FFmpeg intentionally stops after 600 seconds. A broken pipe is
                # acceptable only when the generated audio actually reaches that cap.
                if size < 599 * 16000 and wait_process(source, job, 8) != 0:
                    raise RuntimeError("download_failed")

    except Exception as e:
        stop_process(encoder)
        stop_process(source)
        encoder = source = None
        check_cancelled(job)
        details = ""
        if error_log is not None:
            try:
                error_log.seek(max(0, error_log.seek(0, 2) - 65536))
                details = error_log.read().decode("utf-8", "replace")
            except OSError:
                pass
        code = str(e) if str(e) in {"youtube_auth", "youtube_limited", "download_failed", "conversion_failed", "no_audio", "unavailable"} else "processing_failed"
        code = classify_error(details, code) if is_youtube else code
        if code == "youtube_limited" and str(e) != "youtube_limited":
            YOUTUBE_COOLDOWN = time.monotonic() + 300
        raise RuntimeError(code) from None
    finally:
        stop_process(encoder)
        stop_process(source)
        if error_log is not None:
            error_log.close()


def words(value):
    return set(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", str(value or "")).casefold(), re.UNICODE))


def select_soundcloud(rows, spotify):
    candidates = []
    for i, row in enumerate(rows[:5]):
        if not isinstance(row, dict):
            continue
        url = None
        for key in ("webpage_url", "url"):
            v = row.get(key)
            if not isinstance(v, str):
                continue
            c = canonical_url(v)
            if c and urlsplit(c).hostname in {"soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"}:
                url = c; break
            if re.fullmatch(r"https://api(?:-v2)?\.soundcloud\.com/tracks/[0-9]{1,20}", v):
                url = v; break
        if not url:
            continue
        if not spotify:
            return url
        title = words(spotify.get("title")); artist = words(spotify.get("artist"))
        got_title = words(row.get("title")); got_artist = words(row.get("artist")) | words(row.get("uploader")) | words(row.get("channel"))
        extra = {"remix", "cover", "slowed", "sped", "nightcore", "karaoke", "live", "instrumental", "bootleg", "mashup", "rework", "demo", "edited", "clean", "explicit", "acoustic", "remaster", "remastered"}
        if not title or not title.issubset(got_title) or (extra & got_title) - title:
            continue
        if not artist or not artist.issubset(got_title | got_artist):
            continue
        duration = spotify.get("duration")
        actual = row.get("duration")
        if isinstance(duration, (int,float)) and isinstance(actual, (int,float)) and abs(actual-duration) > max(12, duration*0.08):
            continue
        candidates.append((len(got_title-title-artist),i,url))
    return min(candidates)[2] if candidates else None


def soundcloud_lookup(job, query):
    # Metadata-only lookup; no media is downloaded until one candidate is selected.
    args = [YTDLP, "--ignore-config", "--proxy", "", "--no-cache-dir", "--no-plugin-dirs",
            "--use-extractors", "default,-generic", "--flat-playlist", "--simulate", "--playlist-items", "1:5",
            "--socket-timeout", "8", "--retries", "0", "--extractor-retries", "0", "--no-progress",
            "--print", "%(.{title,artist,uploader,channel,duration,url,webpage_url})j", "--", "scsearch5:" + query]
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp, tempfile.TemporaryFile(dir=tmp) as result:
        proc = subprocess.Popen(args, stdout=result, stderr=subprocess.DEVNULL, cwd=tmp, start_new_session=True)
        try:
            if wait_process(proc, job, 22) != 0:
                raise RuntimeError("download_failed")
            result.seek(0); raw = result.read(131073)
            if len(raw) > 131072:
                raise RuntimeError("download_failed")
            rows = []
            for line in raw.splitlines()[:5]:
                try: rows.append(json.loads(line))
                except ValueError: pass
            target = select_soundcloud(rows, job.apple or job.spotify)
            if not target:
                raise RuntimeError("unavailable")
            return target
        finally:
            stop_process(proc)


def reset_unexposed(job):
    # Never overwrite audio that a player could already be consuming.
    with LOCK:
        if job.exposed or job.readers or job.cancelled.is_set():
            return False
        with open(job.path, "wb"):
            pass
        try: os.unlink(job.meta)
        except FileNotFoundError: pass
        return True


# Source-level approval may cover a licensed catalog; otherwise individual IDs apply.
# Missing policy never enables complete audio from new providers.
MEDIA_POLICY = BASE + "/approved-media.json"
GODEEZ = "/opt/godeez-test/godeez"
CHANNELS = ()
VERSION_WORDS = {"remix", "cover", "slowed", "sped", "nightcore", "karaoke", "live", "instrumental", "bootleg", "mashup", "rework", "demo", "acoustic", "remaster", "remastered", "edited", "clean", "explicit"}

def media_policy():
    try:
        with open(MEDIA_POLICY, encoding="utf-8") as f:
            data = json.loads(f.read(131073))
        if not isinstance(data, dict): return set(), set(), []
        ids = {str(x) for x in data.get("deezer_track_ids", []) if re.fullmatch(r"[1-9][0-9]{0,19}", str(x))}
        posts = {x.rstrip("/") for x in data.get("telegram_post_urls", []) if isinstance(x,str) and telegram_url(x)}
        channels = data.get("telegram_channels", list(CHANNELS))
        if not isinstance(channels,list): channels=[]
        channels = [x for x in channels[:10] if isinstance(x,str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", x)]
        if data.get("deezer_catalog_authorized") is True:
            ids = None
        approved_channels = data.get("telegram_authorized_channels", [])
        if isinstance(approved_channels, list):
            approved_channels = {x.casefold() for x in approved_channels if isinstance(x, str)}
            posts.update("channel:" + x.casefold() for x in channels if x.casefold() in approved_channels)
        return ids, posts, channels
    except (OSError,ValueError,TypeError):
        return set(), set(), []

def catalog_text_search():
    try:
        with open(MEDIA_POLICY, encoding="utf-8") as f:
            data = json.loads(f.read(131073))
        return isinstance(data, dict) and data.get("catalog_text_search") is True
    except (OSError, ValueError, TypeError):
        return False

def candidate_rank(row, reference, query):
    title=words(row.get("title")); artist=words(row.get("artist"))
    if not title or not artist: return None
    if reference:
        want=words(reference.get("title")); singer=words(reference.get("artist"))
        # Reject unknown artist and non-matching versions, not just partial title.
        if not want or not singer or not want.issubset(title) or not singer.issubset(artist): return None
        if (title & VERSION_WORDS)!=(want & VERSION_WORDS): return None
        expected=reference.get("duration"); actual=row.get("duration")
        if isinstance(expected,(int,float)) and (not isinstance(actual,(int,float)) or abs(actual-expected)>max(6,expected*.025)): return None
        explicit=reference.get("explicitness")
        if explicit=="cleaned" and row.get("explicit") is not False: return None
        if explicit=="explicit" and row.get("explicit") is not True: return None
        return len(title-want)+len(artist-singer)
    q=words(query)
    if not q or not q.issubset(title|artist): return None
    return len((title|artist)-q)

def bounded_child(job, args, timeout, cwd=None, env=None):
    with tempfile.TemporaryFile(dir=CACHE) as out:
        proc=subprocess.Popen(args,stdout=out,stderr=subprocess.DEVNULL,cwd=cwd,env=env,start_new_session=True)
        try:
            if wait_process(proc,job,timeout)!=0: raise RuntimeError("unavailable")
            out.seek(0); raw=out.read(131073)
            if len(raw)>131072: raise RuntimeError("unavailable")
            return raw
        finally: stop_process(proc)

def deezer_lookup(job, query, approved):
    if approved is not None and not approved: raise RuntimeError("deezer_unavailable")
    raw=bounded_child(job,[sys.executable,os.path.abspath(__file__),"--deezer-search",query],20)
    rows=json.loads(raw); matches=[]
    for i,row in enumerate(rows[:10]):
        if not isinstance(row,dict): continue
        track_id = str(row.get("id"))
        if not re.fullmatch(r"[1-9][0-9]{0,19}", track_id): continue
        if approved is not None and track_id not in approved: continue
        rank=candidate_rank(row,job.apple or job.spotify,query)
        if rank is not None and 0<row.get("duration",0)<=600: matches.append((rank,i,row))
    if not matches: raise RuntimeError("deezer_unavailable")
    return min(matches,key=lambda x:x[:2])[2]

def deezer_receive(job,query,approved):
    row=deezer_lookup(job,query,approved)
    try:
        with open(BASE+"/deezer.arl",encoding="utf-8") as f: arl=f.read(4096).strip()
    except OSError: raise RuntimeError("deezer_unavailable")
    if not arl or len(arl)>2048 or any(ord(c)<33 for c in arl): raise RuntimeError("deezer_unavailable")
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        env={**os.environ,"HOME":tmp,"XDG_CONFIG_HOME":tmp,"XDG_CACHE_HOME":tmp,"DEEZER_ARL":arl,"GODEEZ_NO_UPDATE_CHECK":"1"}
        bounded_child(job,[GODEEZ,"download","track",str(row["id"]),"--quality","mp3_128","--strict","--timeout","90s"],105,cwd=tmp,env=env)
        files=[]
        for root,dirs,names in os.walk(tmp,followlinks=False):
            for name in names:
                path=os.path.join(root,name)
                if name.lower().endswith(".mp3") and not os.path.islink(path) and os.path.isfile(path): files.append(path)
        if len(files)!=1 or not MIN_AUDIO<=os.stat(files[0]).st_size<=12_000_000: raise RuntimeError("deezer_unavailable")
        result=json.loads(bounded_child(job,["/usr/bin/ffprobe","-v","error","-show_entries","format=duration","-of","json",files[0]],15))
        duration=float(result["format"]["duration"])
        if not 0<duration<=601 or abs(duration-row["duration"])>6: raise RuntimeError("deezer_unavailable")
        output=os.path.join(tmp,"staged-audio.bin")
        bounded_child(job,["/usr/bin/ffmpeg","-nostdin","-hide_banner","-loglevel","error","-protocol_whitelist","file,pipe","-format_whitelist","mp3","-i",files[0],"-map","0:a:0","-vn","-t","600","-ar","44100","-ac","2","-c:a","libmp3lame","-b:a","128k","-write_xing","0","-f","mp3",output],60)
        check_cancelled(job)
        if not MIN_AUDIO<=os.stat(output).st_size<=10_000_000: raise RuntimeError("deezer_unavailable")
        with open(job.meta,"w",encoding="utf-8") as f: json.dump({"title":row["title"],"artist":row["artist"],"duration":duration,"extractor_key":"Deezer"},f)
        job.provider="Deezer"
        os.replace(output,job.path)

def telegram_search(job,query,approved,channels):
    if not approved or not channels: raise RuntimeError("telegram_unavailable")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        conn.settimeout(1); conn.connect(TELEGRAM_SOCKET)
        conn.sendall(json.dumps({"op":"search","query":query,"channels":channels},ensure_ascii=False).encode()+b"\n")
        deadline=time.monotonic()+120; buf=bytearray()
        while b"\n" not in buf:
            check_cancelled(job)
            if time.monotonic()>deadline or len(buf)>65536: raise RuntimeError("telegram_unavailable")
            try: chunk=conn.recv(8192)
            except socket.timeout: continue
            if not chunk: raise RuntimeError("telegram_unavailable")
            buf.extend(chunk)
        rows=json.loads(buf.split(b"\n",1)[0]).get("results",[])
    matches=[]
    for i,row in enumerate(rows[:100]):
        url=row.get("url",""); duration=row.get("duration",0); size=row.get("size",0)
        if not telegram_url(url) or not 0<duration<=1800 or not 0<size<=100_000_000: continue
        channel = urlsplit(url).path.strip("/").split("/")[0].casefold()
        if url not in approved and "channel:" + channel not in approved: continue
        rank=candidate_rank(row,job.apple or job.spotify,query)
        if rank is not None:
            # Estimate source bitrate including container/tag overhead; prioritize
            # the lowest adequate tier after identity/version matching.
            bitrate = size * 8 / duration / 1000
            tier = next((i for i, ceiling in enumerate((150, 215, 285, 365)) if bitrate <= ceiling), 4)
            matches.append((rank, tier, abs(bitrate - (128, 192, 256, 320, 365)[tier]), i, url, round(bitrate)))
    print("TELEGRAM SEARCH:", job.id, "rows:", len(rows), "matches:", len(matches), flush=True)
    if not matches: raise RuntimeError("telegram_unavailable")
    selected = min(matches)
    print("TELEGRAM SELECTED:", job.id, "estimated_kbps:", selected[5], flush=True)
    # MaxConnections=1: allow the search worker to exit before opening another connection.
    for _ in range(10):
        check_cancelled(job)
        time.sleep(0.1)
    try:
        telegram_receive(job, selected[4])
    except RuntimeError as exc:
        # Report the stage without logging credentials or post URLs.
        print("TELEGRAM TRANSFER FAILED:", job.id, type(exc).__name__, flush=True)
        raise
    job.provider="Telegram"

def youtube_lookup(job,query):
    if time.monotonic()<YOUTUBE_COOLDOWN: raise RuntimeError("youtube_limited")
    args=[YTDLP,"--ignore-config","--proxy","","--no-cache-dir","--no-plugin-dirs","--flat-playlist","--simulate","--playlist-items","1:5","--socket-timeout","8","--retries","0","--extractor-retries","0","--no-progress","--print","%(.{id,title,artist,uploader,channel,duration})j","--","ytsearch5:"+query]
    rows=bounded_child(job,args,22).splitlines()[:5]
    matches=[]
    for i,line in enumerate(rows):
        try: row=json.loads(line)
        except ValueError: continue
        if not isinstance(row,dict) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",str(row.get("id",""))): continue
        ref=job.apple or job.spotify
        row["artist"]=row.get("artist") or row.get("uploader") or row.get("channel") or ""
        rank=candidate_rank(row,ref,query)
        if rank is not None: matches.append((rank,i,row["id"]))
    if not matches: raise RuntimeError("unavailable")
    return "https://www.youtube.com/watch?v="+min(matches)[2]

def worker(job):
    source = None
    try:
        check_cancelled(job)
        if telegram_url(job.url):
            telegram_receive(job)
        else:
            spot = spotify_id(job.url)
            apple = apple_track(job.url)
            if apple:
                source = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--apple-resolve", *apple], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
                if wait_process(source, job, 22) != 0:
                    raise RuntimeError("apple_unavailable")
                try:
                    result = json.loads(source.stdout.read(8192))
                    if (not isinstance(result.get("query"), str) or not valid_input("ytsearch1:" + result["query"])
                            or result.get("provider") != "Apple Music" or not result.get("artist")):
                        raise ValueError("Invalid resolver result")
                except (ValueError,TypeError,AttributeError):
                    raise RuntimeError("apple_unavailable")
                finally:
                    source.stdout.close()
                source = None
                check_cancelled(job)
                job.apple = result
                print("APPLE RESOLVED:",job.id,flush=True)
                query = spotify_text(result["artist"][:65] + " " + result["title"][:70])[:150]
                search = ("catalog",query)
            elif spot:
                source = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--spotify-resolve", spot],
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
                if wait_process(source, job, 22) != 0:
                    raise RuntimeError("spotify_unavailable")
                try:
                    result = json.loads(source.stdout.read(8192))
                    if (not isinstance(result.get("query"), str) or not valid_input("ytsearch1:" + result["query"])
                            or result.get("url") != "https://open.spotify.com/track/" + spot):
                        raise ValueError("Invalid resolver result")
                except (ValueError, TypeError, AttributeError):
                    raise RuntimeError("spotify_unavailable")
                finally:
                    source.stdout.close()
                source = None
                check_cancelled(job)
                job.spotify = result
                print("SPOTIFY RESOLVED:", job.id, "artist:", bool(result["artist"]), flush=True)
                query = spotify_text((result.get("artist", "")[:65] + " " + result["title"][:70]).strip())[:150]
                search = ("catalog", query)
            else:
                search = search_input(job.url)
            if search:
                mode, query = search
                if mode == "auto" and catalog_text_search(): mode = "catalog"
                if mode in ("catalog","dz","tg"):
                    approved_dz,approved_tg,channels=media_policy()
                    providers=[]
                    if mode in ("catalog","dz"): providers.append(("Deezer",lambda:deezer_receive(job,query,approved_dz)))
                    if mode in ("catalog","tg"): providers.append(("Telegram",lambda:telegram_search(job,query,approved_tg,channels)))
                    if mode=="catalog":
                        providers.append(("SoundCloud",lambda:download_target(job,soundcloud_lookup(job,query),"soundcloud.com",initial_timeout=35)))
                        providers.append(("YouTube",lambda:download_target(job,youtube_lookup(job,query),"www.youtube.com")))
                    last_error="unavailable"
                    for provider,run in providers:
                        print("SEARCH PROVIDER:",job.id,provider,flush=True)
                        try: run(); break
                        except Exception as exc:
                            last_error=str(exc)
                            check_cancelled(job)
                            if not reset_unexposed(job): raise
                    else:
                        # No provider produced an acceptable candidate.
                        raise RuntimeError(last_error if mode=="catalog" and last_error in {"youtube_limited","youtube_auth","download_failed","unavailable"} else ("unavailable" if mode=="catalog" else ("deezer_unavailable" if mode=="dz" else "telegram_unavailable")))
                elif mode in ("auto", "sc"):
                    print("SEARCH PROVIDER:", job.id, "SoundCloud", flush=True)
                    try:
                        target = soundcloud_lookup(job, query)
                        download_target(job, target, "soundcloud.com", initial_timeout=35 if mode == "auto" else None)
                    except Exception as e:
                        check_cancelled(job)
                        if mode != "auto" or not reset_unexposed(job):
                            raise
                        print("SEARCH FALLBACK:", job.id, "SoundCloud -> YouTube", flush=True)
                        download_target(job, "ytsearch1:" + (job.spotify["query"] if spot else query), "www.youtube.com")
                elif mode == "ytm":
                    print("SEARCH PROVIDER:", job.id, "YouTube Music", flush=True)
                    download_target(job, "https://music.youtube.com/search?" + urlencode({"q":query}) + "#songs", "music.youtube.com")
                else:
                    print("SEARCH PROVIDER:", job.id, "YouTube", flush=True)
                    download_target(job, "ytsearch1:" + query, "www.youtube.com")
            else:
                target = canonical_url(job.url)
                if not target:
                    raise RuntimeError("unavailable")
                download_target(job, target, urlsplit(target).hostname)
        print("JOB FINISHED:", job.id, flush=True)
    except Exception as e:
        if job.cancelled.is_set():
            print("JOB CANCELLED:", job.id, flush=True)
        else:
            job.error = str(e) if str(e) in {"youtube_auth", "youtube_limited", "download_failed", "conversion_failed", "no_audio", "unavailable", "spotify_unavailable", "telegram_unavailable", "apple_unavailable", "deezer_unavailable"} else "processing_failed"
            print("JOB ERROR:", job.id, job.error, flush=True)
    finally:
        stop_process(source)
        job.done.set()


class Handler(BaseHTTPRequestHandler):

    def log_message(self, fmt, *args):
        pass

    def json_reply(self, value, status=200):
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def parse_request_url(self):
        p = urlsplit(self.path)
        q = parse_qs(p.query)
        job_id = q.get("id", [""])[0]
        with LOCK:
            job = CURRENT
            if (job is None or job.id != job_id or job.cancelled.is_set()
                or not secrets.compare_digest(p.path, "/stream/" + job.ticket)):
                return None
            return job

    def audio_headers(self):
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_HEAD(self):
        if not self.parse_request_url():
            self.send_error(403)
            return

        self.audio_headers()

    def do_POST(self):
        global CURRENT
        p = urlsplit(self.path)
        q = parse_qs(p.query)
        job_id = q.get("id", [""])[0]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", job_id):
            self.send_error(400)
            return
        if secrets.compare_digest(p.path, "/" + SECRET + "/prepare"):
            url = q.get("input", [""])[0]
            if not valid_input(url):
                self.send_error(400)
                return
            with LOCK:
                prune_cancelled()
                if job_id in CANCELLED:
                    self.send_error(410)
                    return
                if CURRENT and CURRENT.id == job_id and CURRENT.url == url and not CURRENT.cancelled.is_set():
                    job = CURRENT
                else:
                    if CURRENT and (not CURRENT.done.is_set() or CURRENT.readers):
                        self.send_error(409, "Engine busy")
                        return
                    if CURRENT:
                        remove_job(CURRENT)
                    CURRENT = job = Job(job_id, url)
                    threading.Thread(target=worker, args=(job,), daemon=True).start()
            self.json_reply({"ticket": job.ticket})
            return
        if not secrets.compare_digest(p.path, "/" + SECRET + "/cancel"):
            self.send_error(403)
            return
        with LOCK:
            prune_cancelled()
            CANCELLED[job_id] = time.monotonic() + 1800
            job = CURRENT if CURRENT and CURRENT.id == job_id else None
            if job:
                job.cancelled.set()
        if job:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                with LOCK:
                    finished = job.done.is_set() and job.readers == 0
                    if finished and CURRENT is job:
                        remove_job(job)
                        CURRENT = None
                if finished:
                    break
                time.sleep(0.1)
            else:
                self.send_error(409, "Cancellation pending")
                return
        print("CANCEL ACCEPTED:", job_id, flush=True)
        self.json_reply({"ok": True})

    def do_GET(self):

        query = parse_qs(urlsplit(self.path).query)

        resume = query.get("resume", ["0"])[0] == "1"
        position = query.get("pos", ["0"])[0]

        if not re.fullmatch(r"[0-9]{1,4}", position):
            self.send_error(400)
            return

        position = int(position)

        if position >= 1800:
            self.send_error(400)
            return

        offset = position * 16000 if resume else 0

        global CURRENT

        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Universal StreamBot OK")
            return

        if secrets.compare_digest(urlsplit(self.path).path, "/" + SECRET + "/status"):
            job_id = query.get("id", [""])[0]
            with LOCK:
                job = CURRENT if CURRENT and CURRENT.id == job_id else None
                if job is None:
                    data = {"state": "missing"}
                else:
                    data = {"state": "cancelled" if job.cancelled.is_set() else "failed" if job.error else "done" if job.done.is_set() else "working",
                            "error": job.error, "meta": metadata(job),
                            "ready": not job.error and not job.cancelled.is_set() and (os.path.getsize(job.path) >= START_BUFFER or (job.done.is_set() and os.path.getsize(job.path) >= MIN_AUDIO)),
                            "bytes": os.path.getsize(job.path)}
                    if data["ready"]:
                        job.exposed = True
            self.json_reply(data)
            return

        job = self.parse_request_url()
        if not job:
            self.send_error(403)
            return
        with LOCK:
            if CURRENT is not job or job.cancelled.is_set() or job.error:
                self.send_error(410)
                return
            if position >= media_limit(job.url):
                self.send_error(400)
                return
            job.readers += 1
            job.exposed = True

        sent = 0
        outcome = "closed"
        try:
            deadline = time.monotonic() + 100

            while True:
                if job.cancelled.is_set():
                    self.send_error(410)
                    return
                if job.error:
                    self.send_error(502, "Media failed")
                    return
                available = os.path.getsize(job.path) - offset
                if available >= START_BUFFER or (job.done.is_set() and available >= MIN_AUDIO):
                    break
                if job.done.is_set():
                    self.send_error(502, "No audio")
                    return
                if time.monotonic() > deadline:
                    self.send_error(504, "Stream timeout")
                    return
                time.sleep(0.1)

            print("STREAM OPEN:", job.id, "offset:", offset, "available:", available, flush=True)
            self.audio_headers()
            self.connection.settimeout(20)

            with open(job.path, "rb") as f:
                if offset:

                    f.seek(offset)

                    # Find a valid MPEG1 Layer III frame.
                    chunk = f.read(4096)

                    def valid_header(index):

                        return (
                            index + 3 < len(chunk) and
                            chunk[index] == 255 and
                            (chunk[index + 1] & 254) == 250 and
                            (chunk[index + 2] & 252) == 144
                        )

                    aligned = offset

                    for i in range(len(chunk) - 422):

                        if not valid_header(i):
                            continue

                        length = 417 + (
                            (chunk[i + 2] >> 1) & 1
                        )

                        if valid_header(i + length):
                            aligned = offset + i
                            break

                    f.seek(aligned)

                    print(
                        "JOB RESUME:", job.id,
                        "position:", position,
                        flush=True
                    )

                while not job.cancelled.is_set():
                    data = f.read(16384)

                    if data:
                        self.wfile.write(data)
                        sent += len(data)

                    elif job.done.is_set():
                        outcome = "failed" if job.error else "eof"
                        break

                    else:
                        time.sleep(0.1)

        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            outcome = "disconnected"

        finally:
            if job.cancelled.is_set():
                outcome = "cancelled"
            print("STREAM CLOSE:", job.id, "bytes written:", sent, "reason:", outcome, flush=True)
            with LOCK:
                job.readers -= 1


cleanup_stale_cache()

print("Universal StreamBot v0.5.8.2 Telegram Quality (security v0.5.2 retained)", flush=True)
print("Listening on 127.0.0.1:" + str(PORT), flush=True)

ThreadingHTTPServer(
    ("127.0.0.1", PORT), Handler
).serve_forever()
