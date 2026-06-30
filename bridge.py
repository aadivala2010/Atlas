"""
ATLAS Bridge v2.0 - Final Version
Full PC Control, Better File/Folder Finding
"""

import os, subprocess, smtplib, imaplib, email, glob, shutil, re, base64, json, time, webbrowser, ctypes, ctypes.wintypes
import requests
from pathlib import Path
from email.mime.text import MIMEText
from urllib.parse import quote, urlparse, parse_qs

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
    """Return the HWND of the WorkerW that sits below desktop icons."""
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

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import pyautogui
from ddgs import DDGS
from env_config import load_dotenv, require_env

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

# ── Configuration ─────────────────────────────────────────────────────────────
load_dotenv()

EMAIL_ADDRESS   = os.getenv("EMAIL_ADDRESS") or require_env("ATLAS_EMAIL")
EMAIL_PASSWORD  = os.getenv("EMAIL_PASSWORD") or require_env("ATLAS_PASSWORD")
HOME_BASE       = os.getenv("HOME_BASE", str(Path(__file__).resolve().parent))
USER_ROOT       = os.getenv("USER_ROOT", str(Path.home()))

BLOCKED_PATHS = [r"C:\Windows", r"C:\Program Files", r"C:\Program Files (x86)"]

def is_safe_path(path):
    p = path.lower().replace("/", "\\")
    for blocked in BLOCKED_PATHS:
        if p.startswith(blocked.lower()):
            return False
    return True

def resolve_path(path):
    if os.path.isabs(path):
        return path
    return os.path.join(HOME_BASE, path)

# ── FastAPI app ───────────────────────────────────────────────────────────────
app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

class CommandRequest(BaseModel):
    action: str
    data: dict

# ── Gemini LLM proxy ──────────────────────────────────────────────────────────
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
_GEMINI_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
]

# Persistent Playwright browser state
_pw_instance = None
_pw_browser = None
_pw_page = None

class LLMRequest(BaseModel):
    system: str = ""
    messages: list = []
    tools: list = []
    use_tools: bool = True
    temperature: float = 0.2
    max_tokens: int = 1024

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
                if "_thought_signature" in tc:
                    fc_part["thought_signature"] = tc["_thought_signature"]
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
            if "thought_signature" in part:
                tc["_thought_signature"] = part["thought_signature"]
            tool_calls.append(tc)
    return {
        "role": "assistant",
        "content": "".join(texts).strip() or None,
        "tool_calls": tool_calls or None,
    }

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
    last_error = None
    for model in _GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        for attempt in range(3):
            try:
                resp = requests.post(url, json=body, timeout=60)
                if resp.status_code == 200:
                    return {"message": _gemini_to_message(resp.json())}
                if resp.status_code in (429, 500, 503) and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                last_error = resp.text[:400]
                break
            except HTTPException:
                raise
            except Exception as e:
                last_error = str(e)
                if attempt < 2:
                    time.sleep(2 ** attempt)
    raise HTTPException(status_code=503, detail=last_error or "All models unavailable")

