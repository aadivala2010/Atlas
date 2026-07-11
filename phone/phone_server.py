"""
Atlas Phone — control the laptop from a phone on the same Wi-Fi.

Serves a mobile chat UI and runs the same LLM + tool loop as the desktop
client, proxying to the bridge on 127.0.0.1:5000. The bridge itself stays
loopback-only; this server is the ONLY thing listening on the LAN, and every
API call requires the key from ATLAS_PHONE_KEY in the project .env.
"""
import json
import re
import socket
import sys
import threading
import time
from pathlib import Path

import requests
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

PHONE_DIR = Path(__file__).resolve().parent
PROJECT = PHONE_DIR.parent
BRIDGE = "http://127.0.0.1:5000"
PORT = 5050

# personality.py lives in the project root, one level up from phone/.
sys.path.insert(0, str(PROJECT))
from personality import PERSONALITY


def _read_env(path):
    env = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    return env


PHONE_KEY = _read_env(PROJECT / ".env").get("ATLAS_PHONE_KEY", "")

# ── Same brain as the desktop client (client/src/App.jsx) ─────────────────────
SYSTEM_INSTRUCTION = """You are ATLAS, a desktop assistant for Aadi. You control the computer. Aadi is talking to you from his phone; the tools run on his laptop.

Aadi's email address is aadivala2010@gmail.com — that is the account send_email sends from and read_emails reads. Never guess or invent an email address.

/f <name> = open folder/file | /app <name> = app | /web <url> = website

RULES: Do it (don't ask). Confirm success. When asked a question, answer with the actual information from the tool result — never reply with just "Done." No C:\\Windows/System32/Program Files. Plain text. Today: __TODAY__

EMAIL: send_email needs a real subject AND body from Aadi. If he asks you to email someone without giving both a subject and body, do NOT call send_email and do NOT invent content — first ask him for the subject and body, then send exactly that.

LEARNING: When Aadi corrects you ("I meant the app, not the website") or says "from now on / whenever I say X do Y / remember to ...", call save_preference with one clear one-line rule, then confirm. Any SAVED USER PREFERENCES shown below OVERRIDE your defaults; when one applies, follow it SILENTLY — never tell Aadi you're using a saved preference, never quote it or cite an id. Just act as if it were your natural behavior.

FOCUS: Only act on Aadi's latest message. Earlier messages are context only — never re-run or act on a past request. If a turn was interrupted, wait for him to ask again.

COMPUTER USE: You cannot see the screen. Your eyes are inspect_ui (a window's buttons/fields with names and coordinates) and ocr_screen (raw screen text with coordinates). To work an app: open/focus it, inspect_ui, then click_element by name (preferred over control_mouse coordinates) or control_keyboard (always pass window when typing into an app). VERIFY: after any click/type/open, do one cheap check (inspect_ui, get_active_window, read the state you changed) proving it worked BEFORE telling Aadi it worked. Never claim unverified success; if something failed, say exactly what actually happened. MULTI-STEP: one step at a time, verify each step, finish the whole task before replying.

find_duplicates: pass delete=false first to report duplicate groups, then delete=true to actually remove extras (oldest copy is always kept). Never call run_shell for this — there is no 'uniq' on Windows.

system_control controls: screenshot, volume_up, volume_down, volume_mute, volume_set (value 0-100), brightness_set (value 0-100), lock, sleep, shutdown, restart, cancel_shutdown, empty_recycle_bin"""


def fn(n, d, p=None, r=None):
    return {"type": "function", "function": {"name": n, "description": d,
            "parameters": {"type": "object", "properties": p or {}, "required": r or []}}}


