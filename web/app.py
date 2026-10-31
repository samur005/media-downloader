"""Универсальный загрузчик медиа — бэкенд (FastAPI + yt-dlp + ffmpeg)."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import sys
import time
import unicodedata
import uuid
import zipfile
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse, parse_qs

import httpx
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", BASE / "data")).resolve()
JOBS_DIR = DATA / "jobs"
COOKIES = DATA / "cookies.txt"
STATIC = BASE / "static"
JOBS_DIR.mkdir(parents=True, exist_ok=True)

MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT", "2"))
RETENTION_SEC = int(float(os.environ.get("RETENTION_HOURS", "24")) * 3600)
MAX_DIRECT_BYTES = int(os.environ.get("MAX_DIRECT_GB", "8")) * 1024**3
MIN_FREE_BYTES = int(os.environ.get("MIN_FREE_GB", "1")) * 1024**3
MAX_PLAYLIST = int(os.environ.get("MAX_PLAYLIST", "200"))
MAX_JOBS_KEPT = int(os.environ.get("MAX_JOBS_KEPT", "100"))
ALLOW_PRIVATE = os.environ.get("ALLOW_PRIVATE", "0") == "1"
# Сети, которые считаются «внешними», несмотря на то что они не глобальные.
# 198.18.0.0/15 — fake-ip DNS прозрачного прокси на этой машине. Для обычного сервера: EXTRA_ALLOWED_NETS=""
EXTRA_ALLOWED_NETS = [ipaddress.ip_network(n.strip()) for n in
                      os.environ.get("EXTRA_ALLOWED_NETS", "198.18.0.0/15").split(",") if n.strip()]
AUTH_USER = os.environ.get("AUTH_USER", "")
AUTH_PASS = os.environ.get("AUTH_PASS", "")

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
UA_SIMPLE = "Mozilla/5.0 (compatible; MediaDownloader/1.0)"
HEIGHTS = [4320, 2160, 1440, 1080, 720, 480, 360, 240, 144]
CONTAINERS = ("mp4", "mkv", "webm")
AUDIO_FORMATS = ("mp3", "m4a", "opus", "best")
MP3_RATES = (320, 192, 128)
PY = sys.executable

app = FastAPI(title="Universal Media Downloader", docs_url=None, redoc_url=None)

# --------------------------------------------------------------------------- #
# Безопасность
# --------------------------------------------------------------------------- #


class AuthMiddleware:
    """Необязательная Basic-авторизация (если заданы AUTH_USER/AUTH_PASS)."""

    def __init__(self, app):
        self.app = app
        tok = base64.b64encode(f"{AUTH_USER}:{AUTH_PASS}".encode()).decode()
        self.expected = f"Basic {tok}"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not (AUTH_USER and AUTH_PASS):
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        got = headers.get(b"authorization", b"").decode()
        if secrets.compare_digest(got, self.expected):
            return await self.app(scope, receive, send)
        await send({"type": "http.response.start", "status": 401, "headers": [
            (b"www-authenticate", b'Basic realm="Downloader", charset="UTF-8"'),
            (b"content-type", b"text/plain; charset=utf-8")]})
        await send({"type": "http.response.body", "body": "Требуется авторизация".encode()})


app.add_middleware(AuthMiddleware)


class UserError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.msg, self.status = msg, status


@app.exception_handler(UserError)
async def _user_error(_, exc: UserError):
    return JSONResponse({"error": exc.msg}, status_code=exc.status)


def _ip_ok(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global or any(ip in n for n in EXTRA_ALLOWED_NETS)


async def check_url(url: str) -> str:
    """Проверка URL: только http/https, без localhost/приватных диапазонов (SSRF)."""
    url = (url or "").strip()
    if not url or len(url) > 2048:
        raise UserError("Введите корректную ссылку.")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "https://" + url
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        raise UserError("Поддерживаются только ссылки http:// и https://.")
    host = p.hostname
    if not host:
        raise UserError("В ссылке не указан адрес сайта.")
    if ALLOW_PRIVATE:
        return url
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise UserError("Не удалось найти такой сайт (ошибка DNS). Проверьте ссылку.")
    addrs = {i[4][0] for i in infos}
    if not addrs or not all(_ip_ok(a) for a in addrs):
        raise UserError("Эта ссылка ведёт во внутреннюю/локальную сеть — загрузка запрещена.", 403)
    return url


def sanitize_filename(name: str, default: str = "file", maxlen: int = 150) -> str:
    name = unicodedata.normalize("NFC", unquote(name or ""))
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if name.startswith("."):
        name = "_" + name.lstrip(".")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    ext = ext[:10]
    stem = stem.encode("utf-8")[: maxlen * 2].decode("utf-8", "ignore")[:maxlen].strip(" .")
    if not stem:
        stem = default
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", stem):
        stem = "_" + stem
    return f"{stem}.{ext}" if ext else stem


# --------------------------------------------------------------------------- #
# Перевод ошибок
# --------------------------------------------------------------------------- #

ERR_RULES = [
    (r"drm", "Видео защищено DRM — скачать его невозможно."),
    (r"private video|video is private|this video is private|private\b.*(account|playlist)", "Видео приватное — доступ есть только у владельца. Попробуйте загрузить cookies.txt аккаунта с доступом."),
    (r"not available in your country|geo.?restrict|geo.?block|blocked it in your country|available in your region|not made this video available", "Видео недоступно в регионе, где находится сервер (геоблокировка)."),
    (r"unsupported url|no video formats found|no suitable extractor|unable to extract|is not a valid url", "Сайт не поддерживается или на этой странице нет видео/аудио."),
    (r"confirm you.re not a bot", "Сайт требует подтверждения, что вы не бот (часто это блокировка IP сервера). Загрузите cookies.txt из браузера (⚙ Настройки)."),
    (r"only works when logged.in|use --cookies|--cookies-from-browser", "Сайт требует вход в аккаунт. Загрузите cookies.txt из браузера (⚙ Настройки)."),
    (r"confirm your age|age.?restrict|age verification|inappropriate for some users", "Видео с возрастным ограничением — нужен вход в аккаунт. Загрузите cookies.txt."),
    (r"sign in|log in|login required|members.?only|premium|subscribers|requires payment|rent(al)? this|purchase", "Нужен вход в аккаунт или платная подписка. Загрузите cookies.txt (⚙ Настройки)."),
    (r"video unavailable|has been removed|no longer available|does not exist|been deleted|content isn.t available|404", "Видео недоступно: удалено или ссылка неверна."),
    (r"live event will begin|premieres in|is upcoming|this live event", "Трансляция ещё не началась."),
    (r"429|too many requests|rate.?limit", "Сайт временно ограничил запросы (429). Подождите немного и повторите."),
    (r"403|forbidden", "Сайт отказал в доступе (403). Возможно, нужны cookies.txt или обновление yt-dlp."),
    (r"requested format is not available|requested format not available", "Выбранный формат недоступен для этого видео. Выберите другое качество."),
    (r"ssl:|certificate|eof occurred|timed out|timeout|connection reset|temporary failure|network is unreachable|connection refused|name or service not known", "Проблема с сетью при обращении к сайту. Повторите попытку позже."),
    (r"ffmpeg|ffprobe", "Ошибка обработки ffmpeg. Попробуйте другой формат."),
    (r"no space left", "На сервере закончилось место на диске."),
]


def translate_error(text: str) -> str:
    low = text.lower()
    for pat, msg in ERR_RULES:
        if re.search(pat, low):
            return msg
    last = ""
    for line in reversed(text.strip().splitlines()):
        if "ERROR" in line:
            last = re.sub(r"^.*?ERROR:\s*", "", line)
            break
    last = (last or text.strip().splitlines()[-1] if text.strip() else "неизвестная ошибка")[:200]
    return f"Не удалось выполнить операцию: {last}"


# --------------------------------------------------------------------------- #
# Вспомогательное: запуск yt-dlp
# --------------------------------------------------------------------------- #

_ytdlp_version: Optional[str] = None
HAS_NODE = shutil.which("node") is not None


def ytdlp_base_args(cookies_path: Optional[Path] = None) -> list[str]:
    args = [PY, "-m", "yt_dlp", "--no-warnings", "--ignore-config", "--socket-timeout", "20",
            "--retries", "5", "--fragment-retries", "5", "--no-color", "--encoding", "utf-8"]
    if HAS_NODE:
        args += ["--js-runtimes", "node"]
    ck = cookies_path or (COOKIES if COOKIES.exists() else None)
    if ck:
        args += ["--cookies", str(ck)]
    return args


def proc_env() -> dict:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    return env


async def run_capture(args: list[str], timeout: int = 90) -> tuple[int, str, str]:
    p = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=proc_env(),
        limit=64 * 1024 * 1024)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            p.kill()
        raise UserError("Сайт слишком долго отвечает. Повторите попытку позже.", 504)
    return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def get_ytdlp_version(refresh: bool = False) -> str:
    global _ytdlp_version
    if _ytdlp_version is None or refresh:
        rc, out, _ = await run_capture([PY, "-m", "yt_dlp", "--version"], 30)
        _ytdlp_version = out.strip() or "?"
    return _ytdlp_version


# --------------------------------------------------------------------------- #
# Прямые ссылки
# --------------------------------------------------------------------------- #

HTML_TYPES = {"text/html", "application/xhtml+xml"}
MANIFEST_TYPES = {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl",
                  "audio/x-mpegurl", "application/dash+xml"}
MANIFEST_EXT = (".m3u8", ".mpd", ".f4m", ".ism")


async def safe_open(client: httpx.AsyncClient, url: str, method: str = "GET",
                    headers: Optional[dict] = None, max_hops: int = 6) -> httpx.Response:
    """Открывает поток, вручную следуя редиректам с проверкой каждого шага на SSRF."""
    retried_ua = False
    for _ in range(max_hops + 1):
        url = await check_url(url)
        req = client.build_request(method, url, headers=headers)
        resp = await client.send(req, stream=True)
        if resp.status_code == 403 and not retried_ua:
            # часть сайтов блокирует «поддельный» браузерный UA, другие — простой: пробуем второй вариант
            await resp.aclose()
            retried_ua = True
            client.headers["User-Agent"] = UA
            continue
        if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
            loc = str(httpx.URL(url).join(resp.headers["location"]))
            await resp.aclose()
            url = loc
            continue
        return resp
    raise UserError("Слишком много перенаправлений.")


def _filename_from_response(resp: httpx.Response, url: str) -> str:
    cd = resp.headers.get("content-disposition", "")
    m = re.search(r"filename\*\s*=\s*[^']*'[^']*'([^;]+)", cd, re.I)
    name = unquote(m.group(1)) if m else None
    if not name:
        m = re.search(r'filename\s*=\s*"?([^";]+)"?', cd, re.I)
        if m:
            name = m.group(1)
            with contextlib.suppress(Exception):
                name = name.encode("latin-1").decode("utf-8")
    if not name:
        name = Path(unquote(urlparse(str(resp.url) or url).path)).name or "file"
    return sanitize_filename(name)


async def probe_direct(url: str) -> Optional[dict]:
    """Возвращает описание файла, если URL — прямая ссылка (не HTML), иначе None."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=8), trust_env=False,
                                     headers={"User-Agent": UA_SIMPLE, "Accept": "*/*"}) as c:
            resp = await safe_open(c, url)
            try:
                if resp.status_code >= 400:
                    return None
                ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                path = urlparse(str(resp.url)).path.lower()
                if not ctype or ctype in HTML_TYPES or ctype in MANIFEST_TYPES or path.endswith(MANIFEST_EXT):
                    return None
                size = resp.headers.get("content-length")
                return {"kind": "direct", "url": url, "content_type": ctype,
                        "filename": _filename_from_response(resp, url),
                        "size": int(size) if size and size.isdigit() else None}
            finally:
                await resp.aclose()
    except UserError:
        raise
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Метаданные (yt-dlp -J)
# --------------------------------------------------------------------------- #


