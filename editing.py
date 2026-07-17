"""
/editing clip grabber: turn a natural-language request like "max verstappen's
2023 british gp qualifying lap" into a YouTube download, filed into the right
C:\\Users\\aadiv\\Desktop\\Editing\\Clips\\<category> folder.

Flow: resolve the phrase to the top YouTube match (yt-dlp ytsearch), classify it
into one editing bucket with a cheap Gemini call (same pattern as proactive.py),
then download straight into that bucket's folder — no move needed afterward.

yt-dlp is imported lazily inside the worker so bridge.py can import this module
even before the dependency is installed.
"""
import os
import shutil
import time

import requests

from env_config import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
# Same cheap Flash-class model the rest of the project leads with.
CHEAP_MODEL = "gemini-3.1-flash-lite"

CLIPS_ROOT = os.getenv("EDITING_CLIPS_ROOT", r"C:\Users\aadiv\Desktop\Editing\Clips")
# Order matters only for display; "other" is the catch-all fallback.
CATEGORIES = ["Aerospace", "Cars", "F1", "Soccer", "other"]


def _gemini_url(model: str) -> str:
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"


def _call_cheap_gemini(prompt_text: str, max_tokens: int = 32) -> str:
    """One-shot Gemini call for the category pick — mirrors
    proactive._call_cheap_gemini, kept local so this module stays decoupled."""
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": max_tokens},
    }
    for _ in range(2):
        try:
            resp = requests.post(
                _gemini_url(CHEAP_MODEL), json=payload,
                headers={"Content-Type": "application/json"}, timeout=20,
            )
            if resp.status_code == 200:
                data = resp.json()
                candidate = (data.get("candidates") or [{}])[0]
                parts = candidate.get("content", {}).get("parts", [])
                return "".join(p.get("text", "") for p in parts if p.get("text")).strip()
        except requests.RequestException:
            pass
        time.sleep(1)
    return ""


def _classify(query: str, title: str) -> str:
    """Pick one CATEGORIES bucket for the clip. Falls back to 'other'."""
    prompt = (
        "You sort video clips into folders for a video editor's clip library. "
        "Pick exactly ONE category for the clip below.\n\n"
        "Categories:\n"
        "- Aerospace: planes, jets, rockets, spaceflight, aviation, airlines, SpaceX, NASA.\n"
        "- Cars: road/street cars, car reviews, automotive builds (NOT Formula 1).\n"
        "- F1: Formula 1 — grands prix, qualifying, onboards, F1 drivers or teams.\n"
        "- Soccer: football/soccer — matches, goals, skills, players, clubs.\n"
        "- other: anything that does not clearly fit the buckets above.\n\n"
        f"What was requested: {query}\n"
        f"Title of the matched video: {title}\n\n"
        "Respond with ONLY the single category word, nothing else."
    )
    answer = _call_cheap_gemini(prompt).strip().lower()
    for c in CATEGORIES:
        if c.lower() in answer:
            return c
    return "other"


def _ffmpeg_location():
    """Return a path yt-dlp can merge with (system ffmpeg, else the bundled
    imageio-ffmpeg binary), or None if neither is available."""
    exe = shutil.which("ffmpeg")
    if exe:
        return os.path.dirname(exe)
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


# YouTube bot-checks ("Sign in to confirm you're not a bot") this machine's
# IPv6 address; its IPv4 route is clean. Forcing the source to IPv4 is the
# whole fix — no cookies needed (and Edge's cookie DB is locked while the
# browser runs, so the cookies route can't even work here).
FORCE_IPV4 = {"source_address": "0.0.0.0"}


def _download(url: str, dest_dir: str):
    """Download `url` into dest_dir. Returns (info, final_path)."""
    import yt_dlp

    os.makedirs(dest_dir, exist_ok=True)
    ffloc = _ffmpeg_location()
    if ffloc:
        # Merge best 1080p H.264 video + audio into a single mp4 (needs ffmpeg).
        # vcodec^=avc1 excludes AV1/VP9 mp4 streams: Windows' built-in video
        # player can't decode those without an extra Store codec pack, and
        # fails with an opaque "Server execution failed" dialog instead of
        # a clear codec error.
        fmt = ("bestvideo[height<=1080][ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/"
               "bestvideo[height<=1080][vcodec^=avc1]+bestaudio/"
               "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
               "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best")
    else:
        # No ffmpeg: fall back to a progressive single-file stream (<=720p).
        fmt = "best[ext=mp4][vcodec^=avc1][height<=720]/best[ext=mp4][height<=720]/best[height<=720]/best"

    opts = {
        "outtmpl": os.path.join(dest_dir, "%(title).150B [%(id)s].%(ext)s"),
        "format": fmt,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "windowsfilenames": True,
        **FORCE_IPV4,
    }
    if ffloc:
        opts["ffmpeg_location"] = ffloc

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if info.get("entries"):
            info = info["entries"][0]
        path = None
        for rd in info.get("requested_downloads") or []:
            path = rd.get("filepath") or rd.get("_filename")
            if path:
                break
        if not path:
            path = ydl.prepare_filename(info)
    return info, path


def download_clip(query: str) -> dict:
    """Resolve → classify → download. Returns a bridge-shaped result dict."""
    query = (query or "").strip()
    if not query:
        return {"status": "error", "message": "Tell me what video to download first."}

    try:
        import yt_dlp
    except ImportError:
        return {"status": "error",
                "message": "yt-dlp isn't installed. Run: pip install yt-dlp imageio-ffmpeg"}

    try:
        # 1. Resolve the phrase (or URL) to the top YouTube match, no download yet.
        probe_opts = {
            "quiet": True, "no_warnings": True, "noplaylist": True,
            "default_search": "ytsearch1", "skip_download": True,
            **FORCE_IPV4,
        }
        with yt_dlp.YoutubeDL(probe_opts) as ydl:
            info = ydl.extract_info(query, download=False)
        if info.get("entries") is not None:
            entries = info.get("entries") or []
            if not entries:
                return {"status": "error", "message": f"No YouTube match found for “{query}”."}
            info = entries[0]

        title = info.get("title") or query
        url = info.get("webpage_url") or info.get("original_url") or query

        # 2. Which bucket does it belong in?
        category = _classify(query, title)
        dest_dir = os.path.join(CLIPS_ROOT, category)

        # 3. Download into that bucket.
        _, path = _download(url, dest_dir)

        fname = os.path.basename(path) if path else "(unknown file)"
        return {
            "status": "success",
            "output": f"Downloaded “{title}” → {category}\n{path}",
            "title": title,
            "category": category,
            "path": path,
            "filename": fname,
        }
    except Exception as exc:  # yt_dlp.utils.DownloadError and friends
        return {"status": "error", "message": f"Download failed: {exc}"}
