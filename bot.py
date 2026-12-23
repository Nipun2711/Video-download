import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import gdown
import requests
import yt_dlp
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

load_dotenv()

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("telegrab-bot")

CONFIG_PATH = Path(__file__).with_name("config.json")
with CONFIG_PATH.open("r", encoding="utf-8") as fh:
    CONFIG = json.load(fh)

PLATFORM_DOMAINS = {
    "terabox": (
        "terabox.com", "1024terabox.com", "1024tera.com", "teraboxapp.com",
        "teraboxlink.com", "terasharelink.com", "terafileshare.com",
        "teraboxurl.com", "freeterabox.com", "4funbox.com", "mirrobox.com",
        "nephobox.com", "momerybox.com",
    ),
    "gdrive": ("drive.google.com", "docs.google.com"),
    "dropbox": ("dropbox.com", "dl.dropboxusercontent.com"),
    "pixeldrain": ("pixeldrain.com",),
    "mediafire": ("mediafire.com",),
    "gofile": ("gofile.io",),
    "mega": ("mega.nz", "mega.co.nz"),
    "youtube": ("youtube.com", "youtu.be", "music.youtube.com"),
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com",),
    "facebook": ("facebook.com", "fb.watch"),
    "x": ("x.com", "twitter.com"),
    "reddit": ("reddit.com", "v.redd.it", "redd.it"),
    "pinterest": ("pinterest.com", "pin.it"),
    "threads": ("threads.net", "threads.com"),
    "dailymotion": ("dailymotion.com", "dai.ly"),
    "vimeo": ("vimeo.com",),
    "bilibili": ("bilibili.com", "b23.tv"),
    "twitch": ("twitch.tv", "clips.twitch.tv"),
    "streamable": ("streamable.com",),
    "vk": ("vk.com", "vk.ru", "vkvideo.ru"),
    "likee": ("likee.video",),
    "snapchat": ("snapchat.com",),
    "linkedin": ("linkedin.com",),
    "soundcloud": ("soundcloud.com",),
    "bandcamp": ("bandcamp.com",),
    "mixcloud": ("mixcloud.com",),
}

PENDING_LINKS: Dict[str, dict] = {}
USER_REQUEST_TIMES: Dict[int, deque] = defaultdict(deque)


def is_authorized(user_id: int) -> bool:
    if not CONFIG.get("adminOnlyMode", False):
        return True
    allowed = {str(uid) for uid in CONFIG.get("allowedUserIds", [])}
    return str(user_id) in allowed


def is_rate_limited(user_id: int) -> bool:
    limit = int(CONFIG.get("rateLimitPerMinute", 6))
    now = time.monotonic()
    bucket = USER_REQUEST_TIMES[user_id]
    while bucket and now - bucket[0] > 60.0:
        bucket.popleft()
    if len(bucket) >= limit:
        return True
    bucket.append(now)
    return False


def is_public_url(raw_url: str) -> Optional[str]:
    try:
        parsed = urlparse(raw_url.strip())
    except Exception:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    host = parsed.hostname.lower()
    if host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal")):
        return None
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return None
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return None
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return None
    return parsed.geturl()


def detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    for pid, domains in PLATFORM_DOMAINS.items():
        if any(host == d or host.endswith(f".{d}") for d in domains):
            return pid
    return "direct"


def cleanup_stale_links() -> None:
    cutoff = time.time() - 1800
    expired = [k for k, v in PENDING_LINKS.items() if v["created"] < cutoff]
    for k in expired:
        PENDING_LINKS.pop(k, None)


def build_format_keyboard(token: str) -> InlineKeyboardMarkup:
    rows = []
    video_buttons = [
        InlineKeyboardButton(f"MP4 {q}", callback_data=f"dl|{token}|v|{q}")
        for q in CONFIG.get("enabledVideoQualities", ["1080p", "720p", "480p"])
    ]
    if video_buttons:
        rows.append(video_buttons)

    audio_buttons = [
        InlineKeyboardButton(f"MP3 {b}k", callback_data=f"dl|{token}|a|{b}")
        for b in CONFIG.get("enabledAudioBitrates", ["320", "192", "128"])
    ]
    if audio_buttons:
        rows.append(audio_buttons)

    rows.append([InlineKeyboardButton("Cancel", callback_data=f"cancel|{token}")])
    return InlineKeyboardMarkup(rows)


def download_stream_to_file(url: str, dest_path: Path, max_bytes: int) -> Path:
    safe = is_public_url(url)
    if not safe:
        raise RuntimeError("Direct download URL was blocked for safety.")
    with requests.get(safe, stream=True, timeout=30, allow_redirects=True) as resp:
        resp.raise_for_status()
        total = 0
        with dest_path.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise RuntimeError("File exceeds Telegram upload size limit.")
                fh.write(chunk)
    return dest_path