def _fsize(f: dict, duration: Optional[float]) -> Optional[int]:
    s = f.get("filesize") or f.get("filesize_approx")
    if s:
        return int(s)
    tbr = f.get("tbr") or ((f.get("vbr") or 0) + (f.get("abr") or 0))
    if tbr and duration:
        return int(tbr * 1000 / 8 * duration)
    return None


def _codec_name(vc: str) -> str:
    vc = (vc or "").lower()
    if vc.startswith(("avc", "h264")):
        return "H.264"
    if vc.startswith(("av01", "av1")):
        return "AV1"
    if vc.startswith("vp9") or vc.startswith("vp09"):
        return "VP9"
    if vc.startswith(("hev", "hvc", "h265")):
        return "H.265"
    if vc.startswith("vp8"):
        return "VP8"
    return vc.split(".")[0].upper() if vc and vc != "none" else ""


def build_formats(info: dict) -> dict:
    dur = info.get("duration")
    fmts = info.get("formats") or []
    if not fmts and info.get("url"):
        fmts = [info]
    audios = [f for f in fmts if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")]
    best_audio_size = 0
    for a in audios:
        best_audio_size = max(best_audio_size, _fsize(a, dur) or 0)
    by_h: dict[int, dict] = {}
    for f in fmts:
        vc = f.get("vcodec")
        h = f.get("height")
        if not h or vc == "none" or (vc is None and f.get("acodec") == "none") or f.get("format_note") == "storyboard" or f.get("ext") == "mhtml":
            continue
        e = by_h.setdefault(h, {"height": h, "size": 0, "codecs": set(), "fps": 0})
        sz = _fsize(f, dur) or 0
        if f.get("acodec") in (None, "none"):
            sz += best_audio_size
        e["size"] = max(e["size"], sz)
        c = _codec_name(vc)
        if c:
            e["codecs"].add(c)
        e["fps"] = max(e["fps"], int(f.get("fps") or 0))
    videos = []
    for h in sorted(by_h, reverse=True):
        e = by_h[h]
        videos.append({"height": h, "size": e["size"] or None, "codecs": sorted(e["codecs"]), "fps": e["fps"]})
    audio = []
    for r in MP3_RATES:
        audio.append({"format": "mp3", "bitrate": r, "size": int(dur * r * 125) if dur else None})
    base = best_audio_size or (int(dur * 16000) if dur else None)
    audio.append({"format": "m4a", "bitrate": None, "size": base})
    audio.append({"format": "opus", "bitrate": None, "size": base})
    return {"videos": videos, "audio": audio, "has_video": bool(videos) or any(
                f.get("vcodec") not in (None, "none") for f in fmts),
            "best_video_size": videos[0]["size"] if videos else None}


def generic_formats(duration: Optional[float]) -> dict:
    videos = [{"height": h, "size": None, "codecs": [], "fps": 0} for h in (2160, 1440, 1080, 720, 480, 360)]
    audio = [{"format": "mp3", "bitrate": r, "size": None} for r in MP3_RATES]
    audio += [{"format": "m4a", "bitrate": None, "size": None}, {"format": "opus", "bitrate": None, "size": None}]
    return {"videos": videos, "audio": audio, "has_video": True, "best_video_size": None}


def _thumb(info: dict) -> Optional[str]:
    t = info.get("thumbnail")
    if not t:
        ths = [x for x in (info.get("thumbnails") or []) if x.get("url")]
        if ths:
            ths.sort(key=lambda x: (x.get("preference") or 0, x.get("width") or 0))
            t = ths[-1]["url"]
    return t if t and t.startswith(("http://", "https://")) else None


def _card(info: dict) -> dict:
    return {
        "title": info.get("title") or info.get("id") or "Без названия",
        "uploader": info.get("uploader") or info.get("channel") or info.get("uploader_id") or "",
        "duration": info.get("duration"),
        "thumbnail": _thumb(info),
        "extractor": info.get("extractor_key") or info.get("extractor") or "",
        "webpage_url": info.get("webpage_url") or info.get("original_url"),
        "is_live": bool(info.get("is_live")),
    }


def _looks_like_single_in_playlist(url: str) -> bool:
    p = urlparse(url)
    q = parse_qs(p.query)
    host = (p.hostname or "").lower()
    if "youtu" in host and ("v" in q or host.endswith("youtu.be")) and "list" in q:
        return True
    return False


_info_sem = asyncio.Semaphore(4)


async def ytdlp_json(url: str, extra: list[str], timeout: int = 90) -> dict:
    async with _info_sem:
        rc, out, err = await run_capture(ytdlp_base_args() + ["-J"] + extra + ["--", url], timeout)
    if rc != 0 or not out.strip():
        raise UserError(translate_error(err or out), 422)
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        raise UserError("Не удалось разобрать ответ сайта.", 422)


async def fetch_info(url: str) -> dict:
    url = await check_url(url)
    direct = await probe_direct(url)
    if direct:
        return direct
    first = await ytdlp_json(url, ["--flat-playlist", "--playlist-end", str(MAX_PLAYLIST)])
    if first.get("_type") in ("playlist", "multi_video"):
        entries = [e for e in (first.get("entries") or []) if e]
        res: dict[str, Any] = {"kind": "playlist", "url": url, **_card(first)}
        res["count"] = len(entries)
        res["entries"] = [{"title": e.get("title") or e.get("id"), "duration": e.get("duration"),
                           "thumbnail": _thumb(e)} for e in entries[:100]]
        if not res["thumbnail"] and entries:
            res["thumbnail"] = _thumb(entries[0])
        if not res["uploader"] and entries:
            res["uploader"] = entries[0].get("uploader") or entries[0].get("channel") or ""
        res["formats"] = generic_formats(None)
        if _looks_like_single_in_playlist(url):
            with contextlib.suppress(UserError):
                single = await ytdlp_json(url, ["--no-playlist"])
                res["single"] = {**_card(single), "formats": build_formats(single)}
        return res
    # одиночное видео: -J с --flat-playlist для одиночных даёт полные данные,
    # но для надёжности (форматы) используем полный результат, если форматов нет
    if not first.get("formats") and first.get("_type") == "url":
        first = await ytdlp_json(url, ["--no-playlist"])
    return {"kind": "video", "url": url, **_card(first), "formats": build_formats(first)}


# --------------------------------------------------------------------------- #
# Задачи
# --------------------------------------------------------------------------- #

JOBS: dict[str, dict] = {}
PROCS: dict[str, asyncio.subprocess.Process] = {}
TASKS: dict[str, asyncio.Task] = {}
SUBS: set[asyncio.Queue] = set()
_sem: Optional[asyncio.Semaphore] = None
PUBLIC_KEYS = ("id", "url", "title", "uploader", "thumbnail", "mode", "label", "status", "percent",
               "speed", "eta", "downloaded", "total", "error", "filename", "size", "created",
               "finished", "playlist", "item", "item_total", "queue_pos")


def job_public(j: dict) -> dict:
    d = {k: j.get(k) for k in PUBLIC_KEYS}
    if j["status"] == "done":
        d["download_url"] = f"/api/jobs/{j['id']}/file"
    return d


def publish(j: dict):
    msg = job_public(j)
    for q in list(SUBS):
        try:
            q.put_nowait(("job", msg))
        except asyncio.QueueFull:
            pass


def publish_remove(job_id: str):
    for q in list(SUBS):
        with contextlib.suppress(asyncio.QueueFull):
            q.put_nowait(("remove", {"id": job_id}))


def save_job(j: dict):
    d = JOBS_DIR / j["id"]
    if d.exists():
        (d / "job.json").write_text(json.dumps(j, ensure_ascii=False))


def update_queue_positions():
    q = sorted((j for j in JOBS.values() if j["status"] == "queued"), key=lambda x: x["created"])
    for i, j in enumerate(q, 1):
        if j.get("queue_pos") != i:
            j["queue_pos"] = i
            publish(j)


class JobReq(BaseModel):
    url: str
    mode: str  # video | audio | direct
    kind: str = "video"  # video | playlist | direct
    height: Optional[int] = None  # None = лучшее
    container: str = "mp4"
    audio_format: str = "mp3"
    bitrate: int = 320
    playlist: bool = False
    title: Optional[str] = None
    uploader: Optional[str] = None
    thumbnail: Optional[str] = None


def build_label(r: JobReq) -> str:
    if r.mode == "direct":
        return "Прямая ссылка"
    pl = "Плейлист · " if r.playlist else ""
    if r.mode == "audio":
        if r.audio_format == "mp3":
            return f"{pl}MP3 {r.bitrate} кбит/с"
        return f"{pl}{'Лучшее аудио' if r.audio_format == 'best' else r.audio_format.upper()}"
    q = f"{r.height}p" if r.height else "Лучшее"
    return f"{pl}{q} · {r.container}"


# ID3-теги (исполнитель/название/альбом) и обложка для аудио
AUDIO_META_ARGS = [
    "--embed-metadata",
    "--parse-metadata", "%(artist,uploader,channel)s:%(meta_artist)s",
    "--parse-metadata", "%(track,title)s:%(meta_title)s",
    "--parse-metadata", "%(album,playlist_title|)s:%(meta_album)s",
    "--embed-thumbnail", "--convert-thumbnails", "jpg",
]
AUDIO_OUTTMPL = "%(artist,uploader,channel|Unknown).80B - %(track,title).120B.%(ext)s"
AUDIO_OUTTMPL_PL = "%(playlist_index)03d - %(artist,uploader,channel|Unknown).60B - %(track,title).100B.%(ext)s"


def content_disposition(name: str) -> str:
    """attachment с ASCII-запасным именем и RFC 5987 filename*=UTF-8''..."""
    from urllib.parse import quote
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    ascii_name = re.sub(r'[^A-Za-z0-9 ._()\[\]-]', "_", ascii_name).strip()
    if not re.search(r"[A-Za-z0-9]", ascii_name.rsplit(".", 1)[0]):
        ext = name.rsplit(".", 1)[1] if "." in name else ""
        ascii_name = "download" + (f".{ext}" if ext.isascii() else "")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


def format_args(r: JobReq) -> list[str]:
    a: list[str] = []
    if r.mode == "audio":
        if r.audio_format == "mp3":
            a += ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", f"{r.bitrate}K"]
        elif r.audio_format == "m4a":
            a += ["-f", "ba[ext=m4a]/ba/b", "-x", "--audio-format", "m4a"]
        elif r.audio_format == "opus":
            a += ["-f", "ba[acodec=opus]/ba/b", "-x", "--audio-format", "opus"]
        else:
            a += ["-f", "ba/b", "-x", "--audio-format", "best"]
        a += AUDIO_META_ARGS
        return a
    h = r.height
    if h:
        sel = f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
    else:
        sel = "bv*+ba/b"
    a += ["-f", sel]
    if r.container == "mp4":
        a += ["-S", "res,fps,vcodec:h264,acodec:m4a", "--merge-output-format", "mp4", "--remux-video", "mp4"]
    elif r.container == "webm":
        a += ["-S", "res,fps,vcodec:vp9,acodec:opus", "--merge-output-format", "webm"]
    else:
        a += ["--merge-output-format", "mkv", "--remux-video", "mkv"]
    a += ["--embed-metadata"]
    return a


RE_ITEM = re.compile(r"Downloading item (\d+) of (\d+)")
RE_FMTS = re.compile(r"Downloading (\d+) format\(s\)")
PROCESSING_TAGS = ("[Merger]", "[ExtractAudio]", "[VideoConvertor]", "[VideoRemuxer]",
                   "[Metadata]", "[FixupM3u8]", "[FixupM4a]", "[FixupStretched]", "[Fixup")


def _num(s: str) -> Optional[float]:
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


async def run_ytdlp_job(j: dict, r: JobReq, jdir: Path):
    args = ytdlp_base_args(None)
    # собственная копия cookies на задачу (yt-dlp может перезаписывать файл)
    if COOKIES.exists():
        ck = jdir / ".cookies.txt"
        shutil.copy(COOKIES, ck)
        args = ytdlp_base_args(ck)
    tmpl = ("download:PRG|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
            "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s|"
            "%(progress.fragment_index)s|%(progress.fragment_count)s")
    args += ["--newline", "--progress-template", tmpl, "--windows-filenames", "--trim-filenames", "200",
             "--no-mtime", "--concurrent-fragments", "4", "-P", str(jdir)]
    audio = r.mode == "audio"
    if r.playlist:
        args += ["--yes-playlist", "--playlist-end", str(MAX_PLAYLIST), "-i", "-o",
                 AUDIO_OUTTMPL_PL if audio else "%(playlist_index)03d - %(title).120B [%(id)s].%(ext)s"]
    else:
        args += ["--no-playlist", "-o", AUDIO_OUTTMPL if audio else "%(title).150B [%(id)s].%(ext)s"]
    args += format_args(r)
    args += ["--", j["url"]]

    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=proc_env(),
        limit=16 * 1024 * 1024)
    PROCS[j["id"]] = proc
    tail: list[str] = []
    st = {"streams": 1, "idx": 0, "item": 1, "n": 1}
    last_pub = 0.0
    assert proc.stdout
    while True:
        raw = await proc.stdout.readline()
        if not raw:
            break
        line = raw.decode("utf-8", "replace").rstrip()
        if not line:
            continue
        if line.startswith("PRG|"):
            parts = line.split("|")
            if len(parts) < 8:
                continue
            down = _num(parts[1]) or 0
            total = _num(parts[2]) or _num(parts[3])
            speed, eta = _num(parts[4]), _num(parts[5])
            fi, fc = _num(parts[6]), _num(parts[7])
            if total:
                ps = down / total
            elif fc:
                ps = (fi or 0) / fc
            else:
                ps = 0.0
            ps = min(max(ps, 0.0), 1.0)
            item_pct = (max(st["idx"], 0) + ps) / max(st["streams"], 1)
            overall = ((st["item"] - 1) + min(item_pct, 1.0)) / max(st["n"], 1)
            j.update(status="downloading", percent=round(min(overall * 100, 99.0), 1), speed=speed,
                     eta=eta, downloaded=int(down), total=int(total) if total else None,
                     item=st["item"], item_total=st["n"])
            now = time.monotonic()
            if now - last_pub > 0.25:
                last_pub = now
                publish(j)
            continue
        tail.append(line)
        del tail[:-60]
        m = RE_ITEM.search(line)
        if m:
            st.update(item=int(m.group(1)), n=int(m.group(2)))
        m = RE_FMTS.search(line)
        if m:
            st.update(streams=int(m.group(1)), idx=-1)
        elif line.startswith("[download] Destination:"):
            st["idx"] += 1
        elif line.startswith(PROCESSING_TAGS):
            if j["status"] != "processing":
                j.update(status="processing", speed=None, eta=None)
                publish(j)
    rc = await proc.wait()
    PROCS.pop(j["id"], None)
    return rc, "\n".join(tail)


