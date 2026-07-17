"""
ATLAS Bridge v2.0 - Final Version
Full PC Control, Better File/Folder Finding
"""

import os, subprocess, smtplib, imaplib, email, shutil, re, base64, json, time, webbrowser, ctypes, ctypes.wintypes, io
import asyncio, threading, zipfile, uuid, hashlib
import importlib.util
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
import requests
from pathlib import Path
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
import mimetypes

# ── Win32 helpers for wallpaper mode ──────────────────────────────────────────
_user32 = ctypes.windll.user32
_saved_wallpaper_path = ""

def _get_current_wallpaper():
    buf = ctypes.create_unicode_buffer(260)
    _user32.SystemParametersInfoW(0x0073, 260, buf, 0)  # SPI_GETDESKWALLPAPER
    return buf.value

def _restore_wallpaper(path):
    _user32.SystemParametersInfoW(0x0014, 0, path, 0x03)  # SPI_SETDESKWALLPAPER, SPIF_UPDATEINIFILE|SPIF_SENDCHANGE

def _find_workerw():
    """Return the HWND of the WorkerW that sits below desktop icons.
    (Pre-24H2 layout only — the 24H2 Progman-child layout is handled directly
    in set_wallpaper_mode, where Atlas must sit ABOVE SHELLDLL_DefView or the
    icons layer eats all input.)"""
    result = ctypes.wintypes.HWND(0)

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    def _enum(hwnd, _):
        # WorkerW is the top-level window whose immediate child is SHELLDLL_DefView
        if _user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None):
            # The WorkerW we want is the NEXT sibling of this one
            next_ww = _user32.FindWindowExW(None, hwnd, "WorkerW", None)
            if next_ww:
                result.value = next_ww
        return True

    _user32.EnumWindows(_enum, 0)
    return result.value

# 24H2 bottom-pin mode: clicking Atlas activates it, and activation raises a
# top-level window — this thread pushes it back to the bottom band so it keeps
# behaving like a wallpaper. NOACTIVATE, so focus (typing) is never disturbed.
_wallpaper_bottom_hwnd = 0

def _bottom_enforcer():
    import time as _t
    while True:
        hwnd = _wallpaper_bottom_hwnd
        if hwnd and _user32.IsWindow(hwnd):
            _user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0013)  # HWND_BOTTOM, NOMOVE|NOSIZE|NOACTIVATE
        _t.sleep(0.7)

import threading as _threading
_threading.Thread(target=_bottom_enforcer, daemon=True).start()

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import edge_tts
import io
from faster_whisper import WhisperModel

import pyautogui
from ddgs import DDGS
from env_config import load_dotenv

# ── Optional imports ──────────────────────────────────────────────────────────
try:
    from docx import Document as DocxDocument
    HAS_DOCX = True
except ImportError:
    HAS_DOCX = False

try:
    import pypdf
    HAS_PDF = True
except ImportError:
    HAS_PDF = False

try:
    import openpyxl
    HAS_XLSX = True
except ImportError:
    HAS_XLSX = False

try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except ImportError:
    HAS_BS4 = False

try:
    import pyperclip
    HAS_CLIPBOARD = True
except ImportError:
    HAS_CLIPBOARD = False

try:
    import pygetwindow as gw
    HAS_GW = True
except ImportError:
    HAS_GW = False

try:
    from send2trash import send2trash
    HAS_TRASH = True
except ImportError:
    HAS_TRASH = False

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

try:
    import pytesseract
    from PIL import Image
    HAS_OCR = True
except ImportError:
    HAS_OCR = False

try:
    from win10toast import ToastNotifier
    HAS_TOAST = True
except ImportError:
    HAS_TOAST = False

try:
    from playwright.async_api import async_playwright
    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False

try:
    from pycaw.pycaw import AudioUtilities
    HAS_PYCAW = True
except ImportError:
    HAS_PYCAW = False

# ── Configuration ─────────────────────────────────────────────────────────────
load_dotenv()

EMAIL_ADDRESS   = os.getenv("EMAIL_ADDRESS") or os.getenv("ATLAS_EMAIL", "")
EMAIL_PASSWORD  = os.getenv("EMAIL_PASSWORD") or os.getenv("ATLAS_PASSWORD", "")
HOME_BASE       = os.getenv("HOME_BASE", str(Path(__file__).resolve().parent))

# ── Notification center store ─────────────────────────────────────────────────
# One in-memory feed the island's bell panel reads. Everything noteworthy
# funnels through _notify(): finished background jobs, fired reminders,
# proactive check-ins / background-task results, new emails, and external
# pushes (POST /api/notify — Claude Code hooks use this). In-memory only:
# history resets with the bridge, same policy as the proactive queue.
# Defined this early because the reminder worker thread (started at import
# time below) calls it.
_notifications: list = []  # newest first: {id, ts, source, title, body, read}
_notif_lock = threading.Lock()

def _notify(source, title, body=""):
    with _notif_lock:
        _notifications.insert(0, {
            "id": uuid.uuid4().hex[:8], "ts": time.time(), "source": source,
            "title": str(title)[:140], "body": str(body)[:300], "read": False,
        })
        del _notifications[100:]
USER_ROOT       = os.getenv("USER_ROOT", str(Path.home()))

# ── Logging ─────────────────────────────────────────────────────────────────
# Every tool call gets one line (action, args, status, duration) so a failure
# can be diagnosed after the fact instead of only existing in a scrolled-away
# console. Rotates at 2MB so it never grows unbounded.
import logging
from logging.handlers import RotatingFileHandler

_log = logging.getLogger("atlas")
_log.setLevel(logging.INFO)
_log_handler = RotatingFileHandler(
    os.path.join(HOME_BASE, "atlas.log"), maxBytes=2_000_000, backupCount=2, encoding="utf-8")
_log_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
_log.addHandler(_log_handler)

# ── Self-expanding toolkit ─────────────────────────────────────────────────────
import tool_plugins
import tool_builder
tool_plugins.load_all()  # scan atlas_tools/ once at startup; /reload rescans

BLOCKED_PATHS = [r"C:\Windows", r"C:\Program Files", r"C:\Program Files (x86)"]

def is_safe_path(path):
    p = path.lower().replace("/", "\\")
    for blocked in BLOCKED_PATHS:
        if p.startswith(blocked.lower()):
            return False
    return True

# Relative paths starting with a known user folder ("Desktop\notes.txt") mean
# the user's Desktop, not HOME_BASE\Desktop — the LLM phrases paths this way
# constantly, and resolving them into the project folder silently puts files
# in the wrong place.
_KNOWN_FOLDERS = {"desktop", "documents", "downloads", "pictures", "videos", "music"}

def resolve_path(path):
    if os.path.isabs(path):
        return path
    first, _, rest = path.replace("/", "\\").partition("\\")
    if first.lower() in _KNOWN_FOLDERS:
        return os.path.join(USER_ROOT, first.capitalize(), rest)
    return os.path.join(HOME_BASE, path)

# ── Bounded deep search (open_app / open_folder fallback) ─────────────────────
# A profile that contains a dev project (e.g. this one, with a multi-thousand-
# file .venv sitting on the Desktop) can make an unbounded os.walk of USER_ROOT
# take minutes, freezing whatever called it. These directory NAMES are pruned
# from traversal entirely (not just skipped) so os.walk never descends into
# them, and a hard time budget guarantees a caller never waits past `timeout`
# seconds even on a huge profile.
_DEEP_SEARCH_SKIP_DIRNAMES = {
    "node_modules", ".venv", "venv", ".git", "__pycache__", "$recycle.bin",
}
_DEEP_SEARCH_SKIP_SUBSTR = (
    "\\windows\\", "\\system32", "\\programdata\\",
    "\\appdata\\local\\", "\\appdata\\roaming\\npm", "\\temp\\", "\\tmp\\",
)

def _deep_search(root, match_file=None, match_dir=None, timeout=8.0):
    """Bounded, pruned os.walk. match_file(name)/match_dir(name) are predicates.
    Returns ("dir"|"file", full_path) for the first match — dirs checked before
    files at each level, matching the original unbounded-search behavior this
    replaces — or None if nothing matches within `timeout` seconds."""
    deadline = time.time() + timeout
    for dirpath, dirnames, filenames in os.walk(root):
        if time.time() > deadline:
            break
        dl = "\\" + dirpath.lower() + "\\"
        if any(s in dl for s in _DEEP_SEARCH_SKIP_SUBSTR):
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d.lower() not in _DEEP_SEARCH_SKIP_DIRNAMES]
        if match_dir:
            for d in dirnames:
                if match_dir(d):
                    return ("dir", os.path.join(dirpath, d))
        if match_file:
            for f in filenames:
                if match_file(f):
                    return ("file", os.path.join(dirpath, f))
    return None

# ── search_web fallback ──────────────────────────────────────────────────────
def _bing_fallback(query: str) -> list[str]:
    """Blocking — call via asyncio.to_thread. Used only when DDGS errors or
    returns nothing (it rate-limits aggressively in practice)."""
    resp = requests.get(
        "https://www.bing.com/search", params={"q": query}, timeout=10,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    soup = BeautifulSoup(resp.text, "html.parser")
    out = []
    for li in soup.select("li.b_algo")[:5]:
        a = li.find("h2")
        p = li.find("p")
        link = a.find("a") if a else None
        if not (a and link):
            continue
        out.append(f"RESULT: {a.get_text(' ', strip=True)}\n{p.get_text(' ', strip=True) if p else ''}\n{link.get('href', '')}")
    return out

# ── Installed-app index (open_app) ────────────────────────────────────────────
# Windows already maintains an index of every installed app (Start Menu
# shortcuts + the modern Get-StartApps list) — walk it once instead of hand
# -maintaining an alias map that inevitably goes stale (the old hardcoded
# Claude Windows-Store path is a version-pinned example of exactly that).
_app_index: dict = {}   # lowercase display name -> {"kind": "lnk"|"appid", "target": str, "name": str}
APP_INDEX_PATH = os.path.join(HOME_BASE, "atlas_app_index.json")

def _build_app_index():
    global _app_index
    idx = {}
    start_menus = [
        os.path.join(USER_ROOT, r"AppData\Roaming\Microsoft\Windows\Start Menu\Programs"),
        r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs",
    ]
    for sm in start_menus:
        if not os.path.isdir(sm):
            continue
        for dirpath, _dirs, files in os.walk(sm):
            for f in files:
                if f.lower().endswith(".lnk"):
                    disp = os.path.splitext(f)[0]
                    idx.setdefault(disp.lower(), {"kind": "lnk", "target": os.path.join(dirpath, f), "name": disp})
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-StartApps | ForEach-Object { $_.Name + '|' + $_.AppID }"],
            capture_output=True, text=True, timeout=30)
        for line in (out.stdout or "").splitlines():
            name, _, appid = line.partition("|")
            if name and appid:
                idx.setdefault(name.strip().lower(), {"kind": "appid", "target": appid.strip(), "name": name.strip()})
    except Exception as e:
        print(f"[app_index] Get-StartApps failed: {e}")
    _app_index = idx
    try:
        with open(APP_INDEX_PATH, "w", encoding="utf-8") as f:
            json.dump(idx, f)
    except OSError:
        pass

def _load_app_index():
    global _app_index
    try:
        with open(APP_INDEX_PATH, "r", encoding="utf-8") as f:
            _app_index = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    threading.Thread(target=_build_app_index, daemon=True).start()  # refresh in background

_load_app_index()

def _launch_from_index(entry):
    if entry["kind"] == "lnk":
        os.startfile(entry["target"])
    else:
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + entry["target"]])

# Real per-app icons for the search panel (ExtractIconEx resolves a .lnk's
# icon the same way Explorer does — no need to resolve the shortcut target
# first). Cached in-process since GDI extraction isn't free and the same
# handful of apps get re-queried on every keystroke of a search.
_icon_cache: dict = {}

def _extract_icon_b64(path, size=32):
    if path in _icon_cache:
        return _icon_cache[path]
    result = None
    try:
        import win32gui, win32ui
        from win32com.shell import shell, shellcon
        from PIL import Image
        # SHGetFileInfo (not ExtractIconEx) is what actually resolves a .lnk's
        # icon — ExtractIconEx only reads icon resources embedded in the file
        # itself, and a shortcut file has none; the icon is a reference shell32
        # has to follow.
        _, info = shell.SHGetFileInfo(path, 0, shellcon.SHGFI_ICON | shellcon.SHGFI_LARGEICON)
        hicon = info[0]
        if hicon:
            try:
                hdc = win32ui.CreateDCFromHandle(win32gui.GetDC(0))
                hbmp = win32ui.CreateBitmap()
                hbmp.CreateCompatibleBitmap(hdc, size, size)
                hdc_mem = hdc.CreateCompatibleDC()
                hdc_mem.SelectObject(hbmp)
                hdc_mem.DrawIcon((0, 0), hicon)
                info = hbmp.GetInfo()
                bits = hbmp.GetBitmapBits(True)
                img = Image.frombuffer("RGBA", (info["bmWidth"], info["bmHeight"]), bits, "raw", "BGRA", 0, 1)
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                result = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
            finally:
                win32gui.DestroyIcon(hicon)
    except Exception:
        result = None
    _icon_cache[path] = result
    return result

def _extract_appid_icon_b64(appid, size=32):
    """Store/UWP apps have no .lnk to pull an icon from — their icon lives in
    the AppX package and is only reachable through the shell item for
    'shell:AppsFolder\\{appid}'. pywin32 doesn't wrap IShellItemImageFactory,
    so this is the raw COM call (vtable slot 3 = GetImage)."""
    key = "appid:" + appid
    if key in _icon_cache:
        return _icon_cache[key]
    result = None
    try:
        import uuid as _uuid
        import pythoncom, win32gui, win32ui
        from PIL import Image
        # Runs on asyncio worker threads — COM must be initialized per-thread
        # or SHCreateItemFromParsingName fails silently.
        pythoncom.CoInitialize()

        class _GUID(ctypes.Structure):
            _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16),
                        ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]

        u = _uuid.UUID("bcc18b79-ba16-442f-80c4-8a59c30c463b")  # IID_IShellItemImageFactory
        iid = _GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))

        class _SIZE(ctypes.Structure):
            _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

        ptr = ctypes.c_void_p()
        hr = ctypes.windll.shell32.SHCreateItemFromParsingName(
            ctypes.c_wchar_p("shell:AppsFolder\\" + appid), None, ctypes.byref(iid), ctypes.byref(ptr))
        if hr == 0 and ptr:
            vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            get_image = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, _SIZE, ctypes.c_int,
                ctypes.POINTER(ctypes.wintypes.HBITMAP))(vtbl[3])
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
            hbmp = ctypes.wintypes.HBITMAP()
            try:
                if get_image(ptr, _SIZE(size, size), 0, ctypes.byref(hbmp)) == 0 and hbmp.value:
                    bmp = win32ui.CreateBitmapFromHandle(hbmp.value)
                    binfo = bmp.GetInfo()
                    bits = bmp.GetBitmapBits(True)
                    img = Image.frombuffer("RGBA", (binfo["bmWidth"], binfo["bmHeight"]), bits, "raw", "BGRA", 0, 1)
                    buf = io.BytesIO()
                    img.save(buf, format="PNG")
                    result = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
                    win32gui.DeleteObject(hbmp.value)
            finally:
                release(ptr)
    except Exception:
        result = None
    _icon_cache[key] = result
    return result

# ── FastAPI app ───────────────────────────────────────────────────────────────
app = FastAPI()

# Captured on startup so _reminder_worker (a plain sync thread, not a coroutine)
# can hand a fired routine's action off to agent.run_background_goal via
# asyncio.run_coroutine_threadsafe — the standard way to call async code from a
# background thread.
_main_loop: "asyncio.AbstractEventLoop | None" = None

@app.on_event("startup")
async def _capture_main_loop():
    global _main_loop
    _main_loop = asyncio.get_running_loop()

# Only the Atlas client may call this API from a browser context. Binding to
# 127.0.0.1 does NOT stop a malicious website in your browser from POSTing to
# localhost:5000 (the browser itself is local) — and this API can run shell
# commands. Requests from other pages carry their Origin header; reject them.
# "null" / "file://" is the Origin the packaged Electron app sends when loading
# dist/index.html from disk; requests with no Origin come from local processes
# (the Electron main process, telegram_relay, curl), which is fine.
_ALLOWED_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173", "null", "file://"]

@app.middleware("http")
async def _reject_foreign_origins(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and origin not in _ALLOWED_ORIGINS:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=403, content={"status": "error", "message": "Origin not allowed"})
    return await call_next(request)