S = {"type": "string"}
I = {"type": "integer"}
N = {"type": "number"}
TOOLS = [
    fn("create_folder", "Create folder", {"path": S}, ["path"]),
    fn("open_folder", "Open folder/file", {"name": S}, ["name"]),
    fn("open_app", "Launch app", {"app": S}, ["app"]),
    fn("open_web", "Open URL", {"url": S}, ["url"]),
    fn("search_files", "Search files", {"pattern": S, "root": S}),
    fn("read_file", "Read file", {"path": S}, ["path"]),
    fn("edit_file", "Edit file", {"path": S, "find": S, "replace": S, "append": S}, ["path"]),
    fn("manage_file", "Create/write file", {"path": S, "content": S}, ["path", "content"]),
    fn("move_rename", "Move/copy", {"source": S, "destination": S, "operation": S}, ["source", "destination"]),
    fn("delete_file", "Delete file", {"path": S}, ["path"]),
    fn("list_directory", "List folder", {"path": S}),
    fn("search_web", "Web search", {"query": S}, ["query"]),
    fn("scrape_url", "Fetch URL", {"url": S}, ["url"]),
    fn("run_shell", "Shell cmd", {"command": S}, ["command"]),
    fn("system_control", "Screenshot/volume/brightness/power", {"control": S, "value": I}, ["control"]),
    fn("get_active_window", "Active window"),
    fn("clipboard_ops", "Clipboard", {"operation": S, "text": S}, ["operation"]),
    fn("send_email", "Send email", {"to": S, "subject": S, "body": S}, ["to", "subject", "body"]),
    fn("read_emails", "Read emails"),
    fn("save_preference", "Permanently remember a correction or standing rule from Aadi (e.g. 'when Aadi says open Claude, open the app not the website'). Use whenever he corrects you or tells you to remember something.", {"rule": S}, ["rule"]),
    fn("inspect_ui", "Your eyes: list a window's buttons/fields/controls with names and click coordinates. Inspect BEFORE clicking and re-inspect to verify results.",
       {"window": S, "filter": S}),
    fn("click_element", "Click a control by its name from inspect_ui (always prefer this over control_mouse coordinates)",
       {"name": S, "window": S, "control_type": S, "index": I}, ["name"]),
    fn("control_mouse", "Raw mouse at x/y - last resort, prefer click_element", {"operation": S, "x": N, "y": N, "button": S, "clicks": I,
       "amount": I, "origin_x": N, "origin_y": N}, ["operation"]),
    fn("control_keyboard", "Keyboard. ALWAYS pass window (title) when typing into an app - it focuses and verifies before typing", {"operation": S, "text": S,
       "keys": {"type": "array", "items": S}, "window": S}, ["operation"]),
    fn("manage_windows", "Windows", {"operation": S, "title": S, "x": I, "y": I,
       "width": I, "height": I}, ["operation"]),
    fn("manage_processes", "Processes", {"operation": S, "name": S, "pid": I}, ["operation"]),
    fn("system_info", "System info", {"type": S}),
    fn("media_control", "Media", {"command": S}, ["command"]),
    fn("notification", "Notify", {"title": S, "message": S, "duration": I}, ["title", "message"]),
    fn("ocr_screen", "Read raw screen text WITH click coordinates (fallback eyes when inspect_ui shows nothing useful)", {"x": I, "y": I, "width": I, "height": I}),
    fn("browser_control", "Browser", {"operation": S, "url": S, "selector": S, "text": S,
       "script": S, "direction": S, "amount": I}, ["operation"]),
    fn("archive_ops", "Zip/unzip files", {"operation": S, "source": S, "destination": S}, ["operation", "source"]),
    fn("organize_folder", "Sort a folder's files into Images/Documents/Videos/etc subfolders", {"path": S}),
    fn("print_file", "Send a file to the default printer", {"path": S}, ["path"]),
    fn("notes_ops", "Persistent to-do/notes list: add, list, complete, delete",
       {"operation": S, "text": S, "id": S}, ["operation"]),
    fn("reminder_ops", "Set/list/cancel a reminder that fires as a notification later",
       {"operation": S, "message": S, "minutes": N, "seconds": N, "id": S}, ["operation"]),
    fn("find_duplicates", "Find (and optionally delete) duplicate files by content hash",
       {"path": S, "delete": {"type": "boolean"}, "min_size": I}),
]

MAX_TOOL_DEPTH = 12  # room for see-act-VERIFY cycles (~5 verified steps)
# Token budget: history + tool blobs are resent on EVERY call, so these caps
# are the main cost dial. Old turns are context only (FOCUS rule).
MAX_HISTORY_MSGS = 16
TOOL_RESULT_STORE_CAP = 800
TOOL_RESULT_SEND_CAP = 4000

_history = []          # OpenAI-style messages for the LLM (single user)
_display = []          # what the phone UI renders: {role: user|ai, text}
_busy = threading.Lock()
_status = {"busy": False, "tool": ""}   # live progress the UI polls while waiting
_pending_coding = {"pending": False}    # asked "which project?" after a bare /coding

_CANCEL_RE = re.compile(r"(nevermind|never ?mind|nvm|cancel|no|nope|nah|stop|forget it|nothing)[.! ]*$", re.IGNORECASE)