async def run_direct_job(j: dict, jdir: Path):
    async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=15), trust_env=False,
                                 headers={"User-Agent": UA_SIMPLE, "Accept": "*/*"}) as c:
        resp = await safe_open(c, j["url"])
        try:
            if resp.status_code >= 400:
                raise UserError(f"Сервер ответил ошибкой {resp.status_code}. Файл недоступен.")
            total = resp.headers.get("content-length")
            total = int(total) if total and total.isdigit() else None
            if total and total > MAX_DIRECT_BYTES:
                raise UserError("Файл слишком большой для загрузки.")
            name = _filename_from_response(resp, j["url"])
            path = jdir / name
            done, t0, last_pub, win_t, win_b, speed = 0, time.monotonic(), 0.0, time.monotonic(), 0, None
            with open(path, "wb") as fh:
                async for chunk in resp.aiter_raw(65536):
                    fh.write(chunk)
                    done += len(chunk)
                    if done > MAX_DIRECT_BYTES:
                        raise UserError("Файл слишком большой для загрузки.")
                    now = time.monotonic()
                    if now - win_t >= 1.0:
                        speed = (done - win_b) / (now - win_t)
                        win_t, win_b = now, done
                    if now - last_pub > 0.25:
                        last_pub = now
                        eta = (total - done) / speed if total and speed else None
                        j.update(status="downloading", downloaded=done, total=total, speed=speed, eta=eta,
                                 percent=round(done / total * 100, 1) if total else None)
                        publish(j)
            if resp.headers.get("content-encoding"):
                pass  # aiter_raw: сохраняем «как есть», как и curl без --compressed
            return path
        finally:
            await resp.aclose()