def convert_to_mp3(input_path: Path, output_path: Path, bitrate: str) -> Path:
    safe_br = bitrate if bitrate in ("320", "192", "128") else "192"
    cmd = [
        "ffmpeg", "-y", "-i", str(input_path),
        "-vn", "-codec:a", "libmp3lame", "-b:a", f"{safe_br}k", "-ar", "44100",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return output_path


def resolve_terabox(url: str) -> tuple[str, str]:
    resolver = os.getenv("TERABOX_RESOLVER_URL", "").strip()
    if not resolver:
        raise RuntimeError("Set TERABOX_RESOLVER_URL in .env to download TeraBox links.")
    safe_resolver = is_public_url(resolver)
    if not safe_resolver:
        raise RuntimeError("Configured TERABOX_RESOLVER_URL is not a valid public URL.")
    resp = requests.get(safe_resolver, params={"url": url}, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    dl_url = data.get("downloadUrl") or data.get("download_url")
    if not dl_url or not is_public_url(dl_url):
        raise RuntimeError("Resolver did not return a valid public download URL.")
    title = str(data.get("title") or "TeraBox Media")[:100]
    return dl_url, title


def download_cloud_sync(url: str, platform_id: str, temp_dir: str, mode: str, spec: str) -> tuple[Path, str]:
    max_bytes = int(CONFIG.get("maxFileSizeMb", 48)) * 1024 * 1024
    temp_path = Path(temp_dir)
    title = f"{platform_id.title()} Media"
    raw_file = temp_path / "source.mp4"

    if platform_id == "dropbox":
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        query["dl"] = ["1"]
        direct_url = urlunparse(parsed._replace(query=urlencode(query, doseq=True)))
        download_stream_to_file(direct_url, raw_file, max_bytes)
        title = Path(parsed.path).name or "Dropbox Media"
    elif platform_id == "pixeldrain":
        m = re.search(r"/u/([a-zA-Z0-9]{4,24})", urlparse(url).path)
        if not m:
            raise RuntimeError("Invalid Pixeldrain file link.")
        file_id = m.group(1)
        download_stream_to_file(f"https://pixeldrain.com/api/file/{file_id}", raw_file, max_bytes)
        title = f"pixeldrain_{file_id}"
    elif platform_id == "gdrive":
        out = gdown.download(url, output=str(raw_file), quiet=True, fuzzy=True)
        if not out or not Path(out).exists():
            raise RuntimeError("Could not download public Google Drive file.")
        raw_file = Path(out)
        if raw_file.stat().st_size > max_bytes:
            raise RuntimeError("File exceeds Telegram upload size limit.")
        title = raw_file.stem[:100] or "Google Drive Media"
    elif platform_id == "terabox":
        direct_url, title = resolve_terabox(url)
        download_stream_to_file(direct_url, raw_file, max_bytes)
    else:
        raise RuntimeError(f"{platform_id} requires an external cloud adapter or resolver.")

    if mode == "a":
        mp3_out = temp_path / "output.mp3"
        convert_to_mp3(raw_file, mp3_out, spec)
        return mp3_out, title
    return raw_file, title


def download_media_sync(url: str, temp_dir: str, mode: str, spec: str) -> tuple[Path, str]:
    platform_id = detect_platform(url)
    if platform_id in ("terabox", "gdrive", "dropbox", "pixeldrain", "mediafire", "gofile", "mega"):
        return download_cloud_sync(url, platform_id, temp_dir, mode, spec)

    max_mb = int(CONFIG.get("maxFileSizeMb", 48))
    outtmpl = os.path.join(temp_dir, "media.%(ext)s")

    if mode == "a":
        bitrate = spec if spec in ("320", "192", "128") else CONFIG.get("defaultAudioBitrate", "192")
        postprocessors = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": bitrate,
            }
        ]
        if CONFIG.get("includeAudioMetadata", True):
            postprocessors.append({"key": "FFmpegMetadata"})
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": outtmpl,
            "noplaylist": True,
            "max_filesize": max_mb * 1024 * 1024,
            "quiet": True,
            "no_warnings": True,
            "postprocessors": postprocessors,
        }
    else:
        height = spec.replace("p", "") if spec in ("1080p", "720p", "480p", "360p") else "720"
        ydl_opts = {
            "format": f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={height}][ext=mp4]/best",
            "outtmpl": outtmpl,
            "merge_output_format": "mp4",
            "noplaylist": True,
            "max_filesize": max_mb * 1024 * 1024,
            "quiet": True,
            "no_warnings": True,
        }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = (info.get("title") or "Downloaded Media")[:100]

    files = [p for p in Path(temp_dir).iterdir() if p.is_file() and not p.name.endswith(".part")]
    if not files:
        raise RuntimeError("No media file was created.")
    return files[0], title


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not is_authorized(update.effective_user.id):
        await update.message.reply_text("This bot is restricted to approved users.")
        return
    await update.message.reply_text(CONFIG["welcomeMessage"])


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not is_authorized(update.effective_user.id):
        return
    await update.message.reply_text(CONFIG["helpMessage"])