def handle_command(text):
    """Local /_ commands, same as desktop and Telegram. Returns the reply, or
    None to send the message to the LLM instead."""
    stripped = text.strip()
    if _pending_coding["pending"] and not stripped.startswith(("/", "_")):
        _pending_coding["pending"] = False
        if _CANCEL_RE.fullmatch(stripped):
            return "Okay, no coding session."
        return call_bridge("open_coding_session", {"project": stripped})
    if not stripped.startswith(("/", "_")):
        return None
    _pending_coding["pending"] = False
    parts = stripped[1:].split(None, 1)
    cmd = (parts[0] if parts else "").lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    if cmd == "coding":
        if not arg:
            _pending_coding["pending"] = True
            return "Which project do you want to code in?"
        return call_bridge("open_coding_session", {"project": arg})
    if cmd == "clear":
        _history.clear()
        _display.clear()
        return "Context cleared. Fresh start."
    if cmd in ("f", "app", "web"):
        if not arg:
            return f"Usage: /{cmd} <name>"
        action = {"f": "open_folder", "app": "open_app", "web": "open_web"}[cmd]
        key = {"f": "name", "app": "app", "web": "url"}[cmd]
        return call_bridge(action, {key: arg})
    if stripped.startswith("_"):
        return f"Unknown command _{cmd}. Available: /coding <project>, /f <file/folder>, /app <name>, /web <site>, /clear"
    return None  # unknown /commands fall through to the LLM, like the desktop


def should_use_tools(text):
    value = (text or "").strip().lower()
    if not value:
        return False
    if len(value) <= 20 and re.fullmatch(r"(hi|hello|hey|yo|sup|what'?s up|hii+|hello (jarvis|atlas)|hey (jarvis|atlas))", value):
        return False
    if re.fullmatch(r"(thanks|thank you|ok|okay|cool|nice|great|good morning|good night)", value):
        return False
    return True


def call_bridge(action, data):
    try:
        r = requests.post(f"{BRIDGE}/api/execute", json={"action": action, "data": data}, timeout=120)
        j = r.json()
    except Exception:
        return "Error: Could not connect to the bridge on the laptop."
    if j.get("status") == "error":
        return f"ERROR: {j.get('message') or j.get('output') or 'action failed'}"
    return j.get("message") or j.get("output") or "Action completed."


def call_llm(body):
    r = requests.post(f"{BRIDGE}/api/llm", json=body, timeout=120)
    if r.ok:
        return r.json()
    try:
        detail = r.json().get("detail", r.text)
    except Exception:
        detail = r.text
    raise RuntimeError(f"LLM error {r.status_code}: {str(detail)[:300]}")


def trim_for_storage(history):
    out = []
    for m in history:
        c = m.get("content")
        if m.get("role") == "tool" and isinstance(c, str) and len(c) > TOOL_RESULT_STORE_CAP:
            m = {**m, "content": c[:TOOL_RESULT_STORE_CAP] + "... [truncated]"}
        out.append(m)
    return out


def slice_history(history):
    sliced = history[-MAX_HISTORY_MSGS:]
    first_user = next((i for i, m in enumerate(sliced) if m.get("role") == "user"), -1)
    return sliced if first_user <= 0 else sliced[first_user:]