def _make_zip(jdir: Path, zip_name: str) -> Path:
    files = sorted(p for p in jdir.iterdir() if p.is_file() and not p.name.startswith(".")
                   and p.suffix not in (".part", ".ytdl", ".json") and not p.name.endswith(".part"))
    if not files:
        raise FileNotFoundError
    zp = jdir / zip_name
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for f in files:
            z.write(f, f.name)
    for f in files:
        f.unlink(missing_ok=True)
    return zp


def _find_result(jdir: Path) -> Optional[Path]:
    files = [p for p in jdir.iterdir() if p.is_file() and not p.name.startswith(".")
             and p.name != "job.json" and not p.name.endswith((".part", ".ytdl", ".temp"))
             and ".temp." not in p.name]
    if not files:
        return None
    return max(files, key=lambda p: p.stat().st_size)


async def try_webm_remux(j: dict, path: Path) -> Path:
    """Видео не в VP8/VP9/AV1 нельзя положить в WEBM без перекодирования: пробуем remux, иначе отдаём как есть."""
    out = path.with_suffix(".webm")
    p = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
        str(out), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    rc = await p.wait()
    if rc == 0 and out.exists() and out.stat().st_size > 0:
        path.unlink(missing_ok=True)
        return out
    out.unlink(missing_ok=True)
    j["label"] += f" (WEBM недоступен для этого видео — файл {path.suffix.lstrip('.').upper()})"
    return path


