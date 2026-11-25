"""Чистые функции: проверка URL, выбор форматов, форматирование. Без зависимостей от aiogram."""
from __future__ import annotations

import re
from urllib.parse import urlparse

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
DIRECT_EXT = {
    "mp4", "mkv", "webm", "mov", "avi", "mp3", "m4a", "ogg", "opus", "flac", "wav",
    "zip", "rar", "7z", "pdf", "jpg", "jpeg", "png", "gif",
}
VIDEO_HEIGHTS = (2160, 1440, 1080, 720, 480, 360)
AUDIO_BITRATES = (320, 192, 128)


def extract_url(text: str | None) -> str | None:
    """Найти первую корректную http(s)-ссылку в тексте."""
    if not text:
        return None
    m = URL_RE.search(text)
    if not m:
        return None
    url = m.group(0).rstrip(").,;!?]")
    return url if is_valid_url(url) else None


def is_valid_url(url: str) -> bool:
    try:
        p = urlparse(url)
    except ValueError:
        return False
    if p.scheme not in ("http", "https") or not p.netloc:
        return False
    host = p.hostname or ""
    if not host or "." not in host and host != "localhost":
        return False
    # не даём качать с локальных адресов
    if host == "localhost" or host.startswith("127.") or host.startswith("10.") \
            or host.startswith("192.168.") or host == "0.0.0.0":
        return False
    return True


def is_direct_file(url: str) -> bool:
    path = urlparse(url).path.lower()
    return "." in path.rsplit("/", 1)[-1] and path.rsplit(".", 1)[-1] in DIRECT_EXT


def fmt_duration(sec) -> str:
    if not sec:
        return "—"
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(b) -> str:
    if not b:
        return "?"
    b = float(b)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if b < 1024 or unit == "ГБ":
            return f"{b:.0f} {unit}" if unit in ("Б", "КБ") else f"{b:.1f} {unit}"
        b /= 1024
    return "?"


def _fsize(f: dict, duration) -> float | None:
    """Размер потока: предпочитаем точный filesize, затем approx, иначе оценка по битрейту."""
    s = f.get("filesize")
    if s:
        return float(s)
    s = f.get("filesize_approx")
    if s:
        return float(s)
    br = f.get("vbr") or f.get("abr") or f.get("tbr")
    if br and duration:
        return float(br) * 1000 / 8 * float(duration)
    return None


def _is_dash(f: dict) -> bool:
    """Предпочитаем DASH (https) перед HLS/m3u8 — именно их выбирает yt-dlp."""
    proto = (f.get("protocol") or "").lower()
    return "m3u8" not in proto and "hls" not in proto


def estimate_video_size(formats: list[dict], height: int, duration) -> float | None:
    """Оценка размера: лучшее видео <= height + лучшее аудио (если видео без звука).

    Предпочитаем DASH-форматы (https), т.к. реальный селектор бота выбирает их,
    а не HLS/m3u8 с завышенным битрейтом.
    """
    vids = [f for f in formats if f.get("vcodec") not in (None, "none") and f.get("height")
            and int(f["height"]) <= height]
    if not vids:
        return None

    dash = [f for f in vids if _is_dash(f)]
    candidates = dash if dash else vids

    def vkey(f):
        has_size = 1 if (f.get("filesize") or f.get("filesize_approx")) else 0
        # высота, затем наличие размера, затем битрейт (выше = лучше качество среди равных)
        return (int(f["height"]), has_size, f.get("tbr") or f.get("vbr") or 0)

    v = max(candidates, key=vkey)
    vs = _fsize(v, duration)
    if vs is None:
        return None

    if v.get("acodec") in (None, "none"):
        auds = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
        if auds:
            dash_a = [f for f in auds if _is_dash(f)]
            acand = dash_a if dash_a else auds

            def akey(f):
                has_size = 1 if (f.get("filesize") or f.get("filesize_approx")) else 0
                return (f.get("abr") or f.get("tbr") or 0, has_size)

            a = max(acand, key=akey)
            vs += _fsize(a, duration) or 0
    return vs


def available_heights(formats: list[dict]) -> set[int]:
    return {int(f["height"]) for f in formats
            if f.get("vcodec") not in (None, "none") and f.get("height")}


def build_options(info: dict, max_bytes: int) -> list[tuple[str, str]]:
    """Вернуть список (код, подпись) для кнопок. Коды: v1080, a320, best."""
    formats = info.get("formats") or []
    duration = info.get("duration")
    opts: list[tuple[str, str]] = []
    heights = available_heights(formats)
    if heights:
        top = max(heights)
        for h in VIDEO_HEIGHTS:
            if top < h and h != min(VIDEO_HEIGHTS):
                continue
            if h > top and top < min(VIDEO_HEIGHTS):
                continue
            size = estimate_video_size(formats, h, duration)
            if size is not None and size > max_bytes:
                continue
            label = f"🎬 {h}p" + (f" (~{fmt_size(size)})" if size else "")
            opts.append((f"v{h}", label))
    has_audio = any(f.get("acodec") not in (None, "none") for f in formats) or not formats
    if has_audio:
        for br in AUDIO_BITRATES:
            if duration and br * 1000 / 8 * duration > max_bytes:
                continue
            est = br * 1000 / 8 * duration if duration else None
            opts.append((f"a{br}", f"🎵 MP3 {br}" + (f" (~{fmt_size(est)})" if est else "")))
    opts.append(("best", "⭐ Лучшее"))
    return opts