async def cmd_settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not is_authorized(update.effective_user.id):
        return
    text = (
        f"{CONFIG['botDisplayName']}\n"
        f"Max file size: {CONFIG['maxFileSizeMb']} MB\n"
        f"Rate limit: {CONFIG['rateLimitPerMinute']}/min\n"
        f"Generic 1000+ sites: {'On' if CONFIG.get('allowGenericLinks', True) else 'Off'}\n"
        f"Video: {', '.join(CONFIG['enabledVideoQualities'])}\n"
        f"MP3: {', '.join(b + ' kbps' for b in CONFIG['enabledAudioBitrates'])}"
    )
    await update.message.reply_text(text)


async def handle_link_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    user_id = update.effective_user.id
    if not is_authorized(user_id):
        await update.message.reply_text("This bot is restricted to approved users.")
        return

    if is_rate_limited(user_id):
        await update.message.reply_text("Too many requests. Please wait a minute and try again.")
        return

    raw_text = (update.message.text or "").strip()
    candidate = next((part for part in raw_text.split() if part.startswith(("http://", "https://"))), "")
    safe_url = is_public_url(candidate) if candidate else None

    if not safe_url:
        await update.message.reply_text(CONFIG["unsupportedMessage"])
        return

    platform_id = detect_platform(safe_url)
    allowed_platforms = set(CONFIG.get("allowedPlatforms", []))
    allow_generic = bool(CONFIG.get("allowGenericLinks", True))
    if not allow_generic and platform_id not in allowed_platforms:
        await update.message.reply_text(CONFIG["unsupportedMessage"])
        return

    cleanup_stale_links()
    token = uuid.uuid4().hex[:10]
    PENDING_LINKS[token] = {"url": safe_url, "user_id": user_id, "created": time.time()}

    await update.message.reply_text(
        f"Detected {platform_id.title()} link.\nChoose download format / ডাউনলোড ফরম্যাট নির্বাচন করুন:",
        reply_markup=build_format_keyboard(token),
    )


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()

    parts = query.data.split("|")
    if parts[0] == "cancel" and len(parts) == 2:
        PENDING_LINKS.pop(parts[1], None)
        await query.edit_message_text("Cancelled.")
        return

    if parts[0] != "dl" or len(parts) != 4:
        return

    _, token, mode, spec = parts
    entry = PENDING_LINKS.pop(token, None)
    if not entry:
        await query.edit_message_text("This link expired. Please paste it again.")
        return

    if query.from_user and entry["user_id"] != query.from_user.id:
        await query.edit_message_text("Only the sender of the link can select its format.")
        return

    await query.edit_message_text(CONFIG["processingMessage"])

    temp_dir = tempfile.mkdtemp(prefix="telegrab_")
    max_bytes = int(CONFIG.get("maxFileSizeMb", 48)) * 1024 * 1024

    try:
        file_path, title = await context.application.run_in_threadpool(
            download_media_sync, entry["url"], temp_dir, mode, spec
        )

        size_bytes = file_path.stat().st_size
        if size_bytes > max_bytes:
            await query.edit_message_text(CONFIG["sizeLimitMessage"])
            return

        with file_path.open("rb") as media_fh:
            if mode == "a":
                await query.message.reply_audio(audio=media_fh, title=title, caption=title)
            else:
                await query.message.reply_video(
                    video=media_fh,
                    caption=title,
                    supports_streaming=True,
                )

        await query.delete_message()
    except Exception as exc:
        logger.exception("Download failed: %s", exc)
        await query.edit_message_text(f"Download failed: {str(exc)[:220]}")
    finally:
        if CONFIG.get("deleteTempFilesImmediately", True):
            shutil.rmtree(temp_dir, ignore_errors=True)


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set. Add it to your .env file.")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("settings", cmd_settings))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link_message))
    app.add_handler(CallbackQueryHandler(handle_callback))

    logger.info("Starting %s (@%s)...", CONFIG["botDisplayName"], CONFIG["botUsername"])
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