async def run_job(j: dict, r: JobReq):
    jdir = JOBS_DIR / j["id"]
    async with _sem:  # type: ignore[union-attr]
        if j["status"] == "canceled":
            return
        j.update(status="downloading", queue_pos=None, percent=0)
        publish(j)
        update_queue_positions()
        try:
            free = shutil.disk_usage(DATA).free
            if free < MIN_FREE_BYTES:
                raise UserError("На сервере мало свободного места. Удалите старые загрузки и повторите.")
            if r.mode == "direct":
                path = await run_direct_job(j, jdir)
            else:
                rc, tail = await run_ytdlp_job(j, r, jdir)
                if j["status"] == "canceled":
                    return
                path = _find_result(jdir)
                if r.playlist and path is not None:
                    j.update(status="processing", speed=None, eta=None)
                    publish(j)
                    zn = sanitize_filename(f"{j.get('title') or 'playlist'}.zip", "playlist.zip")
                    path = await asyncio.to_thread(_make_zip, jdir, zn)
                if path is None:
                    raise UserError(translate_error(tail))
                if r.mode == "video" and r.container == "webm" and not r.playlist and path.suffix != ".webm":
                    path = await try_webm_remux(j, path)
                if rc != 0 and not r.playlist:
                    raise UserError(translate_error(tail))
            if j["status"] == "canceled":
                return
            j.update(status="done", percent=100, speed=None, eta=None, filename=path.name,
                     size=path.stat().st_size, finished=time.time(), error=None)
        except UserError as e:
            if j["status"] != "canceled":
                j.update(status="error", error=e.msg, finished=time.time(), speed=None, eta=None)
        except asyncio.CancelledError:
            j.update(status="canceled", finished=time.time())
            raise
        except Exception as e:  # noqa: BLE001
            if j["status"] != "canceled":
                j.update(status="error", error=translate_error(str(e)), finished=time.time(),
                         speed=None, eta=None)
        finally:
            with contextlib.suppress(Exception):
                (jdir / ".cookies.txt").unlink(missing_ok=True)
            if j["id"] in JOBS:
                save_job(j)
                publish(j)