def ytdlp_format(code: str, max_bytes: int) -> dict:
    """Опции yt-dlp для кода кнопки.

    Стратегия:
    1. На запрошенной высоте предпочитаем H.264+AAC (чистый remux в MP4).
    2. Если нет — лучшее доступное на этой высоте (VP9/AV1),
       сливаем в MKV (формат терпим к любым кодекам, без конверсии).
    """
    lim = f"[filesize<{max_bytes}]"
    if code.startswith("v"):
        h = int(code[1:])
        # Сначала точно на нужной высоте совместимые с MP4,
        # затем любой на этой высоте, затем совместимые ниже
        fmt = (
            f"bv*[height={h}][vcodec^=avc1]{lim}+ba[acodec^=mp4a]/"
            f"bv*[height={h}][ext=mp4]{lim}+ba[ext=m4a]/"
            f"bv*[height={h}]{lim}+ba/"
            f"bv*[height<={h}][vcodec^=avc1]{lim}+ba[acodec^=mp4a]/"
            f"bv*[height<={h}]{lim}+ba/"
            f"b[height<={h}]"
        )
        # Если взяли не-совместимый формат, сливаем в mkv
        return {
            "format": fmt,
            "merge_output_format": "mkv",
            "postprocessor_args": {"ffmpeg": ["-c", "copy"]},
        }
    if code.startswith("a"):
        br = int(code[1:])
        return audio_opts(br)
    if code == "best":
        return {
            "format": f"bv*+ba{lim}/b{lim}/bv*+ba/b",
            "merge_output_format": "mkv",
            "postprocessor_args": {"ffmpeg": ["-c", "copy"]},
        }
    raise ValueError(f"unknown code {code}")


AUDIO_OUTTMPL = "%(artist,uploader,channel|Unknown)s - %(track,title)s.%(ext)s"
_ILLEGAL = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


def sanitize_name(name: str, default: str = "audio", maxlen: int = 150) -> str:
    """Убрать недопустимые в именах файлов символы, сохранив кириллицу и пробелы."""
    name = _ILLEGAL.sub("", name or "")
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:maxlen].strip(" .") or default


def audio_opts(br: int) -> dict:
    """Опции yt-dlp для MP3 с ID3-тегами (title/artist/album) и обложкой."""
    try:
        from yt_dlp.postprocessor.metadataparser import MetadataParserPP
        interp = MetadataParserPP.Actions.INTERPRET
    except Exception:  # noqa: BLE001 — для тестов без yt-dlp
        interp = "interpret"
    return {
        "format": "ba/b",
        "writethumbnail": True,
        "restrictfilenames": False,
        "windowsfilenames": True,
        "postprocessors": [
            {"key": "MetadataParser", "when": "pre_process", "actions": [
                (interp, "%(artist,uploader,channel)s", "%(meta_artist)s"),
                (interp, "%(track,title)s", "%(meta_title)s"),
                (interp, "%(album,playlist_title|)s", "%(meta_album)s"),
            ]},
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": str(br)},
            {"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"},
            {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": False},
            {"key": "EmbedThumbnail", "already_have_thumbnail": True},
        ],
    }


def human_error(err: str) -> str:
    e = err.lower()
    if "drm" in e:
        return "🔒 Видео защищено DRM — скачать его нельзя."
    if "private" in e or "login" in e or "sign in" in e or "cookies" in e:
        return "🔐 Контент приватный или требует входа. Администратор может указать COOKIES_FILE."
    if "unsupported url" in e:
        return "🤷 Этот сайт не поддерживается."
    if "too big" in e or "too large" in e or "file is too big" in e or "request entity too large" in e:
        return "📦 Файл слишком большой для отправки в Telegram."
    if "geo" in e or "not available in your country" in e:
        return "🌍 Контент недоступен в регионе сервера."
    if "unavailable" in e or "404" in e or "removed" in e:
        return "❌ Видео недоступно или удалено."
    if "conversion failed" in e or "postprocessing" in e:
        return "⚠️ Ошибка слияния видео и аудио. Попробуйте другое качество или повторите позже."
    return "⚠️ Не удалось обработать ссылку: " + err[:300]


def parse_allowed(raw: str | None) -> set[int]:
    out = set()
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return out