@app.post("/api/execute")
async def execute_action(req: CommandRequest):
    action = req.action
    data = req.data

    try:
        # ── 1. LIST DIRECTORY ────────────────────────────────────────────────
        if action == "list_directory":
            path = resolve_path(data.get("path", HOME_BASE))
            files = os.listdir(path)
            return {"status": "success", "output": "Contents:\n" + "\n".join(files)}

        # ── 2. SEARCH WEB ────────────────────────────────────────────────────
        elif action == "search_web":
            query = data.get("query", "")
            try:
                with DDGS() as ddgs:
                    results = list(ddgs.text(query, max_results=8))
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
            return {"status": "error", "message": "No search results found"}

        # ── 3. SEARCH FILES ──────────────────────────────────────────────────
        elif action == "search_files":
            pattern = data.get("pattern", "*")
            root = data.get("root", USER_ROOT)
            matches = []
            keyword = pattern.replace("*", "").lower()
            for dirpath, dirnames, filenames in os.walk(root):
                dl = dirpath.lower()
                if any(b in dl for b in ["windows", "system32", "appdata\\local\\temp", "appdata\\roaming\\npm", "node_modules"]):
                    continue
                for d in dirnames:
                    if keyword in d.lower():
                        matches.append(os.path.join(dirpath, d) + "\\")
                        if len(matches) >= 30:
                            break
                for fname in filenames:
                    if keyword in fname.lower():
                        matches.append(os.path.join(dirpath, fname))
                if len(matches) >= 30:
                    break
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
            else:
                return {"status": "error", "message": f"Cannot read {ext} files"}

        # ── 5. MANAGE FILE ───────────────────────────────────────────────────
        elif action == "manage_file":
            path = resolve_path(data.get("path", ""))
            content = data.get("content", "")
            if not is_safe_path(path):
                return {"status": "error", "message": "Access denied"}
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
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
                "calc":           "calculator.exe",
                "calculator":     "calculator.exe",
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
                # Claude - Windows Store App Path
                "claude":         r"C:\Program Files\WindowsApps\Claude_1.3109.0.0_x64__pzs8sxrjxfjjc\app\Claude.exe",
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
            if matched is None and target_lower in apps:
                matched = apps[target_lower]  # handles None entry for claude
            if matched is None:
                # fuzzy: check if any alias is a substring of what gemini sent
                for alias, exe in apps.items():
                    if alias in target_lower:
                        matched = exe
                        target_lower = alias
                        break

            # Special case: Claude — search multiple locations
            if target_lower in ("claude", "claude.exe") or (matched is None and "claude" in target_lower):
                # 1. Check Start Menu shortcuts first (fastest)
                start_menus = [
                    os.path.join(USER_ROOT, r"AppData\Roaming\Microsoft\Windows\Start Menu\Programs"),
                    r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs",
                ]
                for sm in start_menus:
                    if not os.path.exists(sm):
                        continue
                    for dirpath, dirnames, filenames in os.walk(sm):
                        for fname in filenames:
                            if "claude" in fname.lower() and fname.lower().endswith(".lnk"):
                                full = os.path.join(dirpath, fname)
                                print(f"[open_app] Found Claude shortcut: {full}")
                                os.startfile(full)
                                return {"status": "success", "message": "Opened Claude."}
                
                # 2. Try the hardcoded Windows Store path
                claude_store_path = r"C:\Program Files\WindowsApps\Claude_1.3109.0.0_x64__pzs8sxrjxfjjc\app\Claude.exe"
                if os.path.isfile(claude_store_path):
                    print(f"[open_app] Found Claude at Store path: {claude_store_path}")
                    subprocess.Popen([claude_store_path])
                    return {"status": "success", "message": "Opened Claude."}
                
                # 3. Search all AppData (Local + Roaming) and Program Files
                search_roots = [
                    os.path.join(USER_ROOT, "AppData"),
                    os.path.join(USER_ROOT, r"AppData\Local\Programs"),
                    r"C:\Program Files",
                    r"C:\Program Files (x86)",
                ]
                for root in search_roots:
                    if not os.path.exists(root):
                        continue
                    for dirpath, dirnames, filenames in os.walk(root):
                        for fname in filenames:
                            if fname.lower() == "claude.exe":
                                full = os.path.join(dirpath, fname)
                                print(f"[open_app] Found Claude: {full}")
                                subprocess.Popen([full])
                                return {"status": "success", "message": "Opened Claude."}
                
                # 4. Last resort: ask Windows shell to launch by display name
                result = subprocess.run(
                    ["powershell", "-Command", "Start-Process 'Claude'"],
                    capture_output=True, timeout=5
                )
                if result.returncode == 0:
                    return {"status": "success", "message": "Opened Claude."}
                return {"status": "error", "message": "Claude app not found. Make sure it is installed."}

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
                    except:
                        subprocess.run(["cmd", "/c", "start", "", matched], shell=False)
                        return {"status": "success", "message": f"Opened {target_lower.title()}."}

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

            # Deep search for .exe in non-system folders
            for dirpath, dirnames, filenames in os.walk(USER_ROOT):
                skip = ["windows", "system32", "node_modules", "\\temp\\", "\\tmp\\"]
                if any(b in dirpath.lower() for b in skip):
                    continue
                for fname in filenames:
                    if fname.lower() == target_lower + ".exe":
                        full = os.path.join(dirpath, fname)
                        print(f"[open_app] Found exe: {full}")
                        subprocess.Popen([full])
                        return {"status": "success", "message": f"Launched {fname}."}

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

            # Full deep search — exact folder/file name match
            for dirpath, dirnames, filenames in os.walk(USER_ROOT):
                dl = dirpath.lower()
                if any(b in dl for b in ["windows", "system32", "appdata\\local\\temp", "appdata\\roaming\\npm", "node_modules"]):
                    continue
                for d in dirnames:
                    if d.lower() == name.lower():
                        full = os.path.join(dirpath, d)
                        print(f"[open_folder] Found folder: {full}")
                        subprocess.Popen(['explorer', full])
                        return {"status": "success", "message": f"Opened folder: {d}"}
                for f in filenames:
                    if f.lower() == name.lower():
                        full = os.path.join(dirpath, f)
                        print(f"[open_folder] Found file: {full}")
                        os.startfile(full)
                        return {"status": "success", "message": f"Opened file: {f}"}

            return {"status": "error", "message": f"Could not find anything named '{name}' on your computer."}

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
                    return {"status": "success", "output": text[:8000]}
                else:
                    text = re.sub(r'<[^>]+>', ' ', resp.text)
                    text = re.sub(r'\s+', ' ', text)
                    return {"status": "success", "output": text[:8000]}
            except Exception as e:
                return {"status": "error", "message": f"Failed to scrape URL: {str(e)}"}

        # ── 8. RUN SHELL ─────────────────────────────────────────────────────
        elif action == "run_shell":
            cmd = data.get("command", "")
            result = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=15)
            return {"status": "success", "output": result.stdout or result.stderr}

        # ── 9. SEND EMAIL ────────────────────────────────────────────────────
        elif action == "send_email":
            to = data.get("to")
            subject = data.get("subject")
            body = data.get("body")
            msg = MIMEText(body)
            msg['Subject'] = subject
            msg['From'] = EMAIL_ADDRESS
            msg['To'] = to
            with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
                server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                server.send_message(msg)
            return {"status": "success", "message": f"Email sent to {to}"}

        # ── 10. READ EMAILS ───────────────────────────────────────────────────
        elif action == "read_emails":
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

        # ── 13. ACTIVE WINDOW ────────────────────────────────────────────────
        elif action == "get_active_window":
            if HAS_GW:
                win = gw.getActiveWindow()
                return {"status": "success", "output": f"Active: {win.title}" if win else "None"}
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
                    shutil.copytree(source, dest)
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

        # ── 18. KEYBOARD CONTROL ──────────────────────────────────────────────
        elif action == "control_keyboard":
            op = data.get("operation", "").lower()
            text = data.get("text", "")
            keys = data.get("keys", [])
            if op == "type":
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
            matches = gw.getWindowsWithTitle(title)
            if not matches:
                return {"status": "error", "message": f"No window found with title containing '{title}'"}
            win = matches[0]
            if op == "focus":
                try:
                    win.activate()
                except Exception:
                    pyautogui.click(win.left + win.width//2, win.top + 5)
                return {"status": "success", "message": f"Focused window: {title}"}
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

        # ── 24. BROWSER CONTROL (Playwright) ────────────────────────────────
        elif action == "browser_control":
            if not HAS_PLAYWRIGHT:
                return {"status": "error", "message": "Playwright not installed. Run: pip install playwright && playwright install chromium"}
            op = data.get("operation", "").lower()
            global _pw_instance, _pw_browser, _pw_page

            async def _ensure_browser():
                global _pw_instance, _pw_browser, _pw_page
                if _pw_browser is None or not _pw_browser.is_connected():
                    _pw_instance = await async_playwright().start()
                    _pw_browser = await _pw_instance.chromium.launch(headless=False, channel="chrome")
                if _pw_page is None or _pw_page.is_closed():
                    _pw_page = await _pw_browser.new_page()
                return _pw_page

            import asyncio
            loop = asyncio.get_event_loop()

            if op == "navigate":
                url = data.get("url", "")
                async def _nav():
                    page = await _ensure_browser()
                    await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    return page.url
                final_url = loop.run_until_complete(_nav())
                return {"status": "success", "message": f"Navigated to {final_url}"}

            elif op == "get_text":
                async def _get_text():
                    page = await _ensure_browser()
                    return await page.inner_text("body")
                text = loop.run_until_complete(_get_text())
                return {"status": "success", "output": text[:8000]}

            elif op == "get_url":
                if _pw_page and not _pw_page.is_closed():
                    return {"status": "success", "output": _pw_page.url}
                return {"status": "error", "message": "No browser page open"}

            elif op == "click":
                selector = data.get("selector", "")
                text_match = data.get("text", "")
                async def _click():
                    page = await _ensure_browser()
                    if text_match:
                        await page.get_by_text(text_match, exact=False).first.click(timeout=10000)
                    else:
                        await page.click(selector, timeout=10000)
                loop.run_until_complete(_click())
                return {"status": "success", "message": f"Clicked element"}

            elif op == "type":
                selector = data.get("selector", "")
                text = data.get("text", "")
                async def _type():
                    page = await _ensure_browser()
                    await page.fill(selector, text)
                loop.run_until_complete(_type())
                return {"status": "success", "message": f"Typed text into {selector}"}

            elif op == "scroll":
                direction = data.get("direction", "down")
                amount = data.get("amount", 500)
                async def _scroll():
                    page = await _ensure_browser()
                    delta = amount if direction == "down" else -amount
                    await page.evaluate(f"window.scrollBy(0, {delta})")
                loop.run_until_complete(_scroll())
                return {"status": "success", "message": f"Scrolled {direction}"}

            elif op == "screenshot":
                async def _ss():
                    page = await _ensure_browser()
                    buf = await page.screenshot(type="png")
                    return base64.b64encode(buf).decode()
                b64 = loop.run_until_complete(_ss())
                return {"status": "success", "output": b64, "mime": "image/png"}

            elif op == "go_back":
                async def _back():
                    page = await _ensure_browser()
                    await page.go_back()
                loop.run_until_complete(_back())
                return {"status": "success", "message": "Went back"}

            elif op == "go_forward":
                async def _fwd():
                    page = await _ensure_browser()
                    await page.go_forward()
                loop.run_until_complete(_fwd())
                return {"status": "success", "message": "Went forward"}

            elif op == "evaluate":
                script = data.get("script", "")
                async def _eval():
                    page = await _ensure_browser()
                    return str(await page.evaluate(script))
                result = loop.run_until_complete(_eval())
                return {"status": "success", "output": result}

            elif op == "find_elements":
                selector = data.get("selector", "")
                async def _find():
                    page = await _ensure_browser()
                    els = await page.query_selector_all(selector)
                    texts = []
                    for el in els[:20]:
                        t = await el.inner_text()
                        texts.append(t.strip())
                    return texts
                texts = loop.run_until_complete(_find())
                return {"status": "success", "output": "\n".join(texts)}

            elif op == "close":
                async def _close():
                    global _pw_browser, _pw_page, _pw_instance
                    if _pw_page and not _pw_page.is_closed():
                        await _pw_page.close()
                    if _pw_browser:
                        await _pw_browser.close()
                    if _pw_instance:
                        await _pw_instance.stop()
                    _pw_page = _pw_browser = _pw_instance = None
                loop.run_until_complete(_close())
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
                text = pytesseract.image_to_string(screenshot)
                clean = ' '.join(text.strip().split())
                return {"status": "success", "output": clean[:4000] if clean else "No text detected"}
            except Exception as e:
                return {"status": "error", "message": f"OCR failed: {str(e)}"}

        # ── 26. WALLPAPER MODE ───────────────────────────────────────────────
        elif action == "set_wallpaper_mode":
            global _saved_wallpaper_path
            hwnd = int(data.get("hwnd", 0))
            enable = data.get("enable", True)
            if not hwnd:
                return {"status": "error", "message": "No HWND provided"}

            if enable:
                _saved_wallpaper_path = _get_current_wallpaper()
                progman = _user32.FindWindowW("Progman", None)
                _user32.SendMessageTimeoutW(progman, 0x052C, 0, 0, 0, 1000, None)
                workerw = _find_workerw()
                if not workerw:
                    return {"status": "error", "message": "Could not find WorkerW — desktop may not be in standard state"}
                _user32.SetParent(hwnd, workerw)
                return {"status": "success", "message": "Wallpaper mode enabled"}
            else:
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

        return {"status": "error", "message": f"Unknown action: {action}"}

    except Exception as e:
        print(f"[ERROR] {e}")
        return {"status": "error", "message": str(e)}

if __name__ == "__main__":
    import uvicorn
    print("ATLAS Bridge starting on http://localhost:5000")
    uvicorn.run(app, host="0.0.0.0", port=5000)