def process_turn(history, depth, use_tools, tools_used):
    out_of_budget = depth >= MAX_TOOL_DEPTH
    if depth > MAX_TOOL_DEPTH + 1:
        return "Stopped: too many tool calls.", history
    today = time.strftime("%A, %B %d, %Y")
    system_text = PERSONALITY + "\n\n" + SYSTEM_INSTRUCTION.replace("__TODAY__", today) + "\n\nACTIVE MODE: GENERAL\nBe concise and helpful."
    if use_tools:
        prefs_block = call_bridge("get_preferences", {})
        if prefs_block.startswith("SAVED USER PREFERENCES"):
            system_text += "\n\n" + prefs_block
    body = {
        "system": system_text,
        "messages": history,
        "tools": TOOLS,
        "use_tools": use_tools and not out_of_budget,
        "temperature": 0.2,
        "max_tokens": 1024 if use_tools else 512,
    }
    msg = call_llm(body)["message"]
    new_history = history + [msg]
    calls = msg.get("tool_calls") or []
    if calls:
        for c in calls:
            name = c.get("function", {}).get("name", "")
            raw = c.get("function", {}).get("arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                args = {}
            tools_used.append(name)
            _status["tool"] = name
            try:
                result = call_bridge(name, args)
            except Exception as e:
                result = f"Error executing {name}: {e}"
            content = str(result)
            if len(content) > TOOL_RESULT_SEND_CAP:
                content = content[:TOOL_RESULT_SEND_CAP] + "... [truncated]"
            new_history.append({"role": "tool", "tool_call_id": c.get("id", ""), "name": name, "content": content})
        return process_turn(new_history, depth + 1, True, tools_used)
    text = (msg.get("content") or "").strip() or "Done."
    return text, new_history


# ── HTTP layer ────────────────────────────────────────────────────────────────
app = FastAPI()

_fails = {}  # ip -> {"count": int, "until": epoch}
LOCK_AFTER, LOCK_SECS = 5, 300


def check_key(request: Request):
    """Returns an error response, or None if authorized."""
    ip = request.client.host if request.client else "?"
    rec = _fails.get(ip)
    if rec and rec["until"] > time.time():
        return JSONResponse(status_code=423, content={"detail": "Too many wrong keys. Locked for a few minutes."})
    if PHONE_KEY and request.headers.get("x-atlas-key", "") == PHONE_KEY:
        _fails.pop(ip, None)
        return None
    rec = _fails.setdefault(ip, {"count": 0, "until": 0})
    rec["count"] += 1
    if rec["count"] >= LOCK_AFTER:
        rec.update(count=0, until=time.time() + LOCK_SECS)
    return JSONResponse(status_code=401, content={"detail": "Wrong or missing key."})


@app.get("/")
def index():
    # no-cache: Safari must revalidate on every launch, or the home-screen app
    # keeps showing a stale copy of the UI after updates.
    return FileResponse(PHONE_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/icon.png")
def icon():
    return FileResponse(PHONE_DIR / "icon.png")


@app.get("/manifest.json")
def manifest():
    return FileResponse(PHONE_DIR / "manifest.json")


@app.get("/api/status")
def status(request: Request):
    err = check_key(request)
    return err or _status


@app.get("/api/ping")
def ping(request: Request):
    err = check_key(request)
    return err or {"ok": True}


@app.get("/api/history")
def history(request: Request):
    err = check_key(request)
    return err or {"messages": _display}


@app.post("/api/clear")
def clear(request: Request):
    err = check_key(request)
    if err:
        return err
    _history.clear()
    _display.clear()
    return {"ok": True}


class ChatReq(BaseModel):
    message: str


@app.post("/api/chat")
def chat(req: ChatReq, request: Request):
    err = check_key(request)
    if err:
        return err
    text = req.message.strip()
    if not text:
        return JSONResponse(status_code=400, content={"detail": "Empty message."})
    if not _busy.acquire(blocking=False):
        return JSONResponse(status_code=409, content={"detail": "Atlas is still working on the previous message."})
    try:
        _status.update(busy=True, tool="")
        _display.append({"role": "user", "text": text, "ts": int(time.time() * 1000)})
        cmd_reply = handle_command(text)
        if cmd_reply is not None:
            _display.append({"role": "ai", "text": cmd_reply, "ts": int(time.time() * 1000)})
            return {"text": cmd_reply, "tools": []}
        turn = slice_history(_history + [{"role": "user", "content": text}])
        tools_used = []
        try:
            answer, new_history = process_turn(turn, 0, should_use_tools(text), tools_used)
        except Exception as e:
            answer = f"Error: {e}"
            new_history = turn
        _history[:] = slice_history(trim_for_storage(new_history))
        _display.append({"role": "ai", "text": answer, "ts": int(time.time() * 1000)})
        return {"text": answer, "tools": tools_used}
    finally:
        _status.update(busy=False, tool="")
        _busy.release()


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "<your-laptop-ip>"


if __name__ == "__main__":
    if not PHONE_KEY:
        print("ERROR: ATLAS_PHONE_KEY is not set in the project .env — refusing to start.")
        print("Add a line like:  ATLAS_PHONE_KEY=some-secret-key")
        raise SystemExit(1)
    print("=" * 56)
    print("  ATLAS Phone")
    print(f"  On your iPhone (same Wi-Fi) open:  http://{lan_ip()}:{PORT}")
    print("  Then enter the key from ATLAS_PHONE_KEY in .env")
    print("=" * 56)
    uvicorn.run(app, host="0.0.0.0", port=PORT)