app.add_middleware(CORSMiddleware, allow_origins=_ALLOWED_ORIGINS, allow_methods=["*"], allow_headers=["*"])

class CommandRequest(BaseModel):
    action: str
    data: dict

# ── Gemini LLM proxy ──────────────────────────────────────────────────────────
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
# Per Aadi's standing rule: ONE model only, gemini-3.1-flash-lite — no other
# model anywhere, no fallback chain. Kept as a single-item list so the existing
# for-loop retry logic (429/5xx backoff) still works unchanged.
_GEMINI_MODELS = ["gemini-3.1-flash-lite"]

# ── UI Automation: text-only "eyes" and "hands" for computer use ──────────────
# All pywinauto/UIA work runs on ONE dedicated worker thread:
# - pywinauto's first import takes seconds; deferring it to the executor
#   initializer keeps bridge boot fast and never blocks the event loop.
# - A single worker serializes UIA access (concurrent tree walks misbehave)
#   and keeps all COM objects on the thread that created them.
_uia_executor = None
_uia_desktop = None

_UIA_MAX_ELEMENTS = 60      # controls listed per inspect_ui call (token budget)
_UIA_MAX_CHARS = 2500
_UIA_TIME_BUDGET = 4.0      # seconds per tree walk before returning partial
_UIA_SKIP_UNNAMED = {"Pane", "Group", "Custom", "GroupBox", "Header"}

def _uia_init():
    global _uia_desktop
    from pywinauto import Desktop
    _uia_desktop = Desktop(backend="uia")

def _run_uia(fn, *args):
    global _uia_executor
    if importlib.util.find_spec("pywinauto") is None:
        async def _err():
            return {"status": "error", "message": "pywinauto not installed. Run: pip install pywinauto"}
        return _err()
    if _uia_executor is None:
        _uia_executor = ThreadPoolExecutor(max_workers=1, initializer=_uia_init)
    return asyncio.get_running_loop().run_in_executor(_uia_executor, fn, *args)

def _uia_find_window(title):
    """Resolve one top-level UIA window: exact > ci exact > ci substring.
    Empty title = active window. Returns (wrapper, error_message)."""
    t = (title or "").strip()
    if not t and HAS_GW:
        try:
            aw = gw.getActiveWindow()
            if aw:
                t = aw.title
        except Exception:
            pass
    if not t:
        return None, "No window title given and no active window."
    wins = [w for w in _uia_desktop.windows() if (w.window_text() or "").strip()]
    matches = [w for w in wins if w.window_text() == t] \
        or [w for w in wins if w.window_text().lower() == t.lower()] \
        or [w for w in wins if t.lower() in w.window_text().lower()]
    if not matches:
        return None, f"No window with title containing '{t}'. Use manage_windows list_all to see open windows."
    titles = sorted({w.window_text() for w in matches})
    if len(titles) > 1:
        return None, f"Multiple windows match '{t}': " + "; ".join(f"'{x}'" for x in titles[:6]) + ". Give a more specific title."
    return matches[0], None

def _uia_walk(wnd):
    """BFS the control tree with node/time caps so huge trees (browsers,
    Electron apps) can't hang the worker."""
    deadline = time.time() + _UIA_TIME_BUDGET
    queue = list(wnd.children())
    visited = 0
    while queue and visited < 500 and time.time() < deadline:
        el = queue.pop(0)
        visited += 1
        try:
            queue.extend(el.children())
        except Exception:
            pass
        yield el

def _inspect_ui_sync(title, name_filter):
    wnd, err = _uia_find_window(title)
    if err:
        return {"status": "error", "message": err}
    r = wnd.rectangle()
    lines = [f'WINDOW "{wnd.window_text()}" ({r.left},{r.top} {r.width()}x{r.height()})']
    flt = (name_filter or "").strip().lower()
    shown, total_chars, truncated = 0, len(lines[0]), False
    for el in _uia_walk(wnd):
        try:
            if not el.is_visible():
                continue
            name = (el.window_text() or "").strip().replace("\n", " ")
            ct = el.element_info.control_type or "Control"
        except Exception:
            continue
        if not name and ct in _UIA_SKIP_UNNAMED:
            continue
        if flt and flt not in name.lower():
            continue
        try:
            p = el.rectangle().mid_point()
        except Exception:
            continue
        flags = ""
        try:
            if not el.is_enabled():
                flags += " [disabled]"
            if el.has_keyboard_focus():
                flags += " [focused]"
        except Exception:
            pass
        line = f'{ct} "{name[:60]}" ({p.x},{p.y}){flags}'
        lines.append(line)
        shown += 1
        total_chars += len(line) + 1
        if shown >= _UIA_MAX_ELEMENTS or total_chars > _UIA_MAX_CHARS:
            truncated = True
            break
    out = "\n".join(lines)
    if truncated:
        out += "\n... (more controls not shown - pass filter to narrow)"
    return {"status": "success", "output": out}

def _click_element_sync(name, title, control_type, index):
    target = (name or "").strip()
    if not target:
        return {"status": "error", "message": "No element name given."}
    wnd, err = _uia_find_window(title)
    if err:
        return {"status": "error", "message": err}
    try:
        wnd.set_focus()
        time.sleep(0.2)
    except Exception:
        pass
    tl = target.lower()
    exact, partial = [], []
    for el in _uia_walk(wnd):
        try:
            if not el.is_visible() or not el.is_enabled():
                continue
            nm = (el.window_text() or "").strip()
            ct = el.element_info.control_type or "Control"
        except Exception:
            continue
        if control_type and ct.lower() != control_type.lower():
            continue
        if nm.lower() == tl:
            exact.append((el, nm, ct))
        elif tl in nm.lower():
            partial.append((el, nm, ct))
    pool = exact or partial
    if not pool:
        return {"status": "error", "message": f"No control named '{target}' in '{wnd.window_text()}'. Call inspect_ui to see what is actually there."}
    if len(pool) > 1 and index is None:
        listing = "; ".join(f"[{i}] {m[2]} '{m[1]}'" for i, m in enumerate(pool[:8]))
        return {"status": "error", "message": f"{len(pool)} controls match '{target}': {listing}. Re-call with index (0-based) or control_type."}
    if index is not None and not (0 <= index < len(pool)):
        return {"status": "error", "message": f"index {index} out of range - only {len(pool)} matches."}
    el, nm, ct = pool[index or 0]
    p = el.rectangle().mid_point()
    el.click_input()
    return {"status": "success", "message": f"Clicked {ct} '{nm}' at ({p.x},{p.y}) in window '{wnd.window_text()}'"}

def _resolve_window(title):
    """Find one pygetwindow window: exact > ci exact > ci substring.
    Returns (window, None) or (None, error_message)."""
    wins = [w for w in gw.getAllWindows() if (w.title or "").strip()]
    t = title.strip()
    matches = [w for w in wins if w.title == t] \
        or [w for w in wins if w.title.lower() == t.lower()] \
        or [w for w in wins if t.lower() in w.title.lower()]
    if not matches:
        return None, f"No window with title containing '{title}'. Use manage_windows list_all to see open windows."
    titles = sorted({w.title for w in matches})
    if len(titles) > 1:
        return None, f"Multiple windows match '{title}': " + "; ".join(f"'{x}'" for x in titles[:6]) + ". Give a more specific title."
    return matches[0], None

def _confirm_new_window(app_name, before_titles, result):
    """After open_app claims success, poll ~5s for a window that wasn't there
    before and report the truth - a launch command going through is NOT the
    same as the app actually being open."""
    name = (app_name or "").strip().lower()
    deadline = time.time() + 5.0
    first_fresh = None
    while time.time() < deadline:
        try:
            now = [t for t in gw.getAllTitles() if t.strip()]
        except Exception:
            return result
        # A window whose title matches the app name is the real signal; any
        # other "fresh" title (e.g. an unrelated window retitling itself) is
        # only a last-resort guess reported at timeout.
        named = next((t for t in now if name and name in t.lower()), None)
        if named:
            result["message"] = (result.get("message") or "") + f" Window open: '{named}'."
            return result
        fresh = [t for t in now if t not in before_titles]
        if fresh and first_fresh is None:
            first_fresh = fresh[0]
        time.sleep(0.25)
    if first_fresh:
        result["message"] = (result.get("message") or "") + f" A new window appeared: '{first_fresh}' (title does not match the app name - verify it is the right one)."
    else:
        result["message"] = (result.get("message") or "") + " WARNING: launch was issued but no window appeared within 5s - do not tell Aadi it is open until manage_windows list_all shows it."
    return result

# Persistent Playwright browser state
_pw_instance = None
_pw_browser = None
_pw_page = None
_pw_attached = False  # True when _pw_browser is Aadi's real Chrome (CDP), not a launched one

# ── Reminders ─────────────────────────────────────────────────────────────────
# Persisted to disk so a bridge restart doesn't silently drop pending
# reminders. Still fired as a toast notification by a background thread
# polling every 5s.
_reminders = []
_reminders_lock = threading.Lock()
REMINDERS_PATH = os.path.join(HOME_BASE, "atlas_reminders.json")

