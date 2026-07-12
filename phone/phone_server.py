"""
Atlas Phone — control the laptop from a phone on the same Wi-Fi.

A thin door into the one shared agent (agent.py, served by bridge.py) — this
process holds no conversation, no personality, no tool list, and makes no LLM
calls of its own; it forwards chat text to bridge's /api/agent/chat and
proxies bridge's live status. The bridge itself stays loopback-only; this
server is the ONLY thing listening on the LAN, and every API call requires
the key from ATLAS_PHONE_KEY in the project .env. `_display` is just this
device's local rendering cache, seeded once from the shared transcript.
"""
import socket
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

_display = []          # what this phone renders: {role: user|ai, text, ts}
_busy = threading.Lock()  # rejects a second overlapping send from THIS device fast


def handle_command(text):
    """Local /_ commands, same as desktop and Telegram. Returns the reply, or
    None to send the message to the agent instead."""
    stripped = text.strip()
    if not stripped.startswith(("/", "_")):
        return None
    parts = stripped[1:].split(None, 1)
    cmd = (parts[0] if parts else "").lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    if cmd == "clear":
        try:
            requests.post(f"{BRIDGE}/api/agent/clear", timeout=10)
        except Exception:
            pass
        _display.clear()
        return "Context cleared — the shared conversation is reset everywhere."
    if cmd in ("f", "app", "web"):
        if not arg:
            return f"Usage: /{cmd} <name>"
        action = {"f": "open_folder", "app": "open_app", "web": "open_web"}[cmd]
        key = {"f": "name", "app": "app", "web": "url"}[cmd]
        return call_bridge(action, {key: arg})
    if stripped.startswith("_"):
        return f"Unknown command _{cmd}. Available: /f <file/folder>, /app <name>, /web <site>, /clear"
    return None  # unknown /commands fall through to the agent, like the desktop


def call_bridge(action, data):
    try:
        r = requests.post(f"{BRIDGE}/api/execute", json={"action": action, "data": data}, timeout=120)
        j = r.json()
    except Exception:
        return "Error: Could not connect to the bridge on the laptop."
    if j.get("status") == "error":
        return f"ERROR: {j.get('message') or j.get('output') or 'action failed'}"
    return j.get("message") or j.get("output") or "Action completed."


def call_agent_chat(text):
    # The agent's own wall-clock budget is 120s, but a single in-flight tool
    # call (e.g. a video download) isn't cut off mid-flight — give headroom.
    r = requests.post(f"{BRIDGE}/api/agent/chat", json={"text": text, "channel": "phone"}, timeout=300)
    r.raise_for_status()
    return r.json()


def call_agent_status():
    try:
        r = requests.get(f"{BRIDGE}/api/agent/status", timeout=5)
        return r.json()
    except Exception:
        return {"busy": False, "tool": ""}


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
    return err or call_agent_status()


@app.get("/api/ping")
def ping(request: Request):
    err = check_key(request)
    return err or {"ok": True}


@app.get("/api/history")
def history(request: Request):
    err = check_key(request)
    if err:
        return err
    # Seed once from the shared transcript, so opening the phone after texting
    # from elsewhere shows what already happened there.
    if not _display:
        try:
            r = requests.get(f"{BRIDGE}/api/agent/history", timeout=5)
            for t in r.json().get("messages", []):
                _display.append({"role": t["role"], "text": t["text"], "ts": t.get("ts", 0)})
        except Exception:
            pass
    return {"messages": _display}


@app.post("/api/clear")
def clear(request: Request):
    err = check_key(request)
    if err:
        return err
    try:
        requests.post(f"{BRIDGE}/api/agent/clear", timeout=10)
    except Exception:
        pass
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
        _display.append({"role": "user", "text": text, "ts": int(time.time() * 1000)})
        cmd_reply = handle_command(text)
        if cmd_reply is not None:
            _display.append({"role": "ai", "text": cmd_reply, "ts": int(time.time() * 1000)})
            return {"text": cmd_reply, "tools": []}
        try:
            data = call_agent_chat(text)
            answer = data.get("text") or "Done."
            tools_used = data.get("tools_used") or []
        except Exception as e:
            answer = f"Error: {e}"
            tools_used = []
        _display.append({"role": "ai", "text": answer, "ts": int(time.time() * 1000)})
        return {"text": answer, "tools": tools_used}
    finally:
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