@app.post("/api/info")
async def api_info(body: dict):
    return await fetch_info(str(body.get("url", "")))


@app.post("/api/jobs")
async def api_create_job(r: JobReq):
    if r.mode not in ("video", "audio", "direct"):
        raise UserError("Неверный режим загрузки.")
    if r.container not in CONTAINERS:
        raise UserError("Неверный контейнер.")
    if r.audio_format not in AUDIO_FORMATS:
        raise UserError("Неверный аудиоформат.")
    if r.bitrate not in MP3_RATES:
        r.bitrate = 320
    if r.height is not None and r.height not in HEIGHTS:
        raise UserError("Неверное качество.")
    url = await check_url(r.url)
    active = sum(1 for x in JOBS.values() if x["status"] in ("queued", "downloading", "processing"))
    if active >= 30:
        raise UserError("Слишком много задач в очереди. Дождитесь завершения.", 429)
    jid = uuid.uuid4().hex[:12]
    (JOBS_DIR / jid).mkdir(parents=True)
    thumb = r.thumbnail if r.thumbnail and r.thumbnail.startswith(("http://", "https://")) else None
    j = {"id": jid, "url": url, "title": (r.title or url)[:300], "uploader": (r.uploader or "")[:200],
         "thumbnail": thumb, "mode": r.mode, "label": build_label(r), "status": "queued", "percent": 0,
         "speed": None, "eta": None, "downloaded": None, "total": None, "error": None, "filename": None,
         "size": None, "created": time.time(), "finished": None, "playlist": r.playlist,
         "item": None, "item_total": None, "queue_pos": None}
    JOBS[jid] = j
    TASKS[jid] = asyncio.create_task(run_job(j, r))
    publish(j)
    update_queue_positions()
    return job_public(j)