def _load_reminders():
    try:
        with open(REMINDERS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []

def _save_reminders():
    try:
        with open(REMINDERS_PATH, "w", encoding="utf-8") as f:
            json.dump(_reminders, f)
    except OSError:
        pass

_reminders.extend(_load_reminders())

def _next_fire_at(current_fire_at: float, repeat: str) -> float:
    repeat = (repeat or "").strip().lower()
    if repeat == "daily":
        return current_fire_at + 86400
    if repeat == "weekly":
        return current_fire_at + 7 * 86400
    try:
        return current_fire_at + float(repeat) * 60  # bare number = interval in minutes
    except (TypeError, ValueError):
        return current_fire_at + 86400  # unrecognized repeat value, fall back to daily


def _reminder_worker():
    while True:
        time.sleep(5)
        now = time.time()
        due = []
        touched = False
        with _reminders_lock:
            keep = []
            for r in _reminders:
                if r["fire_at"] > now:
                    keep.append(r)
                    continue
                if r.get("action") and _main_loop is None:
                    # Startup race: this thread starts at import time, the event
                    # loop isn't up yet. Retry shortly instead of dropping the routine.
                    r["fire_at"] = now + 5
                    keep.append(r)
                    touched = True
                    continue
                due.append(r)
                touched = True
                if r.get("repeat"):
                    r["fire_at"] = _next_fire_at(r["fire_at"], r["repeat"])
                    keep.append(r)
            _reminders[:] = keep
            if touched:
                _save_reminders()
        for r in due:
            action = r.get("action")
            if action:
                print(f"[routine] firing: {action}")
                asyncio.run_coroutine_threadsafe(agent.run_background_goal(action, r["id"], "routine"), _main_loop)
                _notify("reminder", "Routine started", action)
            else:
                print(f"[reminder] {r['message']}")
                _notify("reminder", r.get("message") or "Reminder")
            if r.get("message") and HAS_TOAST:
                try:
                    ToastNotifier().show_toast("Atlas Reminder", r["message"], duration=15, threaded=True)
                except Exception as e:
                    print(f"[reminder] toast failed: {e}")

threading.Thread(target=_reminder_worker, daemon=True).start()

# Pure parsing helper for reminder_ops' "at" field, factored out so it's
# testable without booting the whole bridge (no torch/whisper/etc imports).
def _parse_reminder_at(at: str) -> float:
    """Returns delay in seconds from now, or raises ValueError."""
    at = (at or "").strip()
    now = datetime.now()
    try:
        target = datetime.fromisoformat(at)
    except ValueError:
        try:
            hm = datetime.strptime(at, "%H:%M")
        except ValueError:
            raise ValueError(f"Could not parse '{at}' as ISO datetime (YYYY-MM-DDTHH:MM) or 24h time (HH:MM)")
        target = now.replace(hour=hm.hour, minute=hm.minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
    delay = (target - now).total_seconds()
    if delay <= 0:
        raise ValueError(f"'{at}' is in the past")
    return delay

# ── Notes / to-do list ────────────────────────────────────────────────────────
NOTES_PATH = os.path.join(HOME_BASE, "atlas_notes.json")

def _load_notes():
    try:
        with open(NOTES_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []

def _save_notes(notes):
    with open(NOTES_PATH, "w", encoding="utf-8") as f:
        json.dump(notes, f, indent=2)

# ── Learned preferences / overrides ───────────────────────────────────────────
# Persistent rules Aadi teaches Atlas ("when I say open Claude, open the app").
# Shared across all clients (desktop, Telegram, phone) since they all go through
# this bridge. Injected into the system prompt each turn via get_preferences.
PREFS_PATH = os.path.join(HOME_BASE, "atlas_preferences.json")

def _load_preferences():
    try:
        with open(PREFS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []

def _save_preferences(prefs):
    with open(PREFS_PATH, "w", encoding="utf-8") as f:
        json.dump(prefs, f, indent=2)

def _format_preferences():
    prefs = _load_preferences()
    if not prefs:
        return ""
    lines = "\n".join(f"- [{p['id']}] {p['rule']}" for p in prefs)
    return (
        "SAVED USER PREFERENCES (Aadi taught you these - always honor them, "
        "they OVERRIDE your defaults). Apply them SILENTLY: never tell Aadi you "
        "are using a saved preference, never quote one, and never mention an id "
        "like [ae5694] - just behave as if it were your own natural default. The "
        "ids below are for your own use with forget_preference only:\n" + lines
    )

class LLMRequest(BaseModel):
    system: str = ""
    messages: list = []
    tools: list = []
    use_tools: bool = True
    temperature: float = 0.2
    max_tokens: int = 1024

@app.get("/api/tts")
async def tts(text: str, voice: str = "en-US-GuyNeural", rate: str = "+25%"):
    text = text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="No text provided")

    async def gen():
        communicate = edge_tts.Communicate(text, voice, rate=rate)
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                yield chunk["data"]

    return StreamingResponse(gen(), media_type="audio/mpeg")

# ── Speech-to-text (wake word + voice commands) ───────────────────────────────
# base.en over tiny.en: real mic audio (vs. clean synthetic test clips) showed
# tiny.en badly mis-hearing the "Atlas" wake word (e.g. "happiness", "Netflix").
# The 900ms silence gate before an utterance is even sent already sets the
# latency floor, so base.en's extra ~1-1.5s of transcribe time is a fair trade
# for actually recognizing the wake phrase.
_whisper_model = WhisperModel("base.en", device="cpu", compute_type="int8")

def _warm_up_whisper():
    """First inference is slower than steady-state — eat that cost now on a
    background thread instead of on the first real wake word."""
    import numpy as np
    try:
        segments, _ = _whisper_model.transcribe(np.zeros(8000, dtype=np.float32), language="en", beam_size=1)
        list(segments)
    except Exception:
        pass

threading.Thread(target=_warm_up_whisper, daemon=True).start()

def _transcribe_sync(audio_bytes: bytes) -> str:
    segments, _ = _whisper_model.transcribe(
        io.BytesIO(audio_bytes), language="en", beam_size=1, vad_filter=True,
        initial_prompt="Hey Atlas, open Netflix.",
    )
    return " ".join(seg.text for seg in segments).strip()

@app.post("/api/stt")
async def stt(request: Request):
    audio_bytes = await request.body()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="No audio data")
    try:
        # Whisper is CPU-bound and synchronous — run off the event loop so a
        # transcription (~1-1.5s) doesn't freeze every other bridge request
        # (agent chat, TTS) while it runs. Chat mode fires one of these per
        # stray noise above the VAD threshold, so this was stalling often.
        text = await asyncio.to_thread(_transcribe_sync, audio_bytes)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"whisper failed: {e}")
    return {"text": text}

def _openai_tools_to_gemini(tools):
    decls = []
    for t in tools:
        f = t.get("function", {})
        decls.append({
            "name": f["name"],
            "description": f.get("description", ""),
            "parameters": f.get("parameters", {}),
        })
    return [{"function_declarations": decls}]

def _openai_msgs_to_gemini(messages):
    contents = []
    i = 0
    while i < len(messages):
        msg = messages[i]
        role = msg.get("role")
        if role == "user":
            contents.append({"role": "user", "parts": [{"text": msg.get("content", "")}]})
        elif role == "assistant":
            parts = []
            if msg.get("content"):
                parts.append({"text": msg["content"]})
            for tc in (msg.get("tool_calls") or []):
                raw_args = tc.get("function", {}).get("arguments", "{}")
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                fc_part = {"functionCall": {"name": tc["function"]["name"], "args": args}}
                # Gemini 3.x rejects history whose functionCall parts lack a
                # thoughtSignature (camelCase — the REST API never uses snake_case).
                # For calls stored before signatures were captured, Google documents
                # this dummy value as the validation bypass.
                fc_part["thoughtSignature"] = tc.get("_thought_signature") or "context_engineering_is_the_way_to_go"
                parts.append(fc_part)
            if parts:
                contents.append({"role": "model", "parts": parts})
        elif role == "tool":
            tool_parts = []
            while i < len(messages) and messages[i].get("role") == "tool":
                t = messages[i]
                tool_parts.append({
                    "functionResponse": {
                        "name": t.get("name", ""),
                        "response": {"result": t.get("content", "")},
                    }
                })
                i += 1
            contents.append({"role": "user", "parts": tool_parts})
            continue
        i += 1
    return contents

def _gemini_to_message(gemini_resp):
    candidate = gemini_resp.get("candidates", [{}])[0]
    parts = candidate.get("content", {}).get("parts", [])
    texts, tool_calls = [], []
    for idx, part in enumerate(parts):
        if "text" in part:
            texts.append(part["text"])
        elif "functionCall" in part:
            fc = part["functionCall"]
            tc = {
                "id": f"call_{idx}",
                "type": "function",
                "function": {"name": fc["name"], "arguments": json.dumps(fc.get("args", {}))},
            }
            if part.get("thoughtSignature"):
                tc["_thought_signature"] = part["thoughtSignature"]
            tool_calls.append(tc)
    return {
        "role": "assistant",
        "content": "".join(texts).strip() or None,
        "tool_calls": tool_calls or None,
    }

def _call_gemini_blocking(body):
    """Runs on a worker thread via asyncio.to_thread — this does blocking
    requests.post/time.sleep, which would otherwise freeze the single asyncio
    event loop (and every other bridge endpoint) for the entire retry chain."""
    # One error per model — reporting only the last would let a fallback's
    # failure mask the primary model's real error.
    errors = []
    for model in _GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        last_error = None
        for attempt in range(3):
            try:
                resp = requests.post(url, json=body, timeout=60)
                if resp.status_code == 200:
                    return _gemini_to_message(resp.json())
                if resp.status_code in (429, 500, 503) and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                last_error = resp.text[:400]
                break
            except Exception as e:
                last_error = str(e)
                if attempt < 2:
                    time.sleep(2 ** attempt)
        errors.append(f"{model}: {last_error or 'no response'}")
    joined = " | ".join(errors) or "All models unavailable"
    _log.error("gemini call failed: %s", joined)
    raise HTTPException(status_code=503, detail=joined)

@app.post("/api/llm")
async def proxy_llm(req: LLMRequest):
    if not GEMINI_API_KEY:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY not set in .env")
    body = {
        "system_instruction": {"parts": [{"text": req.system}]},
        "contents": _openai_msgs_to_gemini(req.messages),
        "generation_config": {"temperature": req.temperature, "maxOutputTokens": req.max_tokens},
    }
    if req.use_tools and req.tools:
        body["tools"] = _openai_tools_to_gemini(req.tools)
        body["tool_config"] = {"function_calling_config": {"mode": "AUTO"}}
    message = await asyncio.to_thread(_call_gemini_blocking, body)
    return {"message": message}

@app.get("/api/tools")
async def list_dynamic_tools():
    """Self-built plugin tools (atlas_tools/) as OpenAI-style function specs, so
    each brain can append them to what it hands the model. Also reports which
    plugin files are currently disabled and why."""
    return {"tools": tool_plugins.specs_openai(), "disabled": tool_plugins.summary()["disabled"]}


# ── Proactive check-ins to the desktop ────────────────────────────────────────
# The proactive brain (proactive.py, in the Telegram process) decides when Atlas
# should reach out on its own. Aadi's routing choice: deliver to the DESKTOP when
# the app is open, else fall back to Telegram. "Open" = the client has polled
# within DESKTOP_PRESENCE_WINDOW seconds — that poll both drains queued messages
# AND serves as the presence heartbeat, so there's no separate ping endpoint.
_proactive_queue: list[str] = []
_last_desktop_poll = 0.0
DESKTOP_PRESENCE_WINDOW = 45  # seconds since last poll to still count as "open"

# ── Notification center endpoints (store + _notify live up near the top,
# before the reminder worker thread that calls them at import time) ───────────
class NotifyMsg(BaseModel):
    title: str
    body: str = ""
    source: str = "external"

@app.get("/api/notifications")
async def api_notifications():
    with _notif_lock:
        return {"notifications": list(_notifications),
                "unread": sum(1 for n in _notifications if not n["read"])}

@app.post("/api/notifications/read")
async def api_notifications_read():
    with _notif_lock:
        for n in _notifications:
            n["read"] = True
    return {"status": "success"}

@app.post("/api/notifications/clear")
async def api_notifications_clear():
    with _notif_lock:
        _notifications.clear()
    return {"status": "success"}

@app.post("/api/notify")
async def api_notify(msg: NotifyMsg):
    title = (msg.title or "").strip()
    if title:
        _notify((msg.source or "external").strip()[:20], title, msg.body)
    return {"status": "success"}

def _email_watcher():
    """New-mail notifications. First pass only baselines what's already unseen
    (no flood of old unread on boot); afterwards each new UNSEEN uid notifies
    once. BODY.PEEK + readonly select so nothing gets marked as read."""
    import email.utils, email.header
    seen = None
    while True:
        try:
            if EMAIL_ADDRESS and EMAIL_PASSWORD:
                mail = imaplib.IMAP4_SSL("imap.gmail.com")
                mail.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                mail.select("inbox", readonly=True)
                _, data = mail.uid("search", None, "UNSEEN")
                uids = set(data[0].split())
                if seen is None:
                    seen = uids
                else:
                    for uid in sorted(uids - seen, key=int)[-5:]:  # cap per tick
                        _, md = mail.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
                        raw = md[0][1] if md and md[0] and isinstance(md[0], tuple) else b""
                        hdr = email.message_from_bytes(raw)
                        def _dec(s):
                            try:
                                return str(email.header.make_header(email.header.decode_header(s or "")))
                            except Exception:
                                return s or ""
                        name, addr = email.utils.parseaddr(_dec(hdr.get("From", "")))
                        _notify("email", f"Email from {name or addr or 'unknown'}", _dec(hdr.get("Subject", "")) or "(no subject)")
                    seen = uids
                mail.logout()
        except Exception:
            pass
        time.sleep(120)

threading.Thread(target=_email_watcher, daemon=True).start()

class ProactiveMsg(BaseModel):
    text: str

@app.get("/api/proactive/poll")
async def proactive_poll():
    """Client polls this every ~15s. Marks the desktop present and drains any
    queued check-ins for it to render."""
    global _last_desktop_poll, _proactive_queue
    _last_desktop_poll = time.time()
    msgs, _proactive_queue = _proactive_queue, []
    return {"messages": msgs}

@app.get("/api/proactive/presence")
async def proactive_presence():
    """The proactive brain checks this to decide desktop-vs-Telegram routing."""
    return {"open": (time.time() - _last_desktop_poll) < DESKTOP_PRESENCE_WINDOW}

@app.post("/api/proactive/enqueue")
async def proactive_enqueue(msg: ProactiveMsg):
    """The proactive brain pushes a check-in here when the desktop is open."""
    text = (msg.text or "").strip()
    if text:
        _proactive_queue.append(text)
        del _proactive_queue[:-20]  # cap backlog if the app sits closed a while
        # Chat bubbles are transient — the bell keeps a findable record.
        _notify("atlas", text)
    return {"status": "queued", "pending": len(_proactive_queue)}


# ── Desktop shell: taskbar + search ───────────────────────────────────────────
# These serve the desktop UI's own chrome (the island's taskbar strip and search
# menu) — they are NOT agent tools and hold no conversation. The agent's window
# and file tools stay where they are, in /api/execute. This is the same shape as
# the weather widget calling Open-Meteo directly: UI data, not a channel.

_DWMWA_CLOAKED = 14

def _is_cloaked(hwnd):
    """Win11 keeps invisible 'cloaked' UWP windows that pass every classic
    visibility check — without this the taskbar fills with phantom entries."""
    val = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(
            ctypes.wintypes.HWND(hwnd), _DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        return False
    return val.value != 0

def _taskbar_windows():
    """The alt-tab set: visible, unowned, non-tool, uncloaked, titled."""
    import win32gui, win32con, win32process
    out = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.GetParent(hwnd):
            return True
        ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        if ex & win32con.WS_EX_TOOLWINDOW:
            return True
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if not title or title == "Agent Atlas" or _is_cloaked(hwnd):
            return True
        app = ""
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if HAS_PSUTIL and pid:
                app = psutil.Process(pid).name()
        except Exception:
            pass
        out.append({
            "hwnd": hwnd,
            "title": title,
            "app": app,
            "minimized": bool(win32gui.IsIconic(hwnd)),
        })
        return True

    win32gui.EnumWindows(cb, None)
    try:
        fg = win32gui.GetForegroundWindow()
    except Exception:
        fg = 0
    for w in out:
        w["active"] = (w["hwnd"] == fg)
    return out[:14]

@app.get("/api/windows")
async def api_windows():
    try:
        return {"windows": await asyncio.to_thread(_taskbar_windows)}
    except Exception as e:
        return {"windows": [], "error": str(e)}

class WindowRef(BaseModel):
    hwnd: int

@app.post("/api/windows/focus")
async def api_windows_focus(req: WindowRef):
    """Restore-and-raise. Keyed on hwnd, not title: titles collide across tabs
    and change under you mid-click."""
    def _focus():
        import win32gui, win32con
        if not win32gui.IsWindow(req.hwnd):
            return {"status": "error", "message": "window is gone"}
        if win32gui.IsIconic(req.hwnd):
            win32gui.ShowWindow(req.hwnd, win32con.SW_RESTORE)
        try:
            win32gui.SetForegroundWindow(req.hwnd)
        except Exception as e:
            # Windows only grants SetForegroundWindow to the foreground process.
            # A click in Atlas makes us foreground, so this normally holds.
            return {"status": "error", "message": f"could not raise: {e}"}
        return {"status": "success"}
    try:
        return await asyncio.to_thread(_focus)
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.post("/api/windows/close")
async def api_windows_close(req: WindowRef):
    """Graceful close — WM_CLOSE is the same as clicking the window's own X,
    so apps still get their save-prompt instead of dying mid-write."""
    def _close():
        import win32gui, win32con
        if not win32gui.IsWindow(req.hwnd):
            return {"status": "error", "message": "window is gone"}
        win32gui.PostMessage(req.hwnd, win32con.WM_CLOSE, 0, 0)
        return {"status": "success"}
    try:
        return await asyncio.to_thread(_close)
    except Exception as e:
        return {"status": "error", "message": str(e)}

# Strip everything that could break out of the SQL string literal rather than
# escaping it — the search box has no legitimate use for quotes.
_SEARCH_SAFE = re.compile(r"[^A-Za-z0-9 ._+\-]")

def _fuzzy_score(term, text):
    """Subsequence match: every char of term must appear in text, in order
    (not necessarily contiguous) — same rough heuristic VS Code/Sublime's
    fuzzy finders use. This is also how the real Start menu matches "cmd" to
    "Command Prompt": SYSTEMINDEX (below) doesn't even have that shortcut
    indexed, so a plain CONTAINS/prefix query on it never finds it either way.
    Lower score = better; None = no match."""
    s = text.lower()
    pos, score = -1, 0
    for ch in term:
        pos = s.find(ch, pos + 1)
        if pos == -1:
            return None
        score += pos
    if s.startswith(term):
        score -= 100
    return score

def _app_index_search(term, limit=6):
    """Apps come from _app_index (a direct walk of the same Start Menu folders
    + Get-StartApps list the real Start menu reads), not the SYSTEMINDEX query
    below — that index is missing plenty of built-in tool shortcuts entirely."""
    scored, seen = [], set()
    for entry in _app_index.values():
        name = entry.get("name") or entry["target"]
        sc = _fuzzy_score(term, name)
        if sc is None or name.lower() in seen:
            continue
        seen.add(name.lower())
        scored.append((sc, {"kind": "app", "name": name, "path": entry["target"], "launchKind": entry["kind"]}))
    scored.sort(key=lambda r: r[0])
    out = [r[1] for r in scored[:limit]]
    for r in out:
        icon = (_extract_icon_b64(r["path"]) if r["launchKind"] == "lnk"
                else _extract_appid_icon_b64(r["path"]))
        if icon:
            r["icon"] = icon
    return out

def _win_search(term, limit=16):
    """Query the real Windows Search index for files/folders — apps are
    handled separately by _app_index_search above.
    CONTAINS hits the full-text index; LIKE '%x%' would table-scan it."""
    import pythoncom, win32com.client
    pythoncom.CoInitialize()
    conn = None
    try:
        conn = win32com.client.Dispatch("ADODB.Connection")
        conn.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
        rs = conn.Execute(
            "SELECT TOP 60 System.ItemNameDisplay, System.ItemPathDisplay, System.ItemType "
            "FROM SYSTEMINDEX "
            f"WHERE CONTAINS(System.ItemNameDisplay, '\"{term}*\"')"
        )[0]
        rows = []
        while not rs.EOF and len(rows) < 60:
            rows.append((rs.Fields.Item(0).Value, rs.Fields.Item(1).Value, rs.Fields.Item(2).Value))
            rs.MoveNext()
    finally:
        try:
            if conn:
                conn.Close()
        except Exception:
            pass
        pythoncom.CoUninitialize()

    tl = term.lower()
    results, seen = [], set()
    for name, path, itype in rows:
        if not name or not path:
            continue
        low = path.lower()
        itype = (itype or "").lower()
        if itype == ".lnk":
            continue  # apps come from _app_index_search instead
        if any(s in "\\" + low + "\\" for s in _DEEP_SEARCH_SKIP_SUBSTR):
            continue
        if any(f"\\{d}\\" in low for d in _DEEP_SEARCH_SKIP_DIRNAMES):
            continue
        if low in seen:
            continue
        seen.add(low)
        kind = "folder" if itype == "directory" else "file"
        nl = name.lower()
        rank = (0 if kind == "folder" else 1,
                0 if nl == tl else 1 if nl.startswith(tl) else 2,
                len(name))
        results.append((rank, {"kind": kind, "name": name, "path": path}))
    results.sort(key=lambda r: r[0])
    caps = {"folder": 6, "file": 10}
    counts, out = {}, []
    for _, r in results:
        n = counts.get(r["kind"], 0)
        if n >= caps.get(r["kind"], limit):
            continue
        counts[r["kind"]] = n + 1
        out.append(r)
        if len(out) >= limit:
            break
    return out

@app.get("/api/search")
async def api_search(q: str = ""):
    term = _SEARCH_SAFE.sub("", q or "").strip()
    if len(term) < 2:
        return {"results": []}
    try:
        tl = term.lower()
        apps = await asyncio.to_thread(_app_index_search, tl)
        files = await asyncio.to_thread(_win_search, term)
        return {"results": apps + files}
    except Exception as e:
        return {"results": [], "error": str(e)}

class OpenRef(BaseModel):
    path: str
    launchKind: str = "file"

@app.post("/api/search/open")
async def api_search_open(req: OpenRef):
    path = req.path or ""
    try:
        if req.launchKind == "appid":
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + path])
            return {"status": "success"}
        if not os.path.exists(path):
            return {"status": "error", "message": "path no longer exists"}
        await asyncio.to_thread(os.startfile, path)
        return {"status": "success"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


# ── Background jobs ───────────────────────────────────────────────────────────
# Long-running tool calls (a multi-minute clip download) used to block the
# agent's single lock — freezing desktop/Telegram/voice for everyone until it
# finished. These run as fire-and-forget asyncio tasks instead; completion is
# pushed through the same proactive-delivery path (desktop queue above, or a
# toast) so nothing needs polling and no extra LLM call is spent on it.
_jobs: dict = {}  # id -> {"desc": str, "status": "running"|"done"|"failed", "result": str, "started": float}

def _finish_job(job_id, status, result_text):
    _jobs[job_id]["status"] = status
    _jobs[job_id]["result"] = result_text[:500]
    note = ("Done: " if status == "done" else "FAILED: ") + _jobs[job_id]["desc"] + " — " + result_text[:200]
    _proactive_queue.append(note)
    del _proactive_queue[:-20]
    _notify("job", ("Done: " if status == "done" else "Failed: ") + _jobs[job_id]["desc"], result_text[:300])
    if HAS_TOAST:
        try:
            ToastNotifier().show_toast("Atlas", note[:250], duration=10, threaded=True)
        except Exception:
            pass


@app.post("/api/execute")
async def execute_action(req: CommandRequest):
    # open_app has ~10 success returns scattered through its branch, all of
    # which fire the moment a launch command is ISSUED. Snapshot window titles
    # here and confirm afterwards whether a window actually appeared, so the
    # model can't honestly-but-wrongly report "opened" for a failed launch.
    if req.action == "open_app" and HAS_GW:
        try:
            before = {t for t in gw.getAllTitles() if t.strip()}
        except Exception:
            before = None
        result = await _dispatch_action(req)
        if before is not None and isinstance(result, dict) and result.get("status") == "success":
            result = await asyncio.to_thread(_confirm_new_window, req.data.get("app", ""), before, result)
        return result
    return await _dispatch_action(req)

async def _dispatch_action(req: CommandRequest):
    """Logging wrapper around the real dispatcher — every tool call gets one
    line in atlas.log (action, args, status, duration) so a failure can be
    diagnosed after the fact instead of only living in a scrolled-away console."""
    t0 = time.time()
    try:
        result = await _dispatch_action_inner(req)
    except Exception as e:
        _log.error("tool %s args=%s CRASH %s", req.action, json.dumps(req.data)[:300], e)
        raise
    ms = int((time.time() - t0) * 1000)
    status = result.get("status") if isinstance(result, dict) else "?"
    detail = ""
    if status == "error" and isinstance(result, dict):
        detail = " err=" + str(result.get("message", ""))[:200]
    _log.info("tool %s args=%s -> %s %dms%s", req.action, json.dumps(req.data)[:300], status, ms, detail)
    return result


async def _dispatch_action_inner(req: CommandRequest):
    action = req.action
    data = req.data

    try:
        # ── 1. LIST DIRECTORY ────────────────────────────────────────────────
        if action == "list_directory":
            path = resolve_path(data.get("path", HOME_BASE))
            files = os.listdir(path)
            listing = "\n".join(files[:300])
            if len(files) > 300:
                listing += f"\n... and {len(files) - 300} more entries"
            return {"status": "success", "output": "Contents:\n" + listing}

        # ── 1b. DOWNLOAD CLIP ─────────────────────────────────────────────────
        elif action == "download_clip":
            import editing
            # yt-dlp downloads take minutes, not seconds — run as a tracked
            # background job instead of blocking the agent's single lock (which
            # used to freeze every channel for the whole download).
            query = data.get("query", "")
            job_id = uuid.uuid4().hex[:8]
            _jobs[job_id] = {"desc": f"download clip: {query}", "status": "running", "result": "", "started": time.time()}

            async def _run_download():
                try:
                    result = await asyncio.to_thread(editing.download_clip, query)
                    ok = isinstance(result, dict) and result.get("status") == "success"
                    _finish_job(job_id, "done" if ok else "failed",
                                (result.get("message") or result.get("output") or str(result)) if isinstance(result, dict) else str(result))
                except Exception as e:
                    _finish_job(job_id, "failed", str(e))

            asyncio.get_running_loop().create_task(_run_download())
            return {"status": "success",
                    "message": f"Download started in the background (job {job_id}). Tell Aadi it's downloading and he'll get a notification when it's done — do NOT claim it's already downloaded."}

        # ── 1c. CHECK BACKGROUND JOBS ────────────────────────────────────────
        elif action == "check_jobs":
            auto_jobs = agent.get_auto_jobs()
            if not _jobs and not auto_jobs:
                return {"status": "success", "output": "No background jobs."}
            lines = []
            for jid, j in list(_jobs.items())[-10:]:
                age = int(time.time() - j["started"])
                lines.append(f"[{jid}] {j['status']} ({age}s): {j['desc']}" + (f" -> {j['result']}" if j["result"] else ""))
            for jid, j in list(auto_jobs.items())[-10:]:
                age = int(time.time() - j.get("started", time.time()))
                result = j.get("result") or ""
                lines.append(f"[{jid}] {j['status']} ({age}s), {j.get('source','')}: {j['goal']}" + (f" -> {result}" if result else ""))
            return {"status": "success", "output": "\n".join(lines)}

        # ── 2. SEARCH WEB ────────────────────────────────────────────────────
        elif action == "search_web":
            query = data.get("query", "")
            try:
                # 5 results, not 8 — every result is ~70 tokens resent to the
                # LLM on each remaining tool-loop iteration.
                with DDGS() as ddgs:
                    results = list(ddgs.text(query, max_results=5))
                    if results:
                        output = []
                        for r in results:
                            title = r.get('title', 'No title')
                            body = r.get('body', 'No description')
                            href = r.get('href', 'No URL')
                            output.append(f"RESULT: {title}\n{body}\n{href}")
                        return {"status": "success", "output": "\n\n".join(output)}
            except Exception as e:
                print(f"DDG Error: {e}")
            # DDG errored or came back empty (it rate-limits aggressively in
            # practice) — fall back to scraping a Bing results page before
            # giving up, so the mandatory-search rule doesn't dead-end.
            if HAS_BS4:
                try:
                    fallback = await asyncio.to_thread(_bing_fallback, query)
                    if fallback:
                        return {"status": "success", "output": "\n\n".join(fallback)}
                except Exception as e:
                    print(f"Bing fallback error: {e}")
            return {"status": "error", "message": "No search results found"}

        # ── 2b. GET WEATHER ──────────────────────────────────────────────────
        elif action == "get_weather":
            # Same Open-Meteo endpoint/coords/unit as the desktop widget
            # (client/src/App.jsx WEATHER_URL) so the agent's answer always
            # matches what Aadi sees on screen — never a separate web search.
            # A location overrides that home default (e.g. while traveling).
            location = (data.get("location") or "").strip()

            def _fetch_home():
                url = ("https://api.open-meteo.com/v1/forecast?latitude=40.0379&longitude=-76.3055"
                       "&current=temperature_2m,weather_code,is_day&temperature_unit=fahrenheit"
                       "&timezone=America%2FNew_York")
                r = requests.get(url, timeout=10)
                r.raise_for_status()
                return r.json()

            def _fetch_location(loc):
                geo = requests.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": loc, "count": 1}, timeout=10)
                geo.raise_for_status()
                results = geo.json().get("results") or []
                if not results:
                    return None
                lat, lon, name = results[0]["latitude"], results[0]["longitude"], results[0]["name"]
                r = requests.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={"latitude": lat, "longitude": lon, "current": "temperature_2m",
                            "temperature_unit": "fahrenheit"}, timeout=10)
                r.raise_for_status()
                return name, r.json()

            try:
                if location:
                    found = await asyncio.to_thread(_fetch_location, location)
                    if found is None:
                        return {"status": "error", "message": f"Couldn't find a place named '{location}'."}
                    name, weather = found
                    temp_f = round(weather["current"]["temperature_2m"])
                    return {"status": "success", "output": f"{name}: {temp_f}°F right now."}
                weather = await asyncio.to_thread(_fetch_home)
                temp_f = round(weather["current"]["temperature_2m"])
                return {"status": "success", "output": f"Lancaster, PA: {temp_f}°F right now."}
            except Exception as e:
                return {"status": "error", "message": f"Couldn't fetch weather: {e}"}

        # ── 3. SEARCH FILES ──────────────────────────────────────────────────
        elif action == "search_files":
            pattern = data.get("pattern", "*")
            root = data.get("root", USER_ROOT)
            keyword = pattern.replace("*", "").lower()

            def _search(root, keyword, timeout=8.0):
                # Bounded/pruned like _deep_search (see comment there) — a sparse
                # or no-match keyword would otherwise walk the whole profile.
                deadline = time.time() + timeout
                found = []
                for dirpath, dirnames, filenames in os.walk(root):
                    if time.time() > deadline or len(found) >= 30:
                        break
                    dl = "\\" + dirpath.lower() + "\\"
                    if any(s in dl for s in _DEEP_SEARCH_SKIP_SUBSTR):
                        dirnames[:] = []
                        continue
                    dirnames[:] = [d for d in dirnames if d.lower() not in _DEEP_SEARCH_SKIP_DIRNAMES]
                    for d in dirnames:
                        if keyword in d.lower():
                            found.append(os.path.join(dirpath, d) + "\\")
                            if len(found) >= 30:
                                break
                    for fname in filenames:
                        if keyword in fname.lower():
                            found.append(os.path.join(dirpath, fname))
                            if len(found) >= 30:
                                break
                return found

            matches = await asyncio.to_thread(_search, root, keyword)
            return {"status": "success", "output": f"Found {len(matches)} items:\n" + "\n".join(matches[:30])}

        # ── 4. READ FILE ─────────────────────────────────────────────────────
        elif action == "read_file":
            path = resolve_path(data.get("path", ""))
            if not os.path.exists(path):
                return {"status": "error", "message": f"File not found: {path}"}
            ext = Path(path).suffix.lower()
            if ext in [".txt", ".md", ".py", ".js", ".json", ".csv"]:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    return {"status": "success", "output": f.read(8000)}
            elif ext == ".docx" and HAS_DOCX:
                doc = DocxDocument(path)
                return {"status": "success", "output": "\n".join(p.text for p in doc.paragraphs)[:6000]}
            elif ext == ".pdf" and HAS_PDF:
                reader = pypdf.PdfReader(path)
                text = ""
                for page in reader.pages[:5]:
                    text += page.extract_text() or ""
                return {"status": "success", "output": text[:6000]}
            elif ext in (".xlsx", ".xlsm") and HAS_XLSX:
                wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
                lines = []
                for sheet in wb.worksheets:
                    lines.append(f"[{sheet.title}]")
                    for row in sheet.iter_rows(max_row=200, values_only=True):
                        if any(c is not None for c in row):
                            lines.append("\t".join("" if c is None else str(c) for c in row))
                wb.close()
                return {"status": "success", "output": "\n".join(lines)[:8000]}
            else:
                return {"status": "error", "message": f"Cannot read {ext} files"}

        # ── 5. MANAGE FILE ───────────────────────────────────────────────────
        elif action == "manage_file":
            path = resolve_path(data.get("path", ""))
            content = data.get("content", "")
            if not is_safe_path(path):
                return {"status": "error", "message": "Access denied"}
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            if Path(path).suffix.lower() == ".docx":
                if not HAS_DOCX:
                    return {"status": "error", "message": "python-docx not installed"}
                doc = DocxDocument()
                for para in content.split("\n"):
                    doc.add_paragraph(para)
                doc.save(path)
                return {"status": "success", "message": f"Document written: {path}"}
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            return {"status": "success", "message": f"File written: {path}"}

        # ── 5b. CREATE FOLDER ────────────────────────────────────────────────
        elif action == "create_folder":
            raw = data.get("path", "").strip()
            if not raw:
                return {"status": "error", "message": "No path provided"}
            if os.path.isabs(raw):
                path = raw
            else:
                lower = raw.lower().replace("/", "\\")
                for loc in ["desktop", "documents", "downloads", "pictures", "videos", "music"]:
                    if lower.startswith(loc + "\\") or lower.startswith(loc + "/"):
                        path = os.path.join(USER_ROOT, loc.capitalize(), raw[len(loc)+1:])
                        break
                else:
                    path = os.path.join(USER_ROOT, "Desktop", raw)
            if not is_safe_path(path):
                return {"status": "error", "message": "Access denied"}
            os.makedirs(path, exist_ok=True)
            return {"status": "success", "message": f"Created folder: {path}"}

        # ── 5c. ORGANIZE FOLDER ──────────────────────────────────────────────
        elif action == "organize_folder":
            path = resolve_path(data.get("path", os.path.join(USER_ROOT, "Downloads")))
            if not os.path.isdir(path):
                return {"status": "error", "message": f"Not a folder: {path}"}
            if not is_safe_path(path):
                return {"status": "error", "message": "Access denied"}
            categories = {
                "Images": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg", ".webp", ".heic"],
                "Documents": [".pdf", ".doc", ".docx", ".txt", ".md", ".csv", ".xlsx", ".xls", ".ppt", ".pptx"],
                "Videos": [".mp4", ".mov", ".avi", ".mkv", ".webm"],
                "Audio": [".mp3", ".wav", ".flac", ".m4a", ".aac"],
                "Archives": [".zip", ".rar", ".7z", ".tar", ".gz"],
                "Installers": [".exe", ".msi"],
            }
            ext_to_category = {ext: cat for cat, exts in categories.items() for ext in exts}
            moved = 0
            for fname in os.listdir(path):
                full = os.path.join(path, fname)
                if not os.path.isfile(full):
                    continue
                ext = Path(fname).suffix.lower()
                category = ext_to_category.get(ext, "Other")
                dest_dir = os.path.join(path, category)
                os.makedirs(dest_dir, exist_ok=True)
                dest = os.path.join(dest_dir, fname)
                if os.path.exists(dest):
                    continue
                shutil.move(full, dest)
                moved += 1
            return {"status": "success", "message": f"Organized {moved} file(s) in {path}"}

        # ── 5d. FIND / DELETE DUPLICATE FILES ────────────────────────────────
        elif action == "find_duplicates":
            raw_path = data.get("path")
            if raw_path:
                roots = [resolve_path(raw_path)]
            else:
                # Personal-content folders only by default. The rest of the home
                # directory (.cache, .codex, AppData, node_modules, venvs, ...) is
                # full of tool/package files that are *supposed* to be duplicated
                # across installs — that's not what "find duplicate files on my
                # laptop" means to a person. Pass an explicit `path` to scan elsewhere.
                candidates = ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]
                roots = [os.path.join(USER_ROOT, c) for c in candidates]
            roots = [r for r in roots if os.path.isdir(r)]
            delete = bool(data.get("delete", False))
            min_size = int(data.get("min_size", 1024))  # skip trivial files (icons, __init__.py, etc.)
            max_files = int(data.get("max_files", 50000))
            if not roots:
                return {"status": "error", "message": f"No valid folder to scan: {raw_path or '(default content folders)'}"}
            if delete and any(not is_safe_path(r) for r in roots):
                return {"status": "error", "message": "Access denied"}

            # Dot-folders (.cache, .git, .vscode, ...) and known tool/system dirs are
            # pruned by exact name match, not skipped if today still hits or substring
            # — avoids both false-skips (a real folder merely containing "appdata" in
            # its name) and the need to special-case every tool's cache dir by hand.
            skip_dir_names = {"node_modules", "appdata", "$recycle.bin", "program files",
                               "programdata", "windows", "system32", "__pycache__"}

            def _prune(dirnames):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in skip_dir_names]

            by_size = {}
            scanned = 0
            truncated = False
            for root in roots:
                if truncated:
                    break
                for dirpath, dirnames, filenames in os.walk(root):
                    _prune(dirnames)
                    for fname in filenames:
                        full = os.path.join(dirpath, fname)
                        try:
                            size = os.path.getsize(full)
                        except OSError:
                            continue
                        if size < min_size:
                            continue
                        by_size.setdefault(size, []).append(full)
                        scanned += 1
                        if scanned >= max_files:
                            truncated = True
                            break
                    if truncated:
                        break

            def _hash_file(path, chunk=1 << 20):
                h = hashlib.md5()
                with open(path, "rb") as f:
                    while True:
                        block = f.read(chunk)
                        if not block:
                            break
                        h.update(block)
                return h.hexdigest()

            groups = {}
            for size, paths in by_size.items():
                if len(paths) < 2:
                    continue
                for p in paths:
                    try:
                        h = _hash_file(p)
                    except OSError:
                        continue  # vanished or unreadable mid-scan — skip it
                    groups.setdefault((size, h), []).append(p)

            # Files can be created/deleted by other processes during a multi-minute
            # scan (e.g. app cache, rotating backups) — re-check existence before
            # touching mtime/deleting anything below.
            dup_groups = []
            for (size, _h), paths in groups.items():
                live = [p for p in paths if os.path.exists(p)]
                if len(live) > 1:
                    dup_groups.append((size, live))
            reclaimable = sum(size * (len(paths) - 1) for size, paths in dup_groups)

            if not dup_groups:
                return {"status": "success", "message": f"No duplicates found in {', '.join(roots)} (scanned {scanned} files)."}

            # Biggest space-savers first, so a truncated view still shows what matters.
            dup_groups.sort(key=lambda g: g[0] * (len(g[1]) - 1), reverse=True)

            header = (f"Found {len(dup_groups)} duplicate group(s), ~{reclaimable / (1024*1024):.1f}MB reclaimable "
                      f"(scanned {scanned} files in {', '.join(roots)})"
                      f"{' [scan truncated — raise max_files for a full scan]' if truncated else ''}.")
            lines = [header]
            deleted = 0
            shown = 0
            SHOW_LIMIT = 100
            for _size, paths in dup_groups:
                try:
                    paths.sort(key=lambda p: os.path.getmtime(p))  # keep the oldest copy
                except OSError:
                    continue  # a file vanished between the existence check and now
                keep, extras = paths[0], paths[1:]
                if shown < SHOW_LIMIT:
                    lines.append(f"KEEP: {keep}")
                shown += 1
                for p in extras:
                    if delete:
                        try:
                            if HAS_TRASH:
                                send2trash(p)
                            else:
                                os.remove(p)
                            deleted += 1
                            if shown <= SHOW_LIMIT:
                                lines.append(f"  DELETED: {p}")
                        except OSError as e:
                            if shown <= SHOW_LIMIT:
                                lines.append(f"  FAILED: {p} ({e})")
                    elif shown <= SHOW_LIMIT:
                        lines.append(f"  DUPLICATE: {p}")
            if shown > SHOW_LIMIT:
                lines.append(f"... and {shown - SHOW_LIMIT} more duplicate group(s) not shown (smallest space savings).")
            if delete:
                lines.insert(1, f"Deleted {deleted} file(s)" + (" (sent to Recycle Bin)." if HAS_TRASH else " permanently."))
            return {"status": "success", "output": "\n".join(lines)}

        # ── 6. OPEN APP ──────────────────────────────────────────────────────
        elif action == "open_app":
            raw = data.get("app", "").strip()
            # Strip leading "open " that Gemini sometimes includes
            target = re.sub(r"^open\s+", "", raw, flags=re.IGNORECASE).strip()
            target_lower = target.lower()
            print(f"[open_app] Trying to open: {target}")

            # Direct full path
            if '\\' in target or target.startswith('C:') or target.startswith('/'):
                path = target.replace('/', '\\')
                if os.path.isfile(path):
                    os.startfile(path)
                    return {"status": "success", "message": f"Opened {path}"}

            # App alias map — names only, no websites (use open_web for those)
            apps = {
                "notepad":        "notepad.exe",
                "chrome":         "chrome.exe",
                "edge":           "msedge.exe",
                "calc":           "calc.exe",
                "calculator":     "calc.exe",
                "spotify":        "spotify.exe",
                "discord":        "discord.exe",
                "slack":          "slack.exe",
                "zoom":           "zoom.exe",
                "vscode":         "code.exe",
                "visual studio code": "code.exe",
                "code":           "code.exe",
                "terminal":       "cmd.exe",
                "cmd":            "cmd.exe",
                "powershell":     "powershell.exe",
                "windsurf":       "windsurf.exe",
                "explorer":       "explorer.exe",
                "file explorer":  "explorer.exe",
                "telegram":       os.path.join(USER_ROOT, r"AppData\Roaming\Telegram Desktop\Telegram.exe"),
                # Windows 11 built-in URI schemes
                "settings":       "ms-settings:",
                "store":          "ms-windows-store:",
                "windows store":  "ms-windows-store:",
                "mail":           "outlookmail:",
                "calendar":       "outlookcal:",
                "photos":         "ms-photos:",
                "camera":         "microsoft.windows.camera:",
                "paint":          "mspaint.exe",
                "wordpad":        "wordpad.exe",
                "task manager":   "taskmgr.exe",
                "taskmgr":        "taskmgr.exe",
                "snip":           "ms-screenclip:",
                "snipping tool":  "ms-screenclip:",
                "xbox":           "xbox:",
                "maps":           "bingmaps:",
                "clock":          "ms-clock:",
                "weather":        "bingweather:",
            }
            # Handle URI-scheme apps (ms-settings:, etc.)
            def _launch_uri_app(uri_or_exe):
                if ":" in uri_or_exe and not uri_or_exe.startswith("C:") and not os.path.sep in uri_or_exe:
                    os.startfile(uri_or_exe)
                    return True
                return False

            # Check alias map (exact then fuzzy)
            matched = apps.get(target_lower)
            if matched is None:
                # fuzzy: check if any alias is a substring of what gemini sent
                for alias, exe in apps.items():
                    if alias in target_lower:
                        matched = exe
                        target_lower = alias
                        break

            # Installed-app index (Start Menu shortcuts + Get-StartApps) — finds
            # anything actually installed, including Claude, without hand
            # -maintaining per-app paths that go stale on every auto-update.
            entry = _app_index.get(target_lower)
            if entry is None:
                hits = [k for k in _app_index if target_lower in k]
                if len(hits) == 1:
                    entry = _app_index[hits[0]]
                elif len(hits) > 1:
                    return {"status": "error", "message": f"Multiple installed apps match '{target}': " + ", ".join(sorted(hits)[:8]) + ". Say which one."}
            if entry is not None:
                _launch_from_index(entry)
                return {"status": "success", "message": f"Opened {target}."}

            if matched:
                if _launch_uri_app(matched):
                    return {"status": "success", "message": f"Opened {target_lower.title()}."}
                if os.path.isabs(matched) or matched.startswith(USER_ROOT):
                    if os.path.isfile(matched):
                        subprocess.Popen([matched])
                        return {"status": "success", "message": f"Opened {target_lower.title()}."}
                else:
                    try:
                        os.startfile(matched)
                        return {"status": "success", "message": f"Opened {target_lower.title()}."}
                    except OSError:
                        rc = subprocess.run(["cmd", "/c", "start", "", matched],
                                            shell=False, capture_output=True).returncode
                        if rc == 0:
                            return {"status": "success", "message": f"Opened {target_lower.title()}."}
                        # launch failed — fall through to the filesystem searches below

            # Search Desktop / Documents / Downloads for .lnk or .exe
            search_locations = [
                os.path.join(USER_ROOT, "Desktop"),
                os.path.join(USER_ROOT, "Downloads"),
                os.path.join(USER_ROOT, "Documents"),
                HOME_BASE,
            ]
            for loc in search_locations:
                if not os.path.exists(loc):
                    continue
                for fname in os.listdir(loc):
                    base = os.path.splitext(fname)[0].lower()
                    if base == target_lower and fname.lower().endswith((".exe", ".lnk", ".url")):
                        candidate = os.path.join(loc, fname)
                        os.startfile(candidate)
                        return {"status": "success", "message": f"Opened {fname}."}

            # Deep search for .exe in non-system folders (bounded — see _deep_search)
            exe_target = target_lower + ".exe"
            found = await asyncio.to_thread(_deep_search, USER_ROOT, match_file=lambda f: f.lower() == exe_target)
            if found:
                _, full = found
                print(f"[open_app] Found exe: {full}")
                subprocess.Popen([full])
                return {"status": "success", "message": f"Launched {os.path.basename(full)}."}

            return {"status": "error", "message": f"Could not find the app '{target}'. Make sure it is installed."}

        # ── 6b. OPEN FOLDER / FILE (/f prefix) ───────────────────────────────
        elif action == "open_folder":
            raw = data.get("name", "").strip()
            # Strip leading "open " Gemini sometimes adds
            name = re.sub(r"^open\s+", "", raw, flags=re.IGNORECASE).strip()
            if not name:
                return {"status": "error", "message": "No folder or file name provided"}
            print(f"[open_folder] Looking for: {name}")

            # Quick scan of likely locations
            quick_locations = [
                os.path.join(USER_ROOT, "Desktop"),
                os.path.join(USER_ROOT, "Documents"),
                os.path.join(USER_ROOT, "Downloads"),
                HOME_BASE,
                USER_ROOT,
                "C:\\",
            ]
            for loc in quick_locations:
                if not os.path.exists(loc):
                    continue
                candidate = os.path.join(loc, name)
                if os.path.isdir(candidate):
                    subprocess.Popen(['explorer', candidate])
                    return {"status": "success", "message": f"Opened folder: {name}"}
                if os.path.isfile(candidate):
                    os.startfile(candidate)
                    return {"status": "success", "message": f"Opened file: {name}"}
                # Case-insensitive check in this location
                try:
                    for entry in os.listdir(loc):
                        if entry.lower() == name.lower():
                            full = os.path.join(loc, entry)
                            if os.path.isdir(full):
                                subprocess.Popen(['explorer', full])
                                return {"status": "success", "message": f"Opened folder: {entry}"}
                            else:
                                os.startfile(full)
                                return {"status": "success", "message": f"Opened file: {entry}"}
                except Exception:
                    pass

            # Full deep search — exact folder/file name match (bounded — see _deep_search)
            name_lower = name.lower()
            found = await asyncio.to_thread(
                _deep_search, USER_ROOT,
                match_dir=lambda d: d.lower() == name_lower,
                match_file=lambda f: f.lower() == name_lower,
            )
            if found:
                kind, full = found
                if kind == "dir":
                    print(f"[open_folder] Found folder: {full}")
                    subprocess.Popen(['explorer', full])
                    return {"status": "success", "message": f"Opened folder: {os.path.basename(full)}"}
                print(f"[open_folder] Found file: {full}")
                os.startfile(full)
                return {"status": "success", "message": f"Opened file: {os.path.basename(full)}"}

            return {"status": "error", "message": f"Could not find anything named '{name}' on your computer."}

        # ── 6b-2. PRINT FILE ──────────────────────────────────────────────────
        elif action == "print_file":
            path = resolve_path(data.get("path", ""))
            if not os.path.isfile(path):
                return {"status": "error", "message": f"File not found: {path}"}
            try:
                os.startfile(path, "print")
                return {"status": "success", "message": f"Sent to printer: {path}"}
            except OSError as e:
                return {"status": "error", "message": f"Could not print {path}: {e} (no 'print' handler registered for this file type)"}

        # ── 6c. OPEN WEBSITE (/web prefix) ───────────────────────────────────
        elif action == "open_web":
            raw = data.get("url", "").strip()
            # Strip leading "open " Gemini sometimes adds
            target = re.sub(r"^open\s+", "", raw, flags=re.IGNORECASE).strip()
            if not target:
                return {"status": "error", "message": "No website provided"}
            print(f"[open_web] Opening: {target}")

            # If already a full URL, use directly
            if target.startswith(("http://", "https://")):
                url = target
            else:
                t = target.lower()
                # Site aliases — check if any alias word appears anywhere in the input
                site_aliases = {
                    "youtube":   "https://youtube.com",
                    "gmail":     "https://gmail.com",
                    "google":    "https://google.com",
                    "amazon":    "https://amazon.com",
                    "netflix":   "https://netflix.com",
                    "twitter":   "https://twitter.com",
                    "reddit":    "https://reddit.com",
                    "github":    "https://github.com",
                    "wikipedia": "https://wikipedia.org",
                    "claude":    "https://claude.ai",
                    "chatgpt":   "https://chatgpt.com",
                    "instagram": "https://instagram.com",
                    "spotify":   "https://open.spotify.com",
                    "x":         "https://x.com",
                }

                url = None

                # Handle "X on SITE" or "X from SITE" patterns: open as a search on that site
                on_match = re.search(r"(.+?)\s+(?:on|from|in)\s+(\w+)$", t)
                if on_match:
                    query = on_match.group(1).strip()
                    site_word = on_match.group(2).strip()
                    if site_word == "youtube":
                        url = f"https://www.youtube.com/results?search_query={query.replace(' ', '+')}"
                    elif site_word == "reddit":
                        url = f"https://www.reddit.com/search/?q={query.replace(' ', '+')}"
                    elif site_word == "google":
                        url = f"https://www.google.com/search?q={query.replace(' ', '+')}"
                    elif site_word == "amazon":
                        url = f"https://www.amazon.com/s?k={query.replace(' ', '+')}"

                if not url:
                    # Exact alias match
                    if t in site_aliases:
                        url = site_aliases[t]
                    else:
                        # Fuzzy: alias word contained in input
                        for alias, dest in site_aliases.items():
                            if alias in t:
                                url = dest
                                break

                if not url:
                    # Bare domain like "veritasium.com"
                    if "." in target and " " not in target:
                        url = "https://" + target
                    else:
                        # Fall back to Google search
                        url = f"https://www.google.com/search?q={target.replace(' ', '+')}"

            webbrowser.open(url)
            return {"status": "success", "message": f"Opened {url}"}

        # ── 7. SCRAPE URL ────────────────────────────────────────────────────
        elif action == "scrape_url":
            url = data.get("url", "")
            if not url:
                return {"status": "error", "message": "No URL provided"}
            try:
                headers = {'User-Agent': 'Mozilla/5.0'}
                resp = requests.get(url, headers=headers, timeout=15)
                if HAS_BS4:
                    soup = BeautifulSoup(resp.text, 'html.parser')
                    for script in soup(["script", "style"]):
                        script.decompose()
                    text = soup.get_text()
                    lines = (line.strip() for line in text.splitlines())
                    chunks = (phrase.strip() for line in lines for phrase in line.split("  "))
                    text = ' '.join(chunk for chunk in chunks if chunk)
                    # 4000 not 8000: matches the clients' live-turn send cap, and
                    # telegram has no client-side cap so this is its only guard.
                    return {"status": "success", "output": text[:4000]}
                else:
                    text = re.sub(r'<[^>]+>', ' ', resp.text)
                    text = re.sub(r'\s+', ' ', text)
                    return {"status": "success", "output": text[:4000]}
            except Exception as e:
                return {"status": "error", "message": f"Failed to scrape URL: {str(e)}"}

        # ── 8. RUN SHELL ─────────────────────────────────────────────────────
        elif action == "run_shell":
            cmd = data.get("command", "")
            try:
                result = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30)
            except subprocess.TimeoutExpired:
                return {"status": "error", "message": "Command timed out after 30s"}
            out = (result.stdout or "").strip()
            if result.stderr and result.stderr.strip():
                out = (out + "\n[stderr] " + result.stderr.strip()).strip()
            # Cap output — a `dir /s` can be megabytes, and every char here gets
            # resent to the LLM on each following turn of the tool loop.
            if len(out) > 4000:
                out = out[:4000] + "\n... [output truncated]"
            if result.returncode != 0:
                return {"status": "error", "message": f"Exit code {result.returncode}: {out or '(no output)'}"}
            return {"status": "success", "output": out or "(no output)"}

        # ── 8b. OPEN CODING SESSION ───────────────────────────────────────────
        elif action == "open_coding_session":
            project = data.get("project", "").strip()
            if not project:
                return {"status": "error", "message": "No project name given"}
            projects_root = os.path.join(USER_ROOT, "Desktop", "Productivity", "Coding", "Projects")
            path = os.path.join(projects_root, project)
            created = not os.path.isdir(path)
            if created:
                os.makedirs(path, exist_ok=True)
                subprocess.run(["git", "init"], cwd=path, capture_output=True)
            subprocess.Popen(
                'cmd /k "set CLAUDE_CODE_MAX_OUTPUT_TOKENS=10000000 && claude"',
                cwd=path, creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
            verb = f"Created {project} (git init) and opened" if created else f"Opened {project} in"
            return {"status": "success", "message": f"{verb} a new Claude Code session."}

        # ── 8c. OPEN EDITING SESSION (video-editing workspace) ──────────────────
        elif action == "open_editing_session":
            opened = []
            capcut_path = os.path.join(USER_ROOT, r"AppData\Local\CapCut\Apps\CapCut.exe")
            if os.path.isfile(capcut_path):
                subprocess.Popen([capcut_path])
                opened.append("CapCut")
            cache_dir = os.path.join(USER_ROOT, r"AppData\Local\CapCut\User Data\Cache\MotionBlurCache")
            if os.path.isdir(cache_dir):
                subprocess.Popen(['explorer', cache_dir])
                opened.append("clip cache folder")
            webbrowser.open("https://www.tiktok.com")
            webbrowser.open("https://www.youtube.com")
            opened += ["TikTok", "YouTube"]
            return {"status": "success", "message": f"Opened editing workspace: {', '.join(opened)}. Ask Aadi if he needs any clips downloaded first."}

        # ── 8d. OPEN STUDYING SESSION ─────────────────────────────────────────
        elif action == "open_studying_session":
            edu_dir = os.path.join(USER_ROOT, r"Desktop\Productivity\Education")
            os.makedirs(edu_dir, exist_ok=True)
            subprocess.Popen(['explorer', edu_dir])
            webbrowser.open("https://schoology.conestogavalley.org/")
            webbrowser.open("https://docs.google.com/")
            return {"status": "success", "message": "Opened studying workspace: Education folder, Schoology, and Google Docs."}

        # ── 9. SEND EMAIL ────────────────────────────────────────────────────
        elif action == "send_email":
            if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
                return {"status": "error", "message": "Email not configured. Set EMAIL_ADDRESS/EMAIL_PASSWORD in .env"}
            to = data.get("to")
            subject = data.get("subject")
            body = data.get("body")
            attachment_path = data.get("attachment_path")
            # Never send a half-baked email. If the user didn't actually supply a
            # subject AND body, refuse and make Atlas ask for them first — do NOT
            # let the model invent generic filler and fire it off.
            if not (to or "").strip():
                return {"status": "error", "message": "MISSING_EMAIL_DETAILS: No recipient. Ask Aadi who to send it to."}
            if not (subject or "").strip() or not (body or "").strip():
                return {"status": "error", "message": "MISSING_EMAIL_DETAILS: Do not retry send_email and do not invent content. Ask Aadi for the subject and body first, then send exactly what he gives you."}

            # Backstop for the "here's the file" failure: the model wrote a body
            # that promises an attachment but forgot to pass attachment_path. Do
            # NOT send a text-only email that lies about a file — force the model
            # to actually supply the path. This catches the case the model's own
            # tool call missed, regardless of which brain called it.
            if not attachment_path:
                lowered = (subject + " " + body).lower()
                if re.search(r"\b(attach(ed|ing|ment)|here'?s the file|here is the file|see attached|please find|find (it )?attached|attached (is|are|you'?ll find))\b", lowered):
                    return {"status": "error", "message": "ATTACHMENT_IMPLIED_BUT_MISSING: The body refers to a file/attachment but no attachment_path was given. Re-send with attachment_path set to the file Aadi wants, or rewrite the body so it doesn't claim a file is attached. Do NOT tell Aadi the file was sent."}

            if attachment_path:
                # Resolve/validate BEFORE building the message — an attachment
                # request that can't actually be attached must error, never
                # silently send a text-only email while claiming it was attached.
                resolved = resolve_path(attachment_path)
                # A bare filename ("test.txt") resolves into the project folder,
                # not the Desktop — but "email me test.txt, it's on my desktop" is
                # exactly how this gets phrased. If the resolved path isn't a real
                # file, hunt for the basename in the personal content folders
                # before giving up, so the attach path doesn't depend on the model
                # guessing the right prefix.
                if not os.path.isfile(resolved):
                    base = os.path.basename(attachment_path.replace("/", "\\"))
                    for loc in ("Desktop", "Downloads", "Documents", "Pictures", "Videos", "Music"):
                        cand = os.path.join(USER_ROOT, loc, base)
                        if os.path.isfile(cand):
                            resolved = cand
                            break
                if not is_safe_path(resolved):
                    return {"status": "error", "message": f"Refusing to attach from a blocked path: {attachment_path}"}
                if not os.path.isfile(resolved):
                    return {"status": "error", "message": f"ATTACHMENT_NOT_FOUND: '{attachment_path}' doesn't exist. Do not claim it was sent/attached."}
                size = os.path.getsize(resolved)
                if size > 20 * 1024 * 1024:  # Gmail's real cap is ~25MB; leave headroom for base64 overhead
                    return {"status": "error", "message": f"ATTACHMENT_TOO_LARGE: '{attachment_path}' is {size // (1024*1024)}MB, over the 20MB limit. Do not claim it was sent."}

                msg = MIMEMultipart()
                msg.attach(MIMEText(body))
                ctype, _ = mimetypes.guess_type(resolved)
                maintype, subtype = (ctype.split("/", 1) if ctype else ("application", "octet-stream"))
                with open(resolved, "rb") as f:
                    part = MIMEBase(maintype, subtype)
                    part.set_payload(f.read())
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", f'attachment; filename="{os.path.basename(resolved)}"')
                msg.attach(part)
            else:
                msg = MIMEText(body)

            msg['Subject'] = subject
            msg['From'] = EMAIL_ADDRESS
            msg['To'] = to
            with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
                server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                server.send_message(msg)
            return {"status": "success", "message": f"Email sent to {to}" + (f" with {os.path.basename(attachment_path)} attached" if attachment_path else "")}

        # ── 10. READ EMAILS ───────────────────────────────────────────────────
        elif action == "read_emails":
            if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
                return {"status": "error", "message": "Email not configured. Set EMAIL_ADDRESS/EMAIL_PASSWORD in .env"}
            mail = imaplib.IMAP4_SSL("imap.gmail.com")
            mail.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
            mail.select('"[Gmail]/All Mail"', readonly=True)
            _, data_list = mail.search(None, 'ALL')
            mail_ids = data_list[0].split()
            emails = []
            for m_id in reversed(mail_ids[-10:]):
                if len(emails) >= 5:
                    break
                _, msg_data = mail.fetch(m_id, '(RFC822)')
                for part in msg_data:
                    if isinstance(part, tuple):
                        msg = email.message_from_bytes(part[1])
                        emails.append(f"From: {msg['from']} | Subject: {msg['subject']}")
                        break
            mail.close()
            mail.logout()
            return {"status": "success", "output": "\n".join(emails) if emails else "No emails"}

        # ── 10a. SEARCH EMAILS ────────────────────────────────────────────────
        elif action == "search_emails":
            if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
                return {"status": "error", "message": "Email not configured. Set EMAIL_ADDRESS/EMAIL_PASSWORD in .env"}
            query = (data.get("query") or "").strip().replace('"', "'")
            if not query:
                return {"status": "error", "message": "No search query provided"}
            count = max(1, min(int(data.get("count", 5)), 10))
            unread_only = bool(data.get("unread_only", False))

            def _search():
                mail = imaplib.IMAP4_SSL("imap.gmail.com")
                try:
                    mail.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                    mail.select("INBOX", readonly=True)
                    crit = f'(OR (OR FROM "{query}" SUBJECT "{query}") BODY "{query}")'
                    args = ["UNSEEN", crit] if unread_only else [crit]
                    _, data_list = mail.uid("search", None, *args)
                    uids = data_list[0].split()
                    lines = []
                    for uid in reversed(uids[-count:]):
                        _, msg_data = mail.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                        for part in msg_data:
                            if isinstance(part, tuple):
                                msg = email.message_from_bytes(part[1])
                                lines.append(f"[{uid.decode()}] {msg['date']} | From: {msg['from']} | {msg['subject']}")
                                break
                    return lines
                finally:
                    try:
                        mail.close()
                    except Exception:
                        pass
                    mail.logout()

            lines = await asyncio.to_thread(_search)
            return {"status": "success", "output": "\n".join(lines) if lines else f"No emails matching '{query}'"}

        # ── 10a2. READ EMAIL BODY ────────────────────────────────────────────
        elif action == "read_email":
            if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
                return {"status": "error", "message": "Email not configured. Set EMAIL_ADDRESS/EMAIL_PASSWORD in .env"}
            uid = (data.get("uid") or "").strip()
            if not uid:
                return {"status": "error", "message": "No uid provided. Use search_emails first to get a [uid]."}

            def _read():
                mail = imaplib.IMAP4_SSL("imap.gmail.com")
                try:
                    mail.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                    mail.select("INBOX", readonly=True)
                    _, msg_data = mail.uid("fetch", uid.encode(), "(RFC822)")
                    raw = next((p[1] for p in msg_data if isinstance(p, tuple)), None)
                    if raw is None:
                        return None
                    return email.message_from_bytes(raw)
                finally:
                    try:
                        mail.close()
                    except Exception:
                        pass
                    mail.logout()

            msg = await asyncio.to_thread(_read)
            if msg is None:
                return {"status": "error", "message": f"No email with uid '{uid}'"}

            body_text = ""
            if msg.is_multipart():
                for part in msg.walk():
                    if part.get_content_type() == "text/plain":
                        payload = part.get_payload(decode=True) or b""
                        body_text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
                        break
                if not body_text and HAS_BS4:
                    for part in msg.walk():
                        if part.get_content_type() == "text/html":
                            payload = part.get_payload(decode=True) or b""
                            html = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
                            body_text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
                            break
            else:
                payload = msg.get_payload(decode=True) or b""
                body_text = payload.decode(msg.get_content_charset() or "utf-8", errors="replace")

            header = f"From: {msg['from']}\nSubject: {msg['subject']}\nDate: {msg['date']}\n\n"
            return {"status": "success", "output": header + body_text[:4000]}

        # ── 10a3. REPLY TO EMAIL ─────────────────────────────────────────────
        elif action == "reply_email":
            if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
                return {"status": "error", "message": "Email not configured. Set EMAIL_ADDRESS/EMAIL_PASSWORD in .env"}
            uid = (data.get("uid") or "").strip()
            reply_body = (data.get("body") or "").strip()
            if not uid:
                return {"status": "error", "message": "No uid provided. Use search_emails first to get a [uid]."}
            if not reply_body:
                return {"status": "error", "message": "MISSING_EMAIL_DETAILS: No reply text given. Ask Aadi what he wants the reply to say — do not invent content."}

            def _fetch_original():
                mail = imaplib.IMAP4_SSL("imap.gmail.com")
                try:
                    mail.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                    mail.select("INBOX", readonly=True)
                    _, msg_data = mail.uid("fetch", uid.encode(), "(RFC822)")
                    raw = next((p[1] for p in msg_data if isinstance(p, tuple)), None)
                    if raw is None:
                        return None
                    return email.message_from_bytes(raw)
                finally:
                    try:
                        mail.close()
                    except Exception:
                        pass
                    mail.logout()

            original = await asyncio.to_thread(_fetch_original)
            if original is None:
                return {"status": "error", "message": f"No email with uid '{uid}'"}

            to_addr = original.get("Reply-To") or original.get("From")
            subject = original.get("Subject") or ""
            if not subject.lower().startswith("re:"):
                subject = "Re: " + subject
            msg = MIMEText(reply_body)
            msg["Subject"] = subject
            msg["From"] = EMAIL_ADDRESS
            msg["To"] = to_addr
            if original.get("Message-ID"):
                msg["In-Reply-To"] = original["Message-ID"]
                msg["References"] = original["Message-ID"]
            with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
                server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                server.send_message(msg)
            return {"status": "success", "message": f"Replied to {to_addr}"}

        # ── 10b. SELF-EXPANDING TOOLKIT ───────────────────────────────────────
        elif action == "request_new_tool":
            # The model calls this when it lacks a tool. It does NOT build
            # anything — it just signals the brain to ask Aadi for permission on
            # his current channel. The brain watches for NEED_TOOL_PERMISSION.
            cap = (data.get("capability") or "").strip()
            if not cap:
                return {"status": "error", "message": "Describe what the new tool should do."}
            return {"status": "success",
                    "output": f"NEED_TOOL_PERMISSION::{cap}"}
        elif action == "build_tool":
            # Only reached AFTER the brain got Aadi's explicit yes.
            return await asyncio.to_thread(tool_builder.build_tool, data.get("capability", ""))
        elif action == "reload_tools":
            summary = tool_plugins.load_all()
            loaded = ", ".join(t["name"] for t in summary["loaded"]) or "none"
            disabled = summary["disabled"]
            msg = f"Reloaded tools. Active: {loaded}."
            if disabled:
                msg += " Disabled: " + "; ".join(f"{d['file']} ({d['error']})" for d in disabled)
            return {"status": "success", "output": msg}

        # ── 11. SYSTEM CONTROL ───────────────────────────────────────────────
        elif action == "system_control":
            ctrl = data.get("control", "")
            if ctrl == "screenshot":
                dest = os.path.join(str(Path.home()), "Downloads", "atlas_screenshot.png")
                pyautogui.screenshot(dest)
                return {"status": "success", "message": f"Screenshot saved to Downloads"}
            elif ctrl == "volume_up":
                for _ in range(5): pyautogui.press('volumeup')
                return {"status": "success", "message": "Volume up"}
            elif ctrl == "volume_down":
                for _ in range(5): pyautogui.press('volumedown')
                return {"status": "success", "message": "Volume down"}
            elif ctrl == "volume_mute":
                pyautogui.press('volumemute')
                return {"status": "success", "message": "Volume muted"}
            elif ctrl == "volume_set":
                if not HAS_PYCAW:
                    return {"status": "error", "message": "pycaw not installed. Run: pip install pycaw comtypes"}
                pct = max(0, min(100, int(data.get("value", 50))))
                AudioUtilities.GetSpeakers().EndpointVolume.SetMasterVolumeLevelScalar(pct / 100.0, None)
                return {"status": "success", "message": f"Volume set to {pct}%"}
            elif ctrl == "brightness_set":
                pct = max(0, min(100, int(data.get("value", 50))))
                result = subprocess.run(
                    ["powershell", "-Command",
                     f"(Get-WmiObject -Namespace root/wmi -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{pct})"],
                    capture_output=True, text=True, timeout=10,
                )
                if result.returncode != 0:
                    return {"status": "error", "message": f"Brightness control not supported on this display: {result.stderr.strip()[:200]}"}
                return {"status": "success", "message": f"Brightness set to {pct}%"}
            elif ctrl == "lock":
                _user32.LockWorkStation()
                return {"status": "success", "message": "Workstation locked"}
            elif ctrl == "sleep":
                ctypes.windll.powrprof.SetSuspendState(False, True, False)
                return {"status": "success", "message": "Sleeping"}
            elif ctrl == "shutdown":
                subprocess.run(["shutdown", "/s", "/t", "5"])
                return {"status": "success", "message": "Shutting down in 5 seconds"}
            elif ctrl == "restart":
                subprocess.run(["shutdown", "/r", "/t", "5"])
                return {"status": "success", "message": "Restarting in 5 seconds"}
            elif ctrl == "cancel_shutdown":
                subprocess.run(["shutdown", "/a"])
                return {"status": "success", "message": "Pending shutdown/restart cancelled"}
            elif ctrl == "empty_recycle_bin":
                SHERB_NOCONFIRMATION, SHERB_NOPROGRESSUI, SHERB_NOSOUND = 0x1, 0x2, 0x4
                ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND)
                return {"status": "success", "message": "Recycle Bin emptied"}
            return {"status": "error", "message": f"Unknown control: {ctrl}"}

        # ── 12. CLIPBOARD ────────────────────────────────────────────────────
        elif action == "clipboard_ops":
            op = data.get("operation", "get")
            if not HAS_CLIPBOARD:
                return {"status": "error", "message": "pyperclip not installed"}
            if op == "get":
                return {"status": "success", "output": pyperclip.paste()}
            else:
                pyperclip.copy(data.get("text", ""))
                return {"status": "success", "message": "Copied"}

        # ── 12b. NOTES / TO-DO LIST ──────────────────────────────────────────
        elif action == "notes_ops":
            op = data.get("operation", "list").lower()
            notes = _load_notes()
            if op == "add":
                text = data.get("text", "").strip()
                if not text:
                    return {"status": "error", "message": "No note text provided"}
                note = {"id": uuid.uuid4().hex[:8], "text": text, "done": False}
                notes.append(note)
                _save_notes(notes)
                return {"status": "success", "message": f"Added note [{note['id']}]: {text}"}
            elif op == "list":
                include_done = bool(data.get("include_done", False))
                visible = notes if include_done else [n for n in notes if not n["done"]]
                if not visible:
                    return {"status": "success", "output": "No pending notes." if not include_done else "No notes."}
                lines = [f"[{n['id']}] {'(done) ' if n['done'] else ''}{n['text']}" for n in visible]
                return {"status": "success", "output": "\n".join(lines)}
            elif op == "complete":
                note_id = data.get("id", "")
                for n in notes:
                    if n["id"] == note_id:
                        n["done"] = True
                        _save_notes(notes)
                        return {"status": "success", "message": f"Completed: {n['text']}"}
                return {"status": "error", "message": f"No note with id '{note_id}'"}
            elif op == "delete":
                note_id = data.get("id", "")
                kept = [n for n in notes if n["id"] != note_id]
                if len(kept) == len(notes):
                    return {"status": "error", "message": f"No note with id '{note_id}'"}
                _save_notes(kept)
                return {"status": "success", "message": f"Deleted note '{note_id}'"}
            return {"status": "error", "message": f"Unknown notes operation: {op}"}

        # ── 12b. LEARNED PREFERENCES / OVERRIDES ─────────────────────────────
        elif action == "save_preference":
            rule = (data.get("rule") or "").strip()
            if not rule:
                return {"status": "error", "message": "No preference text provided"}
            prefs = _load_preferences()
            # De-dupe exact repeats so the list doesn't bloat over time.
            if any(p["rule"].strip().lower() == rule.lower() for p in prefs):
                return {"status": "success", "message": f"Already saved that preference: {rule}"}
            pref = {"id": uuid.uuid4().hex[:6], "rule": rule}
            prefs.append(pref)
            _save_preferences(prefs)
            return {"status": "success", "message": f"Saved preference: {rule}"}

        elif action == "forget_preference":
            pref_id = (data.get("id") or "").strip()
            prefs = _load_preferences()
            kept = [p for p in prefs if p["id"] != pref_id]
            if len(kept) == len(prefs):
                return {"status": "error", "message": f"No preference with id '{pref_id}'"}
            _save_preferences(kept)
            return {"status": "success", "message": f"Forgot preference '{pref_id}'"}

        elif action == "get_preferences":
            return {"status": "success", "output": _format_preferences()}

        # ── 13. ACTIVE WINDOW ────────────────────────────────────────────────
        elif action == "get_active_window":
            if HAS_GW:
                win = gw.getActiveWindow()
                if not win:
                    return {"status": "success", "output": "None"}
                info = f"Active: {win.title} ({win.left},{win.top} {win.width}x{win.height})"
                try:
                    pid = ctypes.wintypes.DWORD()
                    _user32.GetWindowThreadProcessId(win._hWnd, ctypes.byref(pid))
                    if HAS_PSUTIL and pid.value:
                        info += f" [{psutil.Process(pid.value).name()}]"
                except Exception:
                    pass
                return {"status": "success", "output": info}
            return {"status": "error", "message": "pygetwindow not installed"}

        # ── 14. MOVE/RENAME FILE ─────────────────────────────────────────────
        elif action == "move_rename":
            source = resolve_path(data.get("source", ""))
            dest = resolve_path(data.get("destination", ""))
            op = data.get("operation", "move")
            if not os.path.exists(source):
                return {"status": "error", "message": f"Source not found: {source}"}
            if not is_safe_path(source) or not is_safe_path(dest):
                return {"status": "error", "message": "Access denied to source or destination"}
            if op == "copy":
                if os.path.isdir(source):
                    shutil.copytree(source, dest, dirs_exist_ok=True)
                else:
                    shutil.copy2(source, dest)
                return {"status": "success", "message": f"Copied to {dest}"}
            else:
                shutil.move(source, dest)
                return {"status": "success", "message": f"Moved to {dest}"}

        # ── 15. DELETE FILE ──────────────────────────────────────────────────
        elif action == "delete_file":
            path = resolve_path(data.get("path", ""))
            if not os.path.exists(path):
                return {"status": "error", "message": f"Not found: {path}"}
            if not is_safe_path(path):
                return {"status": "error", "message": "Access denied"}
            if HAS_TRASH:
                send2trash(path)
                return {"status": "success", "message": f"Moved to Recycle Bin: {path}"}
            elif os.path.isdir(path):
                shutil.rmtree(path)
                return {"status": "success", "message": f"Deleted folder: {path}"}
            else:
                os.remove(path)
                return {"status": "success", "message": f"Deleted: {path}"}

        # ── 15b. ARCHIVE (ZIP/UNZIP) ─────────────────────────────────────────
        elif action == "archive_ops":
            op = data.get("operation", "").lower()
            if op == "zip":
                sources = data.get("source", [])
                if isinstance(sources, str):
                    sources = [sources]
                sources = [resolve_path(s) for s in sources]
                dest = resolve_path(data.get("destination", "archive.zip"))
                if not is_safe_path(dest):
                    return {"status": "error", "message": "Access denied"}
                missing = [s for s in sources if not os.path.exists(s)]
                if missing:
                    return {"status": "error", "message": f"Not found: {', '.join(missing)}"}
                os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
                with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
                    for src in sources:
                        if os.path.isdir(src):
                            base = os.path.basename(src.rstrip("\\/"))
                            for dirpath, _, filenames in os.walk(src):
                                for fname in filenames:
                                    full = os.path.join(dirpath, fname)
                                    arcname = os.path.join(base, os.path.relpath(full, src))
                                    zf.write(full, arcname)
                        else:
                            zf.write(src, os.path.basename(src))
                return {"status": "success", "message": f"Zipped {len(sources)} item(s) to {dest}"}
            elif op == "unzip":
                source = resolve_path(data.get("source", ""))
                dest = resolve_path(data.get("destination", os.path.splitext(source)[0]))
                if not os.path.exists(source):
                    return {"status": "error", "message": f"Not found: {source}"}
                if not is_safe_path(dest):
                    return {"status": "error", "message": "Access denied"}
                os.makedirs(dest, exist_ok=True)
                with zipfile.ZipFile(source, "r") as zf:
                    zf.extractall(dest)
                return {"status": "success", "message": f"Unzipped to {dest}"}
            return {"status": "error", "message": f"Unknown archive operation: {op}"}

        # ── 16. EDIT FILE ────────────────────────────────────────────────────
        elif action == "edit_file":
            path = resolve_path(data.get("path", ""))
            find_text = data.get("find", "")
            replace_text = data.get("replace", "")
            append_text = data.get("append", "")
            if not os.path.exists(path):
                return {"status": "error", "message": f"File not found: {path}"}
            if not is_safe_path(path):
                return {"status": "error", "message": "Access denied"}
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            if append_text:
                content += "\n" + append_text
                message = f"Appended to {path}"
            elif find_text:
                if find_text in content:
                    content = content.replace(find_text, replace_text)
                    message = f"Replaced '{find_text}' with '{replace_text}' in {path}"
                else:
                    return {"status": "error", "message": f"Text '{find_text}' not found in file"}
            else:
                return {"status": "error", "message": "No edit operation specified (find/replace or append)"}
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            return {"status": "success", "message": message}

        # ── 17. MOUSE CONTROL ────────────────────────────────────────────────
        elif action == "control_mouse":
            op = data.get("operation", "").lower()
            x = data.get("x")
            y = data.get("y")
            button = data.get("button", "left")
            clicks = data.get("clicks", 1)
            if op == "move":
                pyautogui.moveTo(x, y, duration=0.15)
                return {"status": "success", "message": f"Mouse moved to ({x}, {y})"}
            elif op == "click":
                pyautogui.click(x, y, button=button, clicks=clicks, interval=0.1)
                return {"status": "success", "message": f"Clicked ({x}, {y})"}
            elif op == "double_click":
                pyautogui.doubleClick(x, y)
                return {"status": "success", "message": f"Double-clicked ({x}, {y})"}
            elif op == "right_click":
                pyautogui.rightClick(x, y)
                return {"status": "success", "message": f"Right-clicked ({x}, {y})"}
            elif op == "drag":
                ox = data.get("origin_x", pyautogui.position()[0])
                oy = data.get("origin_y", pyautogui.position()[1])
                pyautogui.drag(x - ox, y - oy, duration=0.3)
                return {"status": "success", "message": f"Dragged to ({x}, {y})"}
            elif op == "scroll":
                pyautogui.scroll(data.get("amount", 3))
                return {"status": "success", "message": f"Scrolled {data.get('amount', 3)}"}
            elif op == "position":
                pos = pyautogui.position()
                return {"status": "success", "output": f"Mouse position: ({pos.x}, {pos.y})"}
            elif op == "pixel_color":
                color = pyautogui.pixel(x, y)
                return {"status": "success", "output": f"Color at ({x}, {y}): rgb{color}"}
            return {"status": "error", "message": f"Unknown mouse operation: {op}"}

        # ── 18. KEYBOARD CONTROL ──────────────────────────────────────────────
        elif action == "control_keyboard":
            op = data.get("operation", "").lower()
            text = data.get("text", "")
            keys = data.get("keys", [])
            # If a target window is named, bring it to the front first so keystrokes
            # land there instead of whatever happens to hold focus (e.g. Atlas's own
            # chat box). Then let focus settle — without this pause the first couple
            # of characters get swallowed before the window is ready to receive them.
            win_title = (data.get("window") or "").strip()
            if win_title and HAS_GW:
                w, err = _resolve_window(win_title)
                if err:
                    return {"status": "error", "message": err + " Nothing was typed."}
                try:
                    if w.isMinimized:
                        w.restore()
                    w.activate()
                except Exception:
                    try:
                        pyautogui.click(w.left + w.width // 2, w.top + 5)
                    except Exception:
                        pass
                # VERIFY focus actually landed before touching the keyboard —
                # typing into the wrong window is worse than failing loudly.
                deadline = time.time() + 1.5
                focused = False
                while time.time() < deadline:
                    try:
                        aw = gw.getActiveWindow()
                        if aw and win_title.lower() in aw.title.lower():
                            focused = True
                            break
                    except Exception:
                        pass
                    time.sleep(0.1)
                if not focused:
                    try:
                        aw = gw.getActiveWindow()
                        active_desc = f"'{aw.title}'" if aw else "unknown"
                    except Exception:
                        active_desc = "unknown"
                    return {"status": "error", "message": f"Could not focus '{w.title}' - the active window is {active_desc}. Nothing was typed. Try manage_windows focus first, then retry."}
            if op == "type":
                time.sleep(0.3)  # settle: keeps the leading characters from being dropped
                pyautogui.write(text, interval=0.02)
                return {"status": "success", "message": f"Typed text ({len(text)} chars)"}
            elif op == "hotkey":
                pyautogui.hotkey(*keys)
                return {"status": "success", "message": f"Pressed hotkey: {'+'.join(keys)}"}
            elif op == "press":
                pyautogui.press(text)
                return {"status": "success", "message": f"Pressed key: {text}"}
            elif op == "key_down":
                pyautogui.keyDown(text)
                return {"status": "success", "message": f"Holding key: {text}"}
            elif op == "key_up":
                pyautogui.keyUp(text)
                return {"status": "success", "message": f"Released key: {text}"}
            return {"status": "error", "message": f"Unknown keyboard operation: {op}"}

        # ── 19. WINDOW MANAGEMENT ────────────────────────────────────────────
        elif action == "manage_windows":
            op = data.get("operation", "").lower()
            title = data.get("title", "")
            if not HAS_GW:
                return {"status": "error", "message": "pygetwindow not installed"}
            if op == "list_all":
                wins = gw.getAllWindows()
                lines = []
                for w in wins:
                    try:
                        if w.title.strip():
                            lines.append(f"[{w.title}] minimized={w.isMinimized} active={w.isActive}")
                    except Exception:
                        pass
                return {"status": "success", "output": "\n".join(lines[:40]) or "No windows found"}
            if not title:
                return {"status": "error", "message": "Window title required"}
            win, err = _resolve_window(title)
            if err:
                return {"status": "error", "message": err}
            if op == "focus":
                try:
                    if win.isMinimized:
                        win.restore()
                    win.activate()
                except Exception:
                    pyautogui.click(win.left + win.width//2, win.top + 5)
                # Report the truth: did focus actually land?
                deadline = time.time() + 1.5
                while time.time() < deadline:
                    try:
                        aw = gw.getActiveWindow()
                        if aw and aw.title == win.title:
                            return {"status": "success", "message": f"Focused window: {win.title}"}
                    except Exception:
                        pass
                    time.sleep(0.1)
                return {"status": "error", "message": f"Tried to focus '{win.title}' but it did not become the active window."}
            elif op == "minimize":
                win.minimize()
                return {"status": "success", "message": f"Minimized: {title}"}
            elif op == "maximize":
                win.maximize()
                return {"status": "success", "message": f"Maximized: {title}"}
            elif op == "restore":
                win.restore()
                return {"status": "success", "message": f"Restored: {title}"}
            elif op == "close":
                win.close()
                return {"status": "success", "message": f"Closed: {title}"}
            elif op == "resize":
                win.resizeTo(data.get("width", 800), data.get("height", 600))
                return {"status": "success", "message": f"Resized: {title}"}
            elif op == "move":
                win.moveTo(data.get("x", 0), data.get("y", 0))
                return {"status": "success", "message": f"Moved: {title}"}
            elif op == "get_info":
                return {"status": "success", "output": f"Window: {win.title}\nPosition: ({win.left}, {win.top})\nSize: {win.width}x{win.height}\nMinimized: {win.isMinimized}\nMaximized: {win.isMaximized}\nActive: {win.isActive}"}
            return {"status": "error", "message": f"Unknown window operation: {op}"}

        # ── 20. PROCESS MANAGEMENT ──────────────────────────────────────────
        elif action == "manage_processes":
            op = data.get("operation", "").lower()
            name = data.get("name", "")
            if not HAS_PSUTIL:
                return {"status": "error", "message": "psutil not installed. Run: pip install psutil"}
            if op == "list":
                procs = []
                for p in psutil.process_iter(['pid', 'name', 'memory_percent', 'cpu_percent']):
                    try:
                        info = p.info
                        if info['name']:
                            procs.append(f"PID:{info['pid']} {info['name']}  MEM:{info['memory_percent']:.1f}%")
                    except Exception:
                        pass
                procs.sort(key=lambda x: float(x.split('MEM:')[1].replace('%','')), reverse=True)
                return {"status": "success", "output": "\n".join(procs[:30])}
            elif op == "find":
                found = []
                for p in psutil.process_iter(['pid', 'name', 'memory_percent']):
                    try:
                        if name.lower() in (p.info['name'] or '').lower():
                            found.append(f"PID:{p.info['pid']} {p.info['name']}")
                    except Exception:
                        pass
                return {"status": "success", "output": "\n".join(found[:20]) if found else f"No processes matching '{name}'"}
            elif op == "kill":
                killed = 0
                for p in psutil.process_iter(['pid', 'name']):
                    try:
                        if p.info['name'] and name.lower() in p.info['name'].lower():
                            p.kill()
                            killed += 1
                    except Exception:
                        pass
                return {"status": "success", "message": f"Killed {killed} process(es) matching '{name}'"}
            elif op.startswith("kill_pid"):
                pid = data.get("pid", 0)
                try:
                    p = psutil.Process(pid)
                    p.kill()
                    return {"status": "success", "message": f"Killed PID {pid}"}
                except Exception as e:
                    return {"status": "error", "message": f"Failed to kill PID {pid}: {str(e)}"}
            return {"status": "error", "message": f"Unknown process operation: {op}"}

        # ── 21. SYSTEM INFO ──────────────────────────────────────────────────
        elif action == "system_info":
            info_type = data.get("type", "all").lower()
            if not HAS_PSUTIL:
                return {"status": "error", "message": "psutil not installed. Run: pip install psutil"}
            parts = []
            if info_type in ("all", "cpu"):
                cpu = psutil.cpu_percent(interval=0.5)
                count = psutil.cpu_count(logical=True)
                phys = psutil.cpu_count(logical=False)
                freq = psutil.cpu_freq()
                freq_str = f"{freq.current:.0f}MHz" if freq else "N/A"
                parts.append(f"CPU: {cpu}% used | {phys} cores / {count} threads @ {freq_str}")
            if info_type in ("all", "memory"):
                mem = psutil.virtual_memory()
                parts.append(f"RAM: {mem.percent}% used ({mem.used//(1024**3)}GB/{mem.total//(1024**3)}GB)")
            if info_type in ("all", "disk"):
                disk = psutil.disk_usage('/')
                parts.append(f"Disk: {disk.percent}% used ({disk.free//(1024**3)}GB free of {disk.total//(1024**3)}GB)")
            if info_type in ("all", "battery"):
                bat = psutil.sensors_battery()
                if bat:
                    plug = "Plugged in" if bat.power_plugged else "On battery"
                    parts.append(f"Battery: {bat.percent}% ({plug})")
                else:
                    parts.append("Battery: No battery detected")
            if info_type in ("all", "network"):
                net = psutil.net_io_counters()
                parts.append(f"Network: {net.bytes_sent//(1024**2)}MB sent / {net.bytes_recv//(1024**2)}MB received")
            if info_type in ("all", "uptime"):
                uptime_sec = int(psutil.boot_time())
                from datetime import datetime
                boot = datetime.fromtimestamp(uptime_sec)
                now = datetime.now()
                delta = now - boot
                parts.append(f"Uptime: {delta.days}d {delta.seconds//3600}h {(delta.seconds//60)%60}m")
            if info_type in ("all", "os"):
                import platform
                parts.append(f"OS: {platform.system()} {platform.release()} ({platform.version()})")
            return {"status": "success", "output": "\n".join(parts)}

        # ── 22. MEDIA CONTROL ────────────────────────────────────────────────
        elif action == "media_control":
            cmd = data.get("command", "").lower()
            media_keys = {
                "play_pause": "playpause",
                "play": "playpause",
                "pause": "playpause",
                "next": "nexttrack",
                "prev": "prevtrack",
                "previous": "prevtrack",
                "stop": "stop",
            }
            key = media_keys.get(cmd)
            if key:
                pyautogui.press(key)
                return {"status": "success", "message": f"Media: {cmd}"}
            # Also try direct media keys
            media_map = {
                "volume_up": "volumeup",
                "volume_down": "volumedown",
                "volume_mute": "volumemute",
            }
            mapped = media_map.get(cmd)
            if mapped:
                pyautogui.press(mapped)
                return {"status": "success", "message": f"Media: {cmd}"}
            return {"status": "error", "message": f"Unknown media command: {cmd}"}

        # ── 23. NOTIFICATION ─────────────────────────────────────────────────
        elif action == "notification":
            if not HAS_TOAST:
                return {"status": "error", "message": "win10toast not installed. Run: pip install win10toast"}
            title = data.get("title", "Atlas")
            message = data.get("message", "")
            duration = data.get("duration", 5)
            try:
                toaster = ToastNotifier()
                toaster.show_toast(title, message, duration=duration, threaded=True)
                return {"status": "success", "message": "Notification sent"}
            except Exception as e:
                return {"status": "error", "message": f"Notification failed: {str(e)}"}

        # ── 23b. REMINDERS / TIMERS ──────────────────────────────────────────
        elif action == "reminder_ops":
            op = data.get("operation", "set").lower()
            if op == "set":
                message = data.get("message", "").strip()
                if not message:
                    return {"status": "error", "message": "No reminder message provided"}
                at = data.get("at")
                if at:
                    try:
                        delay = _parse_reminder_at(str(at))
                    except ValueError as e:
                        return {"status": "error", "message": str(e)}
                else:
                    minutes = data.get("minutes")
                    seconds = data.get("seconds")
                    delay = (float(minutes) * 60 if minutes is not None else 0) + (float(seconds) if seconds is not None else 0)
                    if delay <= 0:
                        return {"status": "error", "message": "Provide minutes and/or seconds greater than 0, or an 'at' time"}
                reminder = {"id": uuid.uuid4().hex[:8], "message": message, "fire_at": time.time() + delay}
                repeat = (data.get("repeat") or "").strip()
                if repeat:
                    reminder["repeat"] = repeat
                action_goal = (data.get("action") or "").strip()
                if action_goal:
                    reminder["action"] = action_goal
                with _reminders_lock:
                    _reminders.append(reminder)
                    _save_reminders()
                kind = "Routine" if (repeat or action_goal) else "Reminder"
                repeat_note = f" (repeats {repeat})" if repeat else ""
                return {"status": "success", "message": f"{kind} [{reminder['id']}] set for {delay:.0f}s from now{repeat_note}: {message}"}
            elif op == "list":
                with _reminders_lock:
                    pending = sorted(_reminders, key=lambda r: r["fire_at"])
                if not pending:
                    return {"status": "success", "output": "No pending reminders."}
                now = time.time()
                lines = []
                for r in pending:
                    tag = ""
                    if r.get("repeat"):
                        tag += f" [repeats {r['repeat']}]"
                    if r.get("action"):
                        tag += f" [routine: {r['action']}]"
                    lines.append(f"[{r['id']}] in {max(0, int(r['fire_at'] - now))}s: {r['message']}{tag}")
                return {"status": "success", "output": "\n".join(lines)}
            elif op == "cancel":
                reminder_id = data.get("id", "")
                with _reminders_lock:
                    before = len(_reminders)
                    _reminders[:] = [r for r in _reminders if r["id"] != reminder_id]
                    after = len(_reminders)
                    if before != after:
                        _save_reminders()
                if before == after:
                    return {"status": "error", "message": f"No reminder with id '{reminder_id}'"}
                return {"status": "success", "message": f"Cancelled reminder '{reminder_id}'"}
            return {"status": "error", "message": f"Unknown reminder operation: {op}"}

        # ── 24. BROWSER CONTROL (Playwright) ────────────────────────────────
        elif action == "browser_control":
            if not HAS_PLAYWRIGHT:
                return {"status": "error", "message": "Playwright not installed. Run: pip install playwright && playwright install chromium"}
            op = data.get("operation", "").lower()
            global _pw_instance, _pw_browser, _pw_page, _pw_attached

            async def _ensure_browser():
                # Attach to Aadi's real, already-logged-in Chrome over CDP instead
                # of launching a fresh profile-less Chromium — without this every
                # site requiring a login (Gmail, Schoology, Discord...) just hit a
                # login wall and automation was useless for anything but public pages.
                global _pw_instance, _pw_browser, _pw_page, _pw_attached
                if _pw_browser is None or not _pw_browser.is_connected():
                    if _pw_instance is None:
                        _pw_instance = await async_playwright().start()
                    try:
                        _pw_browser = await _pw_instance.chromium.connect_over_cdp("http://127.0.0.1:9222")
                        _pw_attached = True
                    except Exception:
                        _pw_attached = False
                        chrome_running = HAS_PSUTIL and any(
                            (p.info["name"] or "").lower() == "chrome.exe"
                            for p in psutil.process_iter(["name"]))
                        if not chrome_running:
                            chrome_exe = next((p for p in (
                                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                                os.path.join(USER_ROOT, r"AppData\Local\Google\Chrome\Application\chrome.exe"),
                            ) if os.path.isfile(p)), None)
                            if chrome_exe:
                                subprocess.Popen([chrome_exe, "--remote-debugging-port=9222", "--restore-last-session"])
                                for _ in range(20):
                                    await asyncio.sleep(0.5)
                                    try:
                                        _pw_browser = await _pw_instance.chromium.connect_over_cdp("http://127.0.0.1:9222")
                                        _pw_attached = True
                                        break
                                    except Exception:
                                        pass
                        if _pw_browser is None or not _pw_browser.is_connected():
                            # Chrome is running without the debug port (or isn't
                            # installed) — fall back to a fresh Chromium so
                            # automation still works, just logged out.
                            try:
                                _pw_browser = await _pw_instance.chromium.launch(headless=False, channel="chrome")
                            except Exception:
                                _pw_browser = await _pw_instance.chromium.launch(headless=False)
                if _pw_page is None or _pw_page.is_closed():
                    ctxs = _pw_browser.contexts
                    if ctxs and ctxs[0].pages:
                        _pw_page = ctxs[0].pages[-1]  # reuse the real profile's window
                    elif ctxs:
                        _pw_page = await ctxs[0].new_page()
                    else:
                        _pw_page = await _pw_browser.new_page()
                return _pw_page

            # NOTE: this endpoint is already running inside the FastAPI/uvicorn event
            # loop, so these must be awaited directly — never wrapped in run_until_complete.
            if op == "navigate":
                url = data.get("url", "")
                page = await _ensure_browser()
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                return {"status": "success", "message": f"Navigated to {page.url}"}

            elif op == "get_text":
                page = await _ensure_browser()
                text = await page.inner_text("body")
                return {"status": "success", "output": text[:8000]}

            elif op == "get_url":
                if _pw_page and not _pw_page.is_closed():
                    return {"status": "success", "output": _pw_page.url}
                return {"status": "error", "message": "No browser page open"}

            elif op == "click":
                selector = data.get("selector", "")
                text_match = data.get("text", "")
                page = await _ensure_browser()
                if text_match:
                    await page.get_by_text(text_match, exact=False).first.click(timeout=10000)
                else:
                    await page.click(selector, timeout=10000)
                return {"status": "success", "message": "Clicked element"}

            elif op == "type":
                selector = data.get("selector", "")
                text = data.get("text", "")
                page = await _ensure_browser()
                await page.fill(selector, text)
                return {"status": "success", "message": f"Typed text into {selector}"}

            elif op == "scroll":
                direction = data.get("direction", "down")
                amount = data.get("amount", 500)
                page = await _ensure_browser()
                delta = amount if direction == "down" else -amount
                await page.evaluate(f"window.scrollBy(0, {delta})")
                return {"status": "success", "message": f"Scrolled {direction}"}

            elif op == "screenshot":
                # Save to disk instead of returning base64 — the tool result goes
                # straight back into the LLM prompt as text, and a base64 PNG is
                # hundreds of thousands of wasted tokens the model can't even see.
                page = await _ensure_browser()
                dest = os.path.join(USER_ROOT, "Downloads", "atlas_browser_screenshot.png")
                await page.screenshot(path=dest, type="png")
                return {"status": "success", "message": f"Browser screenshot saved to {dest}"}

            elif op == "go_back":
                page = await _ensure_browser()
                await page.go_back()
                return {"status": "success", "message": "Went back"}

            elif op == "go_forward":
                page = await _ensure_browser()
                await page.go_forward()
                return {"status": "success", "message": "Went forward"}

            elif op == "evaluate":
                script = data.get("script", "")
                page = await _ensure_browser()
                result = await page.evaluate(script)
                return {"status": "success", "output": str(result)}

            elif op == "find_elements":
                selector = data.get("selector", "")
                page = await _ensure_browser()
                els = await page.query_selector_all(selector)
                texts = [(await el.inner_text()).strip() for el in els[:20]]
                return {"status": "success", "output": "\n".join(texts)}

            elif op == "close":
                # Never close Aadi's real Chrome out from under him — only close
                # the tab/instance Atlas itself opened, and skip the browser-level
                # close entirely when we're just attached to his running Chrome.
                if _pw_attached:
                    if _pw_page and not _pw_page.is_closed():
                        await _pw_page.close()
                else:
                    if _pw_page and not _pw_page.is_closed():
                        await _pw_page.close()
                    if _pw_browser:
                        await _pw_browser.close()
                if _pw_instance:
                    await _pw_instance.stop()
                _pw_page = _pw_browser = _pw_instance = None
                _pw_attached = False
                return {"status": "success", "message": "Browser closed"}

            return {"status": "error", "message": f"Unknown browser operation: {op}"}

        # ── 25. OCR SCREEN ───────────────────────────────────────────────────
        elif action == "ocr_screen":
            if not HAS_OCR:
                return {"status": "error", "message": "pytesseract not installed. Run: pip install pytesseract pillow"}
            x = data.get("x", 0)
            y = data.get("y", 0)
            w = data.get("width", -1)
            h = data.get("height", -1)
            if w == -1 or h == -1:
                screenshot = pyautogui.screenshot()
            else:
                screenshot = pyautogui.screenshot(region=(x, y, w, h))
            try:
                # image_to_data (not image_to_string) so every line comes back
                # WITH screen coordinates the model can click - text alone is
                # useless for acting on what was read.
                x_off = x if (w != -1 and h != -1) else 0
                y_off = y if (w != -1 and h != -1) else 0
                d = pytesseract.image_to_data(screenshot, output_type=pytesseract.Output.DICT)
                rows = {}
                for i in range(len(d["text"])):
                    word = d["text"][i].strip()
                    if not word or int(d["conf"][i]) < 60:
                        continue
                    cx = d["left"][i] + d["width"][i] // 2 + x_off
                    cy = d["top"][i] + d["height"][i] // 2 + y_off
                    key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
                    rows.setdefault(key, []).append((word, cx, cy))
                out_lines = []
                for key in sorted(rows):
                    words = rows[key]
                    line_text = " ".join(t for t, _, _ in words)
                    cx = sum(px for _, px, _ in words) // len(words)
                    cy = sum(py for _, _, py in words) // len(words)
                    out_lines.append(f"{line_text} ({cx},{cy})")
                clean = "\n".join(out_lines)
                return {"status": "success", "output": clean[:3000] if clean else "No text detected"}
            except Exception as e:
                if "tesseract" in str(e).lower():
                    return {"status": "error", "message": "Tesseract OCR binary is not installed on this PC. For app windows use inspect_ui instead - it reads controls without OCR."}
                return {"status": "error", "message": f"OCR failed: {str(e)}"}

        # ── 25b. UI AUTOMATION (text-only eyes + reliable clicking) ──────────
        elif action == "inspect_ui":
            return await _run_uia(_inspect_ui_sync, data.get("window", ""), data.get("filter", ""))

        elif action == "click_element":
            return await _run_uia(
                _click_element_sync,
                data.get("name", ""), data.get("window", ""),
                data.get("control_type", ""), data.get("index"),
            )

        # ── 26. WALLPAPER MODE ───────────────────────────────────────────────
        elif action == "set_wallpaper_mode":
            global _saved_wallpaper_path
            hwnd = int(data.get("hwnd", 0))
            enable = data.get("enable", True)
            if not hwnd:
                return {"status": "error", "message": "No HWND provided"}

            if enable:
                global _wallpaper_bottom_hwnd
                _saved_wallpaper_path = _get_current_wallpaper()
                progman = _user32.FindWindowW("Progman", None)
                _user32.SendMessageTimeoutW(progman, 0x052C, 0, 0, 0, 1000, None)
                if _user32.FindWindowExW(progman, None, "WorkerW", None):
                    # Win11 24H2+ layout: 0x052C no longer spawns the classic
                    # top-level WorkerW (it lives INSIDE Progman now, under
                    # SHELLDLL_DefView). Every parenting arrangement in there
                    # loses input — below DefView the icons layer eats clicks,
                    # and even as Progman's top child input dies seconds after
                    # injection. So: don't inject at all. Keep Atlas a normal
                    # top-level window pinned at the BOTTOM of the z-order —
                    # the OS window bands guarantee that's still above the
                    # desktop layer but below every app window, which is
                    # exactly wallpaper behavior, and input just works. The
                    # _bottom_enforcer thread re-pins it (activation raises
                    # the window whenever it's clicked).
                    _user32.SetParent(hwnd, 0)
                    _user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0013)  # HWND_BOTTOM, NOMOVE|NOSIZE|NOACTIVATE
                    _wallpaper_bottom_hwnd = hwnd
                    return {"status": "success", "message": "Wallpaper mode enabled (bottom-pinned)"}
                workerw = _find_workerw()
                if not workerw:
                    return {"status": "error", "message": "Could not find WorkerW — desktop may not be in standard state"}
                _user32.SetParent(hwnd, workerw)
                return {"status": "success", "message": "Wallpaper mode enabled"}
            else:
                _wallpaper_bottom_hwnd = 0
                _user32.SetParent(hwnd, 0)
                GWL_STYLE = -16
                WS_POPUP    = 0x80000000
                WS_VISIBLE  = 0x10000000
                SWP_FLAGS   = 0x0027  # NOMOVE | NOSIZE | NOZORDER | FRAMECHANGED
                _user32.SetWindowLongW(hwnd, GWL_STYLE, WS_POPUP | WS_VISIBLE)
                _user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_FLAGS)
                if _saved_wallpaper_path:
                    _restore_wallpaper(_saved_wallpaper_path)
                return {"status": "success", "message": "Wallpaper mode disabled"}

        # ── Dynamically-built plugin tools (atlas_tools/) ────────────────────
        # Anything not matched above may be a self-built tool. Runs in a thread
        # since plugin code is arbitrary/blocking; a crash inside is caught by
        # run_tool and never takes down the bridge.
        if tool_plugins.has(action):
            return await asyncio.to_thread(tool_plugins.run_tool, action, data)

        return {"status": "error", "message": f"Unknown action: {action}"}

    except Exception as e:
        print(f"[ERROR] {e}")
        return {"status": "error", "message": str(e)}

