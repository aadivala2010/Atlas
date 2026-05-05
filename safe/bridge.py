"""
JARVIS Bridge v2.0 - Final Version
Full PC Control, Better File/Folder Finding
"""

import os, subprocess, smtplib, imaplib, email, glob, shutil, re, base64, json
import requests
from pathlib import Path
from email.mime.text import MIMEText
from urllib.parse import quote, urlparse, parse_qs

from fastapi import FastAPI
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

# ── Configuration ─────────────────────────────────────────────────────────────
load_dotenv(os.path.join(Path(__file__).resolve().parent, ".env"))

EMAIL_ADDRESS   = os.getenv("EMAIL_ADDRESS") or require_env("JARVIS_EMAIL")
EMAIL_PASSWORD  = os.getenv("EMAIL_PASSWORD") or require_env("JARVIS_PASSWORD")
GEMINI_API_KEY  = require_env("GEMINI_API_KEY")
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
    if not path.startswith("C:") and not path.startswith("\\\\"):
        return os.path.join(HOME_BASE, path)
    return path

# ── FastAPI app ───────────────────────────────────────────────────────────────
app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

class CommandRequest(BaseModel):
    action: str
    data: dict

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
            for dirpath, dirnames, filenames in os.walk(root):
                if any(b in dirpath.lower() for b in ["windows", "system32", "appdata"]):
                    continue
                for fname in filenames:
                    if pattern.replace("*", "").lower() in fname.lower():
                        matches.append(os.path.join(dirpath, fname))
                        if len(matches) >= 30:
                            break
                if len(matches) >= 30:
                    break
            return {"status": "success", "output": f"Found {len(matches)} files:\n" + "\n".join(matches[:30])}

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
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            return {"status": "success", "message": f"File written: {path}"}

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
            }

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
                if os.path.isabs(matched) or matched.startswith(USER_ROOT):
                    if os.path.isfile(matched):
                        subprocess.Popen([matched])
                        return {"status": "success", "message": f"Opened {target_lower.title()}."}
                else:
                    try:
                        os.startfile(matched)
                        return {"status": "success", "message": f"Opened {target_lower.title()}."}
                    except:
                        os.system(f'start "" "{matched}"')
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
                if any(b in dirpath.lower() for b in ["windows", "system32", "appdata", "node_modules"]):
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

            os.system(f'start "" "{url}"')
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
                dest = os.path.join(str(Path.home()), "Downloads", "jarvis_screenshot.png")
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
                return {"status": "error", "message": f"File not found: {path}"}
            if not is_safe_path(path):
                return {"status": "error", "message": "Access denied"}
            if HAS_TRASH:
                send2trash(path)
                return {"status": "success", "message": f"Moved to Recycle Bin: {path}"}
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

        return {"status": "error", "message": f"Unknown action: {action}"}

    except Exception as e:
        print(f"[ERROR] {e}")
        return {"status": "error", "message": str(e)}

if __name__ == "__main__":
    import uvicorn
    print("JARVIS Bridge starting on http://localhost:5000")
    uvicorn.run(app, host="0.0.0.0", port=5000)