@app.get("/api/jobs")
async def api_list_jobs():
    return sorted((job_public(j) for j in JOBS.values()), key=lambda x: -x["created"])


@app.get("/api/jobs/{jid}")
async def api_get_job(jid: str):
    j = JOBS.get(jid)
    if not j:
        raise UserError("Задача не найдена.", 404)
    return job_public(j)


@app.delete("/api/jobs/{jid}")
async def api_delete_job(jid: str):
    j = JOBS.get(jid)
    if not j:
        raise UserError("Задача не найдена.", 404)
    await remove_job(jid)
    return {"ok": True}


@app.delete("/api/jobs")
async def api_clear_finished():
    ids = [i for i, j in JOBS.items() if j["status"] in ("done", "error", "canceled")]
    for i in ids:
        await remove_job(i)
    return {"removed": len(ids)}


async def remove_job(jid: str):
    j = JOBS.get(jid)
    if not j:
        return
    if j["status"] in ("queued", "downloading", "processing"):
        j["status"] = "canceled"
        proc = PROCS.get(jid)
        if proc:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        t = TASKS.get(jid)
        if t and not t.done():
            t.cancel()
            with contextlib.suppress(BaseException):
                await t
    JOBS.pop(jid, None)
    TASKS.pop(jid, None)
    shutil.rmtree(JOBS_DIR / jid, ignore_errors=True)
    publish_remove(jid)
    update_queue_positions()


@app.get("/api/jobs/{jid}/file")
async def api_file(jid: str):
    j = JOBS.get(jid)
    if not j or j["status"] != "done" or not j.get("filename"):
        raise UserError("Файл не найден или ещё не готов.", 404)
    path = JOBS_DIR / jid / j["filename"]
    if not path.is_file():
        raise UserError("Файл удалён с сервера.", 404)
    return FileResponse(path, media_type="application/octet-stream",
                        headers={"Content-Disposition": content_disposition(j["filename"])})