# ── The one shared agent ────────────────────────────────────────────────────
# agent.py owns the conversation/personality/tool-loop; desktop, Telegram, and
# the phone UI are all thin relays into it (see agent.py's module docstring).
# Wired here — after _dispatch_action/_call_gemini_blocking/the openai<->gemini
# converters are all defined — via dependency injection instead of agent.py
# importing bridge.py directly, which would be circular.
import agent

async def _agent_dispatch(action: str, data: dict) -> dict:
    return await _dispatch_action(CommandRequest(action=action, data=data))

agent.configure(
    dispatch=_agent_dispatch,
    list_dynamic_tools=tool_plugins.specs_openai,
    call_gemini=_call_gemini_blocking,
    msgs_to_gemini=_openai_msgs_to_gemini,
    tools_to_gemini=_openai_tools_to_gemini,
)

class AgentChatRequest(BaseModel):
    text: str
    channel: str = "desktop"

@app.post("/api/agent/chat")
async def agent_chat(req: AgentChatRequest):
    return await agent.handle_message(req.text, req.channel)

@app.get("/api/agent/status")
async def agent_status():
    return agent.get_status()

@app.get("/api/agent/history")
async def agent_history():
    return {"messages": agent.get_transcript()}

@app.post("/api/agent/clear")
async def agent_clear():
    await agent.clear_history()
    return {"ok": True}

@app.post("/api/agent/cancel")
async def agent_cancel():
    """esc-esc: cancel the in-flight turn so the next message isn't blocked
    behind an abandoned one holding the agent lock."""
    return {"cancelled": await agent.cancel_current()}

if __name__ == "__main__":
    import uvicorn
    print("ATLAS Bridge starting on http://localhost:5000")
    # Bound to loopback only — this endpoint can run shell commands, control the
    # mouse/keyboard, and delete files. Exposing it on 0.0.0.0 would let anyone
    # on the LAN do the same. The Electron client only ever calls localhost.
    uvicorn.run(app, host="127.0.0.1", port=5000)
