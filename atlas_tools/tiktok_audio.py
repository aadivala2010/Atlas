"""
TikTok/edit-audio finder: downloads the audio track from a direct TikTok
video link into Editing\\Audios.

TikTok's hashtag/sound/search extractors are broken upstream in yt-dlp
(tiktok:tag and tiktok:sound are both marked non-working, and the anonymous
tiktok.com/search page ships no embedded results — confirmed by hand before
writing this). So a plain phrase instead falls back to a YouTube search,
which is where trend audio like this usually ends up re-uploaded anyway.
"""
import os
import re

from env_config import load_dotenv

load_dotenv()

AUDIO_ROOT = os.getenv("EDITING_AUDIOS_ROOT", r"C:\Users\aadiv\Desktop\Editing\Audios")
TIKTOK_URL_RE = re.compile(r"(?:https?://)?(?:www\.|vm\.|vt\.)?tiktok\.com/", re.IGNORECASE)


def _ffmpeg_location():
    """Same lookup as editing.py: system ffmpeg, else bundled imageio-ffmpeg."""
    import shutil
    exe = shutil.which("ffmpeg")
    if exe:
        return os.path.dirname(exe)
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _base_opts():
    os.makedirs(AUDIO_ROOT, exist_ok=True)
    ffloc = _ffmpeg_location()
    opts = {
        "outtmpl": os.path.join(AUDIO_ROOT, "%(title).100B [%(id)s].%(ext)s"),
        "format": "bestaudio/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "windowsfilenames": True,
        "ignoreerrors": True,
    }
    if ffloc:
        # Extract to mp3 so every clip lands in one consistent format
        # regardless of whether it came from TikTok (m4a) or YouTube (webm/m4a).
        opts["ffmpeg_location"] = ffloc
        opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }]
    return opts


def _download(source: str, count: int) -> list:
    import yt_dlp

    opts = _base_opts()
    opts["playlistend"] = count
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(source, download=True)
    entries = (info or {}).get("entries")
    if entries is None and info:
        entries = [info]
    titles = []
    for entry in entries or []:
        if entry:
            titles.append(entry.get("title") or entry.get("id") or "clip")
    return titles


def find_tiktok_audio(query: str, count: int = 3) -> dict:
    query = (query or "").strip()
    if not query:
        return {"status": "error", "message": "Tell me a TikTok link, or what edit audio to look for, first."}

    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        return {"status": "error", "message": "yt-dlp isn't installed. Run: pip install yt-dlp imageio-ffmpeg"}

    count = max(1, min(int(count or 3), 5))
    is_direct_link = bool(TIKTOK_URL_RE.search(query))

    try:
        if is_direct_link:
            titles = _download(query, count)
            via = "TikTok"
        else:
            titles = _download(f"ytsearch{count}:{query} edit audio", count)
            via = "YouTube (TikTok search isn't available without login)"
    except Exception as exc:  # yt_dlp.utils.DownloadError and friends
        return {"status": "error", "message": f"Download failed: {exc}"}

    if not titles:
        return {"status": "error", "message": f"No audio found for “{query}”. Try pasting a direct TikTok link instead."}

    listing = "\n".join(f"- {t}" for t in titles)
    return {
        "status": "success",
        "output": f"Downloaded {len(titles)} clip(s) via {via} → {AUDIO_ROOT}\n{listing}",
        "count": len(titles),
        "titles": titles,
        "folder": AUDIO_ROOT,
        "source": via,
    }


TOOL_SPEC = {
    "name": "find_tiktok_audio",
    "description": (
        "Download audio for a TikTok edit/trend sound into Editing\\Audios. "
        "Give it a direct TikTok video link to pull that clip's audio exactly. "
        "TikTok has no working anonymous search or hashtag lookup (yt-dlp's "
        "tiktok:tag/tiktok:sound extractors are broken upstream), so a plain "
        "phrase like 'f14 edit audio' instead searches YouTube for matching "
        "edit-audio uploads and downloads those. Use this for requests like "
        "'find f14 edit audios from tiktok' or 'grab that tiktok sound'."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "A direct TikTok video URL, or a plain description of the edit audio to find (e.g. 'f14 edit audio').",
            },
            "count": {
                "type": "integer",
                "description": "How many clips to download when searching (default 3, max 5). Ignored for a direct TikTok link.",
            },
        },
        "required": ["query"],
    },
}


def run(data: dict) -> dict:
    return find_tiktok_audio(data.get("query", ""), data.get("count", 3))
