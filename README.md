# TeleGrab Media Bot (@telegrab_media_bot)

Telegram bot that downloads **MP4 video** or **MP3 audio** from pasted links across **cloud-sharing hosts (TeraBox, Google Drive, Dropbox, Pixeldrain, MediaFire, Gofile)** and **1,000+ social/video/audio sites** using **python-telegram-bot + yt-dlp + gdown + ffmpeg**.

## Configured Settings
- Allowed video qualities: 1080p, 720p, 480p
- Allowed MP3 bitrates: 320 kbps, 192 kbps, 128 kbps
- Max upload size: 50 MB (safe for Telegram Bot API 50 MB limit)
- Rate limit: 60 requests / minute per user
- Generic yt-dlp mode (1,000+ sites): Enabled
- Enabled named platforms: 8

## Step 1: Get a Bot Token from @BotFather
1. Open Telegram and search for **@BotFather**
2. Send `/newbot`
3. Enter your bot name (`TeleGrab Media Bot`) and username (`telegrab_media_bot`)
4. Copy the generated API token and save it as `TELEGRAM_BOT_TOKEN` in `.env`

## Step 2: Optional TeraBox Resolver Setup
For TeraBox mirror links (`terabox.com`, `1024terabox.com`, `teraboxapp.com`, `4funbox.com`, etc.), set `TERABOX_RESOLVER_URL` in `.env` to your own compatible resolver endpoint returning JSON:
```json
{
  "downloadUrl": "https://direct-media-host/file.mp4",
  "title": "Sample Video.mp4"
}
```
Google Drive (public links), Dropbox (`?dl=1`), Pixeldrain (`/u/<id>`), direct MP4/MP3 links, and all `yt-dlp` platforms work immediately without any extra env var.

## Step 3: Run Locally
```bash
cp .env.example .env
# Edit .env and paste TELEGRAM_BOT_TOKEN
pip install -r requirements.txt
python bot.py
```

## Step 4: Deploy with Docker (Render / Railway / VPS)
```bash
docker build -t telegrab-bot .
docker run -d --restart unless-stopped -e TELEGRAM_BOT_TOKEN=YOUR_TOKEN telegrab-bot
```

## বাংলায় সংক্ষিপ্ত নির্দেশনা
1. Telegram-এ **@BotFather** খুলে `/newbot` পাঠিয়ে একটি টোকেন নিন।
2. `.env.example` ফাইলটি `.env` নামে কপি করে `TELEGRAM_BOT_TOKEN=` এর পর আপনার টোকেন বসান।
3. **TeraBox** লিংকের জন্য চাইলে আপনার নিজস্ব resolver API URL `TERABOX_RESOLVER_URL=` এ বসাতে পারেন।
4. **Google Drive, Dropbox, Pixeldrain, YouTube, TikTok, Instagram, Facebook, Reddit, Pinterest** সহ 1,000+ সাইটের পাবলিক লিংক সরাসরি কাজ করবে।

*Generated with TeleGrab Studio.*