@app.get("/api/events")
async def api_events(request: Request):
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    SUBS.add(q)

    async def gen():
        try:
            yield "retry: 2000\n\n"
            snapshot = sorted((job_public(j) for j in JOBS.values()), key=lambda x: x["created"])
            yield f"event: snapshot\ndata: {json.dumps(snapshot, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    kind, msg = await asyncio.wait_for(q.get(), 15)
                    yield f"event: {kind}\ndata: {json.dumps(msg, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            SUBS.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --------------------------------------------------------------------------- #
# cookies, обновление, health
# --------------------------------------------------------------------------- #


def _cookies_status() -> dict:
    if not COOKIES.exists():
        return {"present": False}
    n = sum(1 for ln in COOKIES.read_text("utf-8", "ignore").splitlines()
            if ln.strip() and not ln.startswith("#"))
    return {"present": True, "entries": n, "updated": COOKIES.stat().st_mtime}


@app.get("/api/cookies")
async def api_cookies_get():
    return _cookies_status()


@app.post("/api/cookies")
async def api_cookies_post(file: UploadFile = File(...)):
    raw = await file.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise UserError("Файл cookies слишком большой (максимум 2 МБ).")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise UserError("Файл должен быть текстовым (формат Netscape cookies.txt).")
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    if not lines or not any(len(ln.split("\t")) >= 7 for ln in lines):
        raise UserError("Неверный формат: нужен cookies.txt в формате Netscape (7 колонок через табуляцию).")
    text = text.replace("\r\n", "\n")
    if not text.lstrip().startswith("# Netscape HTTP Cookie File") and not text.lstrip().startswith("# HTTP Cookie File"):
        text = "# Netscape HTTP Cookie File\n" + text
    COOKIES.write_text(text, "utf-8")
    COOKIES.chmod(0o600)
    return _cookies_status()


@app.delete("/api/cookies")
async def api_cookies_delete():
    COOKIES.unlink(missing_ok=True)
    return _cookies_status()


_update_lock = asyncio.Lock()


@app.post("/api/update-ytdlp")
async def api_update():
    if _update_lock.locked():
        raise UserError("Обновление уже выполняется.", 409)
    async with _update_lock:
        old = await get_ytdlp_version()
        rc, out, err = await run_capture(
            [PY, "-m", "pip", "install", "-U", "--disable-pip-version-check", "yt-dlp[default]"], 300)
        if rc != 0:
            raise UserError("Не удалось обновить yt-dlp: " + (err.strip().splitlines() or ["ошибка pip"])[-1][:200], 500)
        new = await get_ytdlp_version(refresh=True)
        return {"old": old, "new": new, "updated": old != new}


@app.get("/api/health")
async def api_health():
    free = shutil.disk_usage(DATA).free
    return {"ok": True, "yt_dlp": await get_ytdlp_version(), "ffmpeg": shutil.which("ffmpeg") is not None,
            "active": sum(1 for j in JOBS.values() if j["status"] in ("downloading", "processing")),
            "queued": sum(1 for j in JOBS.values() if j["status"] == "queued"),
            "max_concurrent": MAX_CONCURRENT, "free_bytes": free, "cookies": _cookies_status()["present"],
            "retention_hours": round(RETENTION_SEC / 3600)}


# --------------------------------------------------------------------------- #
# Автоочистка и запуск
# --------------------------------------------------------------------------- #


async def cleanup_once():
    now = time.time()
    for jid, j in list(JOBS.items()):
        if j["status"] in ("queued", "downloading", "processing"):
            continue
        if now - (j.get("finished") or j["created"]) > RETENTION_SEC:
            await remove_job(jid)
    # «осиротевшие» каталоги
    for d in JOBS_DIR.iterdir():
        if d.is_dir() and d.name not in JOBS and now - d.stat().st_mtime > RETENTION_SEC:
            shutil.rmtree(d, ignore_errors=True)
    # лимит количества записей
    done = sorted((j for j in JOBS.values() if j["status"] in ("done", "error", "canceled")),
                  key=lambda x: x["created"])
    for j in done[: max(0, len(done) - MAX_JOBS_KEPT)]:
        await remove_job(j["id"])


async def cleanup_loop():
    while True:
        try:
            await cleanup_once()
        except Exception as e:  # noqa: BLE001
            print("cleanup error:", e, file=sys.stderr)
        await asyncio.sleep(int(os.environ.get("CLEANUP_INTERVAL", "600")))


@app.on_event("startup")
async def on_startup():
    global _sem
    _sem = asyncio.Semaphore(MAX_CONCURRENT)
    for d in JOBS_DIR.iterdir():
        f = d / "job.json"
        if f.is_file():
            try:
                j = json.loads(f.read_text())
            except Exception:  # noqa: BLE001
                continue
            if j.get("status") in ("queued", "downloading", "processing"):
                j.update(status="error", error="Загрузка была прервана перезапуском сервера.",
                         finished=time.time(), speed=None, eta=None)
            JOBS[j["id"]] = j
    asyncio.create_task(cleanup_loop())
    asyncio.create_task(get_ytdlp_version())


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
