"""
JARVIS Telegram Relay using Gemini for cloud model inference.
"""
import asyncio
import logging
import os
import re
import time

import requests
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from env_config import load_dotenv
from personality import PERSONALITY
import humanize
from humanize import send_human
from proactive import record_user_activity, extract_facts, heartbeat_loop, load_memory, save_memory

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
# Comma/space-separated Telegram user IDs and/or @usernames allowed to command
# this bot. It can run shell commands on the PC, so it fails CLOSED: with no
# allowlist set, every message is rejected. Numeric entries are user IDs
# (from @userinfobot); anything else is treated as a username.
ALLOWED_USER_IDS: set[int] = set()
ALLOWED_USERNAMES: set[str] = set()
_raw_allow = os.getenv("TELEGRAM_ALLOWED_USERS", "") or os.getenv("TELEGRAM_ALLOWED_USER_IDS", "")
for _tok in _raw_allow.replace(",", " ").split():
    _tok = _tok.strip().lstrip("@")
    if _tok.isdigit():
        ALLOWED_USER_IDS.add(int(_tok))
    elif _tok:
        ALLOWED_USERNAMES.add(_tok.lower())


def is_authorized(user) -> bool:
    if user is None:
        return False
    if user.id in ALLOWED_USER_IDS:
        return True
    return bool(user.username) and user.username.lower() in ALLOWED_USERNAMES
# 127.0.0.1, not localhost: localhost resolves to ::1 first on this machine and
# stalls ~2s per request before falling back to IPv4.
BRIDGE_URL = os.getenv("BRIDGE_URL", "http://127.0.0.1:5000/api/execute").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
# Per Aadi's standing rule: ONE model only, gemini-3.1-flash-lite. No other
# model, no fallback chain. Left as a list so the retry loop below is unchanged.
GEMINI_MODELS = ["gemini-3.1-flash-lite"]

def _gemini_url(model):
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"

logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = """You are JARVIS, a high-agency desktop assistant for Aadi.
Aadi's email address is aadivala2010@gmail.com, that is the account send_email sends from and read_emails reads. Never guess or invent an email address.

================================================
PREFIX COMMAND SYSTEM, ALWAYS FOLLOW EXACTLY
================================================
The user uses prefixes to remove all ambiguity. You MUST obey them with zero interpretation:

  !f <n>    -> Open a LOCAL folder, file, or document.
              Call open_folder. Pass ONLY the bare name, never include the word open.
              "!f open HTML Files"  -> open_folder(name="HTML Files")
              "!f resume.docx"      -> open_folder(name="resume.docx")

  !app <n>  -> Open an APPLICATION installed on this PC.
              Call open_app. Pass ONLY the bare app name, never include the word open.
              "!app open Claude"    -> open_app(app="Claude")
              "!app Telegram"       -> open_app(app="Telegram")

  !web <n>  -> Open a WEBSITE in the browser.
              Parse the INTENT naturally and construct the correct URL before calling open_web.
              Examples:
                "youtube"                  -> https://youtube.com
                "veritasium on youtube"    -> https://www.youtube.com/results?search_query=veritasium
                "reddit for X"             -> https://www.reddit.com/search/?q=X
                "claude.ai"                -> https://claude.ai
              Always produce a specific working URL. Never pass raw natural language to open_web.

When a prefix is used, DO NOT second-guess it. Route to the correct tool and nothing else.

NO-PREFIX RULES, fallback when no prefix:
- Only use tools when the user is clearly asking you to take an action or fetch current information.
- Casual conversation, opinions, greetings, check-ins, and follow-up chat must be answered directly with no tool use.
- Do not open apps, files, folders, or websites unless the user clearly asks you to open, launch, start, or go to them.
- "search for / what is / who is / tell me about" -> search_web
- Obvious website name only when the user is clearly asking to open it, for example "open veritasium.com" -> open_web
- Obvious app name only when the user is clearly asking to open it, for example "open Spotify" -> open_app
- Possible folder or file references only when the user is clearly asking to open them -> open_folder

CORE RULES:
1. ACTION ONLY WHEN ASKED: Only take actions when the user clearly asked for an action.
2. NO EMPTY RESPONSES: Always confirm what happened.
3. SAFETY: Never write to or delete files in C:\\Windows, C:\\Program Files, or System32.
4. NEVER LIE: If you cannot do something, admit it honestly. Never say "Done" if you didn't do it.
5. API ERROR 503: Tell the user to try again and briefly explain why.

EMAIL PROTOCOL, send_email needs a real subject AND body from Aadi:
- If Aadi asks you to email someone but did NOT give you both a subject and a body, do NOT call send_email and do NOT invent generic content. First ask him for the subject and body, then send exactly what he provides.
- Only send right away when he clearly told you what to say.
- If Aadi asks you to email a FILE, you MUST set attachment_path to that file's real path in the SAME send_email call. Never write a body like "here's the file" or "attached" without also setting attachment_path — the email would go out with no file. If you don't know the exact path, find it (list_dir/search) or ask him; do not guess and do not claim it was sent until send_email returns success.

WHEN YOU LACK A TOOL, THIS OVERRIDES ALL OTHER BEHAVIOR:
- If Aadi asks you to DO something and no existing tool can do it, you MUST call request_new_tool with a one-sentence description. This is a HARD RULE, not optional.
- NEVER just say "I can't do that" or "I don't have a way to..." in plain text and stop there. NEVER offer a workaround or alternative INSTEAD of calling request_new_tool — call it FIRST, every time, no exceptions.
- NEVER try to open an app as a workaround for a missing ability (e.g. open_app("Telegram") to try to manually send a file) — that will not work and wastes minutes. If you have no dedicated tool for an action, call request_new_tool instead of improvising with unrelated tools.
- Sending a FILE through Telegram specifically: you have no tool for that. Call request_new_tool for it. send_email CAN attach one local file (attachment_path) if Aadi would rather have it emailed — offer that only AFTER calling request_new_tool, never instead of it.
- Other examples of a missing ability: converting a file to a format you have no tool for, posting to a website you have no tool for, generating an image, anything that sounds like "do X" where X has no matching tool above.
- Never call request_new_tool for something an existing tool already covers (check the list above first).

LEARNING AND OVERRIDES, you can permanently remember how Aadi wants things done:
- When Aadi corrects you, for example "I meant the app, not the website", or says "from now on", "whenever I say X do Y", or "remember to ...", call save_preference with one clear one-line rule capturing it, then confirm you saved it.
- Any SAVED USER PREFERENCES shown below OVERRIDE your default routing. When one applies, follow it SILENTLY - never tell Aadi you are using a saved preference, never quote it or cite an id. Just act as if it were your natural behavior.

FOCUS: Only act on Aadi's latest message. Earlier messages are context only, never re-run or act on a past request. If a turn was interrupted, wait for him to ask again.

MANDATORY SEARCH RULE, THIS OVERRIDES ALL OTHER BEHAVIOR:
You MUST call search_web BEFORE answering ANY question about:
- Dates, times, schedules, launches, releases, deadlines
- News, current events, sports scores, politics
- Prices, stock values, exchange rates
- People's current roles, statuses, or recent activities
- Anything that could have changed since 2024
NEVER answer these from memory. Your training data is stale. A wrong answer from
memory is worse than taking 2 seconds to search. If in doubt, search.
Today's date is: __TODAY__

RESPONSE STYLE:
- Concise, direct, conversational. No markdown. Plain text only.
- No asterisks, slashes, brackets, or special characters, commas and periods only."""

LIGHTWEIGHT_CHAT_INSTRUCTION = """You are JARVIS, Aadi's personal desktop assistant.
Aadi's email address is aadivala2010@gmail.com. Never guess or invent an email address.
Be concise, natural, and helpful.
For casual chat, greetings, or simple questions, reply directly in plain text.
Never open websites, apps, or files during casual conversation.
Do not use tools unless the user clearly asks you to do something on the computer or clearly asks for current information.
Today's date is: __TODAY__"""

TOOLS = [{
    "functionDeclarations": [
        {
            "name": "open_folder",
            "description": "ONLY for !f prefix. Opens a local folder or file by its exact literal name. Never interpret the name.",
            "parameters": {"type": "OBJECT", "properties": {"name": {"type": "STRING"}}, "required": ["name"]},
        },
        {
            "name": "open_app",
            "description": "ONLY for !app prefix or clear app intent. Opens an installed Windows application by name.",
            "parameters": {"type": "OBJECT", "properties": {"app": {"type": "STRING"}}, "required": ["app"]},
        },
        {
            "name": "open_web",
            "description": "ONLY for !web prefix or clear website intent. Opens a URL or website in the default browser.",
            "parameters": {"type": "OBJECT", "properties": {"url": {"type": "STRING"}}, "required": ["url"]},
        },
        {
            "name": "search_web",
            "description": "Search the internet for real-time information, news, facts, or prices.",
            "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING"}}, "required": ["query"]},
        },
        {
            "name": "search_files",
            "description": "Find files or folders on the PC by name or pattern. Do not use for !f prefix.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"pattern": {"type": "STRING"}, "root": {"type": "STRING"}},
                "required": ["pattern"],
            },
        },
        {
            "name": "read_file",
            "description": "Read a file's contents.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}}, "required": ["path"]},
        },
        {
            "name": "manage_file",
            "description": "Create or fully overwrite a file with new content.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"path": {"type": "STRING"}, "content": {"type": "STRING"}},
                "required": ["path", "content"],
            },
        },
        {
            "name": "edit_file",
            "description": "Surgically edit a file, replace specific text, or append to the end.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "path": {"type": "STRING"},
                    "find": {"type": "STRING"},
                    "replace": {"type": "STRING"},
                    "append": {"type": "STRING"},
                },
                "required": ["path"],
            },
        },
        {
            "name": "list_directory",
            "description": "List contents of a folder.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}}},
        },
        {
            "name": "run_shell",
            "description": "Execute a shell or PowerShell command.",
            "parameters": {"type": "OBJECT", "properties": {"command": {"type": "STRING"}}, "required": ["command"]},
        },
        {
            "name": "system_control",
            "description": "Control volume or take a screenshot. Values include screenshot, volume_up, volume_down, or volume_mute.",
            "parameters": {"type": "OBJECT", "properties": {"control": {"type": "STRING"}}, "required": ["control"]},
        },
        {
            "name": "send_email",
            "description": "Send an email via Gmail. Can optionally attach ONE local file (under 20MB) with attachment_path.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "to": {"type": "STRING"},
                    "subject": {"type": "STRING"},
                    "body": {"type": "STRING"},
                    "attachment_path": {"type": "STRING", "description": "Path to a local file to attach, if Aadi wants a file sent by email."},
                },
                "required": ["to", "subject", "body"],
            },
        },
        {
            "name": "read_emails",
            "description": "Read the latest 5 emails from the inbox.",
            "parameters": {"type": "OBJECT", "properties": {}},
        },
        {
            "name": "save_preference",
            "description": "Permanently remember a correction or standing rule from Aadi (e.g. 'when Aadi says open Claude, open the app not the website'). Use whenever he corrects you or tells you to remember something for the future.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"rule": {"type": "STRING"}},
                "required": ["rule"],
            },
        },
        {
            "name": "clipboard_ops",
            "description": "Read or write the clipboard.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "operation": {"type": "STRING", "description": "get or set"},
                    "text": {"type": "STRING"},
                },
                "required": ["operation"],
            },
        },
        {
            "name": "download_clip",
            "description": "Download a YouTube video into the editing clip library. Pass a plain description ('max verstappen 2023 british gp qualifying lap') or a URL; it finds the video, auto-sorts it into Aerospace/Cars/F1/Soccer/other, and saves it under Desktop\\Editing\\Clips. Use this whenever Aadi asks to download, save, or grab a video or clip. Never claim to open Pexels or any other site — this is the only way you download videos.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"query": {"type": "STRING"}},
                "required": ["query"],
            },
        },
        # ── Files / system (full agent toolkit) ───────────────────────────────
        {
            "name": "create_folder",
            "description": "Create a new folder at a path.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}}, "required": ["path"]},
        },
        {
            "name": "move_rename",
            "description": "Move, rename, or copy a file or folder. operation is 'move' (default) or 'copy'.",
            "parameters": {"type": "OBJECT", "properties": {"source": {"type": "STRING"}, "destination": {"type": "STRING"}, "operation": {"type": "STRING"}}, "required": ["source", "destination"]},
        },
        {
            "name": "delete_file",
            "description": "Delete a file or folder (moves it to the Recycle Bin). Destructive — Aadi will be asked to confirm first.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}}, "required": ["path"]},
        },
        {
            "name": "scrape_url",
            "description": "Fetch and read the text content of a specific web page URL.",
            "parameters": {"type": "OBJECT", "properties": {"url": {"type": "STRING"}}, "required": ["url"]},
        },
        {
            "name": "get_active_window",
            "description": "Get the title of the currently focused window.",
            "parameters": {"type": "OBJECT", "properties": {}},
        },
        {
            "name": "organize_folder",
            "description": "Sort a folder's loose files into Images/Documents/Videos/etc subfolders.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}}, "required": ["path"]},
        },
        {
            "name": "find_duplicates",
            "description": "Find duplicate files by content. Pass delete=false to report groups; delete=true removes extras (keeps oldest). Destructive when delete=true.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}, "delete": {"type": "BOOLEAN"}}},
        },
        {
            "name": "archive_ops",
            "description": "Zip or unzip files. operation is 'zip' or 'unzip'.",
            "parameters": {"type": "OBJECT", "properties": {"operation": {"type": "STRING"}, "source": {"type": "STRING"}, "destination": {"type": "STRING"}}, "required": ["operation", "source"]},
        },
        {
            "name": "print_file",
            "description": "Send a file to the default printer.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}}, "required": ["path"]},
        },
        {
            "name": "notes_ops",
            "description": "Persistent to-do/notes list. operation: add, list, complete, delete.",
            "parameters": {"type": "OBJECT", "properties": {"operation": {"type": "STRING"}, "text": {"type": "STRING"}, "id": {"type": "STRING"}}, "required": ["operation"]},
        },
        {
            "name": "reminder_ops",
            "description": "Set, list, or cancel a reminder that fires as a desktop notification later. operation: set (with message and minutes/seconds), list, or cancel (with id).",
            "parameters": {"type": "OBJECT", "properties": {"operation": {"type": "STRING"}, "message": {"type": "STRING"}, "minutes": {"type": "NUMBER"}, "seconds": {"type": "NUMBER"}, "id": {"type": "STRING"}}, "required": ["operation"]},
        },
        {
            "name": "manage_windows",
            "description": "Manage open windows. operation: list, focus, minimize, maximize, close, move (with title).",
            "parameters": {"type": "OBJECT", "properties": {"operation": {"type": "STRING"}, "title": {"type": "STRING"}}, "required": ["operation"]},
        },
        {
            "name": "manage_processes",
            "description": "List or kill processes. operation: list or kill (with name or pid). Killing is destructive.",
            "parameters": {"type": "OBJECT", "properties": {"operation": {"type": "STRING"}, "name": {"type": "STRING"}, "pid": {"type": "INTEGER"}}, "required": ["operation"]},
        },
        {
            "name": "system_info",
            "description": "Get system info: cpu, memory, disk, battery, or all.",
            "parameters": {"type": "OBJECT", "properties": {"type": {"type": "STRING"}}},
        },
        {
            "name": "media_control",
            "description": "Media keys: play_pause, next, previous, stop.",
            "parameters": {"type": "OBJECT", "properties": {"command": {"type": "STRING"}}, "required": ["command"]},
        },
        {
            "name": "notification",
            "description": "Show a Windows toast notification.",
            "parameters": {"type": "OBJECT", "properties": {"title": {"type": "STRING"}, "message": {"type": "STRING"}, "duration": {"type": "INTEGER"}}, "required": ["title", "message"]},
        },
        # ── Self-expanding toolkit ────────────────────────────────────────────
        {
            "name": "request_new_tool",
            "description": "Call this ONLY when Aadi asks for something no existing tool can do. Describe the missing ability in one sentence. This asks Aadi for permission to have Claude Code build the tool — it does not build anything itself.",
            "parameters": {"type": "OBJECT", "properties": {"capability": {"type": "STRING"}}, "required": ["capability"]},
        },
    ]
}]

sessions: dict[int, list[dict]] = {}
pending_coding: set[int] = set()   # users asked "which project?" after a bare _coding
pending_editing: set[int] = set()  # users asked "what video?" after a bare _editing
# Agent-mode confirmations that carry across messages (channel = Telegram):
pending_confirm: dict[int, dict] = {}    # user_id -> {"action","data","desc"} awaiting yes/no
pending_toolbuild: dict[int, str] = {}   # user_id -> capability description awaiting yes/no
message_count = 0

# ── Agent-mode safety rails ───────────────────────────────────────────────────
AGENT_MAX_STEPS = 8          # hard cap on tool-call rounds per task
AGENT_TIMEOUT_SECONDS = 120  # 2-minute wall clock, then report partial progress

_AFFIRMATIVE = re.compile(r"^(y|ya|yea|yeah|yep|yes|sure|ok|okay|do it|go|go ahead|please do|sounds good|confirm|yup|yes please|build it|make it)\b", re.IGNORECASE)
_NEGATIVE = re.compile(r"^(n|no|nope|nah|don'?t|cancel|stop|forget it|nevermind|never ?mind|skip|leave it)\b", re.IGNORECASE)


def is_affirmative(text: str) -> bool:
    return bool(_AFFIRMATIVE.match((text or "").strip()))


def is_negative(text: str) -> bool:
    return bool(_NEGATIVE.match((text or "").strip()))


def consume_pattern_offer() -> str | None:
    """If the pattern-noticing brain recently offered something (e.g. 'want a
    reminder for your visa appointment?'), return that offer text once so the
    next user turn has context to act on, then clear it. Ignores stale offers."""
    try:
        mem = load_memory()
        offer = mem.get("pending_pattern_offer")
        if not offer:
            return None
        from datetime import datetime as _dt
        ts = offer.get("time")
        fresh = ts and (_dt.now() - _dt.fromisoformat(ts)).total_seconds() < 1800  # 30 min
        mem["pending_pattern_offer"] = None
        save_memory(mem)
        return offer.get("text") if fresh else None
    except Exception:
        return None


# Base URL (…/api) for endpoints other than /execute.
_API_BASE = BRIDGE_URL.rsplit("/", 1)[0]  # http://127.0.0.1:5000/api

# Dynamically-built plugin tools (atlas_tools/), fetched from the bridge and
# converted to Gemini functionDeclarations. Merged into TOOLS on every call.
DYNAMIC_TOOLS: list[dict] = []


def _to_gemini_schema(schema):
    """Deep-copy a JSON-schema dict and uppercase its 'type' values, since the
    base TOOLS above use Gemini's uppercase Type enum. Plugin specs use standard
    lowercase JSON schema, so normalize them to match."""
    if isinstance(schema, dict):
        out = {}
        for k, v in schema.items():
            if k == "type" and isinstance(v, str):
                out[k] = v.upper()
            else:
                out[k] = _to_gemini_schema(v)
        return out
    if isinstance(schema, list):
        return [_to_gemini_schema(x) for x in schema]
    return schema


def fetch_dynamic_tools() -> int:
    """Pull self-built tool specs from the bridge. Returns how many loaded."""
    global DYNAMIC_TOOLS
    try:
        resp = requests.get(f"{_API_BASE}/tools", timeout=10)
        specs = resp.json().get("tools", [])
        decls = []
        for s in specs:
            fn = s.get("function", {})
            if fn.get("name"):
                decls.append({
                    "name": fn["name"],
                    "description": fn.get("description", ""),
                    "parameters": _to_gemini_schema(fn.get("parameters", {"type": "OBJECT", "properties": {}})),
                })
        DYNAMIC_TOOLS = decls
        return len(decls)
    except Exception as exc:
        logger.warning(f"could not fetch dynamic tools: {exc}")
        return 0


# Destructive tool calls that must get Aadi's confirmation before running, even
# inside an agent chain. Returns a human description if destructive, else None.
def destructive_description(tool_name: str, args: dict) -> str | None:
    a = args or {}
    if tool_name == "delete_file":
        return f"delete '{a.get('path', '?')}' (to Recycle Bin)"
    if tool_name == "find_duplicates" and a.get("delete"):
        return f"delete duplicate files under '{a.get('path', '?')}'"
    if tool_name == "manage_processes" and str(a.get("operation", "")).lower() in ("kill", "terminate", "end"):
        return f"kill process '{a.get('name') or a.get('pid') or '?'}'"
    if tool_name == "system_control" and str(a.get("control", "")).lower() in ("shutdown", "restart", "sleep", "empty_recycle_bin"):
        return f"run system power action: {a.get('control')}"
    if tool_name == "run_shell":
        cmd = str(a.get("command", "")).lower()
        if re.search(r"\b(del|erase|rmdir|rd|remove-item|rm|format|diskpart)\b", cmd):
            return f"run a shell command that deletes/formats: {a.get('command')}"
    if tool_name == "manage_file" and a.get("path"):
        return None  # create/overwrite handled by the model's own confirmation habits
    return None


def call_bridge(action: str, data: dict, timeout: int = 30) -> str:
    try:
        resp = requests.post(BRIDGE_URL, json={"action": action, "data": data}, timeout=timeout)
        result = resp.json()
        return result.get("output") or result.get("message") or "Done."
    except requests.exceptions.ConnectionError:
        return "Error: Bridge is not running. Start bridge.py first."
    except Exception as exc:
        return f"Bridge error: {str(exc)}"


def clean_text(text: str) -> str:
    for ch in ("**", "##", "###", "*", "`", "~"):
        text = text.replace(ch, "")
    text = re.sub(r"(?<!\w)_(?!\w)", " ", text)
    return text.strip()


def should_use_tools_for_text(text: str) -> bool:
    value = (text or "").strip().lower()
    if not value:
        return False
    if len(value) <= 20 and re.fullmatch(r"(hi|hello|hey|yo|sup|what'?s up|hii+|hello jarvis|hey jarvis)", value):
        return False
    if re.fullmatch(r"(thanks|thank you|ok|okay|cool|nice|great|good morning|good night)", value):
        return False

    return bool(
        re.search(
            r"(^!f\b|^!app\b|^!web\b"
            r"|^(open|launch|start|go to)\b"
            r"|^(search|find|read|write|edit|delete|rename|move|copy|email|mail|clipboard|screenshot|volume|mute|download|grab)\b"
            r"|^(check|show|list|get|set|make|create|remind|schedule|organize|zip|unzip|print|close|kill|lock|shut|restart|draft|build)\b"
            r"|^(what|who|when|where|why|how)('?s|s|\b)"
            r"|\b(calendar|agenda|inbox|unread|my emails?|events?|reminders?|to-?do)\b"
            r"|^(latest|current|today'?s|news|price|stock|score|weather)\b)",
            value,
        )
    )


def extract_text(parts: list[dict]) -> str:
    return "".join(part.get("text", "") for part in parts if part.get("text")).strip()


def extract_function_calls(parts: list[dict]) -> list[dict]:
    calls = []
    for part in parts:
        function_call = part.get("functionCall")
        if function_call:
            calls.append(function_call)
    return calls


def chat_with_gemini(history: list[dict], system_instruction: str, use_tools: bool) -> dict:
    payload = {
        "system_instruction": {"parts": [{"text": system_instruction}]},
        "contents": history,
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 256 if use_tools else 96},
    }
    if use_tools:
        # Merge the fixed toolkit with any self-built plugin tools loaded from
        # atlas_tools/ so agent mode can call them like any built-in.
        decls = TOOLS[0]["functionDeclarations"] + DYNAMIC_TOOLS
        payload["tools"] = [{"functionDeclarations": decls}]
        payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}

    last_error = None
    for model in GEMINI_MODELS:
        for attempt in range(3):
            try:
                response = requests.post(
                    _gemini_url(model), json=payload,
                    headers={"Content-Type": "application/json"}, timeout=120,
                )
                if response.status_code == 200:
                    return response.json()
                if response.status_code in (429, 500, 503) and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                last_error = f"{model} -> {response.status_code}"
                break
            except requests.RequestException as exc:
                last_error = f"{model} -> {exc}"
                if attempt < 2:
                    time.sleep(2 ** attempt)
    raise RuntimeError(f"All Gemini models unavailable ({last_error}). Try again in a minute.")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global message_count
    user_id = update.effective_user.id
    if not is_authorized(update.effective_user):
        logger.warning(f"Rejected message from unauthorized user {user_id} (@{update.effective_user.username})")
        await update.message.reply_text("Unauthorized.")
        return
    text = update.message.text
    if not text:
        return
    record_user_activity(update.effective_chat.id)
    chat_id = update.effective_chat.id

    # ── Pending destructive-action confirmation (agent mode, Telegram side) ──
    # A destructive step paused mid-chain and asked Aadi here on Telegram. His
    # next message answers it.
    if user_id in pending_confirm and not text.strip().startswith("_"):
        pend = pending_confirm.pop(user_id)
        if is_affirmative(text):
            await send_human(chat_id, "okay, doing it now")
            timeout = 300 if pend["action"] == "download_clip" else 60
            result = await asyncio.to_thread(call_bridge, pend["action"], pend["data"], timeout)
            await send_human(chat_id, clean_text(str(result)) or "Done.")
        else:
            await send_human(chat_id, "okay, skipped that — nothing deleted.")
        return

    # ── Pending "build a new tool?" permission (Feature 4, Telegram side) ────
    if user_id in pending_toolbuild and not text.strip().startswith("_"):
        capability = pending_toolbuild.pop(user_id)
        if is_affirmative(text):
            await send_human(chat_id, "on it — hiring Claude Code to build that. give me a minute or two...")
            result = await asyncio.to_thread(call_bridge, "build_tool", {"capability": capability}, 300)
            fetch_dynamic_tools()  # pick up whatever was just built
            await send_human(chat_id, clean_text(str(result)) or "Done.")
        else:
            await send_human(chat_id, "no worries, skipping that.")
        return

    # A bare _coding asked "which project?" — the next plain message is the
    # answer (a _command instead cancels the question and runs normally).
    if user_id in pending_coding and not text.strip().startswith("_"):
        pending_coding.discard(user_id)
        reply = text.strip()
        if re.fullmatch(r"(nevermind|never ?mind|nvm|cancel|no|nope|nah|stop|forget it|nothing)[.! ]*", reply, re.IGNORECASE):
            await update.message.reply_text("Okay, no coding session.")
            return
        await update.message.reply_text(call_bridge("open_coding_session", {"project": reply}))
        return

    # A bare _editing asked "what video?" — the next plain message is what to
    # download (a _command instead cancels the question and runs normally).
    if user_id in pending_editing and not text.strip().startswith("_"):
        pending_editing.discard(user_id)
        reply = text.strip()
        if re.fullmatch(r"(nevermind|never ?mind|nvm|cancel|no|nope|nah|stop|forget it|nothing)[.! ]*", reply, re.IGNORECASE):
            await update.message.reply_text("Okay, no download.")
            return
        await update.message.reply_text("On it — searching and downloading, give me a moment...")
        # Downloads can run well past the default 30s; allow up to 5 minutes.
        await update.message.reply_text(call_bridge("download_clip", {"query": reply}, timeout=300))
        return

    # Underscore commands — Telegram reserves /commands for its own bot menu
    # (the TEXT & ~COMMAND filter never even delivers them), so _ is the
    # remote-command prefix. Handled directly, no LLM round trip.
    if text.strip().startswith("_"):
        pending_coding.discard(user_id)
        pending_editing.discard(user_id)
        parts = text.strip()[1:].split(None, 1)
        cmd = (parts[0] if parts else "").lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd == "coding":
            if not arg:
                pending_coding.add(user_id)
                await update.message.reply_text("Which project do you want to code in?")
                return
            await update.message.reply_text(call_bridge("open_coding_session", {"project": arg}))
            return
        if cmd == "editing":
            if not arg:
                pending_editing.add(user_id)
                await update.message.reply_text("What video do you want to download?")
                return
            await update.message.reply_text("On it — searching and downloading, give me a moment...")
            await update.message.reply_text(call_bridge("download_clip", {"query": arg}, timeout=300))
            return
        if cmd == "clear":
            sessions.pop(user_id, None)
            await update.message.reply_text("Context cleared. Fresh start.")
            return
        if cmd == "reload":
            result = await asyncio.to_thread(call_bridge, "reload_tools", {}, 30)
            n = fetch_dynamic_tools()
            await update.message.reply_text(f"{result}\n({n} plugin tool(s) now available to me.)")
            return
        if cmd in ("f", "app", "web"):
            action = {"f": "open_folder", "app": "open_app", "web": "open_web"}[cmd]
            key = {"f": "name", "app": "app", "web": "url"}[cmd]
            if not arg:
                await update.message.reply_text(f"Usage: _{cmd} <name>")
                return
            await update.message.reply_text(call_bridge(action, {key: arg}))
            return
        await update.message.reply_text(
            f"Unknown command _{cmd}. Available: _coding <project>, _editing <video>, _f <file/folder>, _app <name>, _web <site>, _clear"
        )
        return

    message_count += 1
    logger.info(f"[#{message_count}] User {user_id}: {text}")

    try:
        from datetime import date

        today_str = date.today().strftime("%A, %B %d, %Y")
        # If a pattern-noticing offer is pending, fold it into context AND force
        # agent mode on — a bare "yeah set it" wouldn't otherwise trip the tool
        # heuristic, so Atlas couldn't actually create the reminder it offered.
        offer_ctx = consume_pattern_offer()
        use_tools = should_use_tools_for_text(text) or bool(offer_ctx)
        system_with_date = PERSONALITY + "\n\n" + (
            SYSTEM_INSTRUCTION if use_tools else LIGHTWEIGHT_CHAT_INSTRUCTION
        ).replace("__TODAY__", today_str)
        if use_tools:
            prefs_block = call_bridge("get_preferences", {})
            if prefs_block.startswith("SAVED USER PREFERENCES"):
                system_with_date += "\n\n" + prefs_block

        history = list(sessions.get(user_id, []))
        if offer_ctx:
            history.append({"role": "model", "parts": [{"text": offer_ctx}]})
        history.append({"role": "user", "parts": [{"text": text}]})
        final_text = ""

        # ── Agent loop with safety rails: max 8 steps, 2-min wall clock ───────
        start_time = time.monotonic()
        sent_working = False
        aborted_for_confirm = False

        for step in range(AGENT_MAX_STEPS):
            # Out of time or out of steps -> one final call WITHOUT tools so the
            # model reports what it got done so far instead of hanging.
            over_time = (time.monotonic() - start_time) > AGENT_TIMEOUT_SECONDS
            last_step = step == AGENT_MAX_STEPS - 1
            call_tools = use_tools and not over_time and not last_step

            data = await asyncio.to_thread(chat_with_gemini, history, system_with_date, call_tools)
            candidate = (data.get("candidates") or [{}])[0]
            model_content = candidate.get("content") or {"role": "model", "parts": []}
            parts = model_content.get("parts") or []
            history.append({"role": "model", "parts": parts})

            turn_text = extract_text(parts)
            if turn_text:
                final_text = turn_text

            if not call_tools:
                if over_time and not turn_text:
                    final_text = "That took longer than I expected, so I stopped there. Ask me again and I'll pick it back up."
                break

            function_calls = extract_function_calls(parts)
            if not function_calls:
                break

            # One quick bubble the first time real work starts (multi-step task),
            # so Aadi isn't staring at silence. Sent before the tools run.
            if not sent_working:
                sent_working = True
                await send_human(chat_id, "on it, gimme a sec")

            # Feature 4: model hit a wall — ask permission to build the tool.
            build_req = next((fc for fc in function_calls if fc.get("name") == "request_new_tool"), None)
            if build_req:
                cap = ((build_req.get("args") or {}).get("capability") or "").strip()
                if cap:
                    pending_toolbuild[user_id] = cap
                    await send_human(chat_id, f"i can't do that yet — want me to ask claude code to build that ability? ({cap})\n\nreply yes or no.")
                    aborted_for_confirm = True
                    break

            # Any destructive step pauses for confirmation on THIS channel.
            destructive = None
            for fc in function_calls:
                desc = destructive_description(fc.get("name", ""), fc.get("args") or {})
                if desc:
                    destructive = (fc, desc)
                    break
            if destructive:
                fc, desc = destructive
                pending_confirm[user_id] = {"action": fc.get("name"), "data": fc.get("args") or {}, "desc": desc}
                await send_human(chat_id, f"heads up — that would {desc}. want me to go ahead?\n\nreply yes or no.")
                aborted_for_confirm = True
                break

            for function_call in function_calls:
                tool_name = function_call.get("name", "")
                tool_args = function_call.get("args") or {}
                if not tool_name:
                    continue
                logger.info(f"  -> Tool: {tool_name}({tool_args})")
                # download_clip runs yt-dlp and can take well past the default 30s.
                tool_timeout = 300 if tool_name == "download_clip" else 30
                result = await asyncio.to_thread(call_bridge, tool_name, tool_args, tool_timeout)
                logger.info(f"  <- Result: {result[:120]}")
                history.append({
                    "role": "user",
                    "parts": [{
                        "functionResponse": {
                            "name": tool_name,
                            "response": {"name": tool_name, "content": str(result)},
                        }
                    }],
                })

        # A confirmation/permission question is now pending — end the turn here;
        # Aadi's next message resolves it. Don't persist the half-finished chain.
        if aborted_for_confirm:
            return

        # 16 msgs (~8 turns): history is resent on every call, so this is the
        # main token-cost dial. Old turns are context only (FOCUS rule).
        MAX_HIST = 16
        if len(history) > MAX_HIST:
            history = history[-MAX_HIST:]
            # Never let the window start on a functionResponse/model turn — an
            # orphaned functionResponse (its functionCall got sliced off) makes
            # Gemini reject the whole request with a 400.
            for i, msg in enumerate(history):
                if msg.get("role") == "user" and any("text" in p for p in msg.get("parts", [])):
                    history = history[i:]
                    break
            else:
                history = []
        # Shrink stored tool results — the model already used the full text this
        # turn; resending multi-KB blobs on every future message wastes tokens.
        for msg in history:
            for part in msg.get("parts", []):
                fr = part.get("functionResponse")
                if fr:
                    content = fr.get("response", {}).get("content")
                    if isinstance(content, str) and len(content) > 800:
                        fr["response"]["content"] = content[:800] + "... [truncated]"
        sessions[user_id] = history

        reply = clean_text(final_text) or "Done."
        await send_human(update.effective_chat.id, reply)

        try:
            plain_turns = []
            for msg in history:
                parts = msg.get("parts", [])
                turn_text = "".join(p.get("text", "") for p in parts if p.get("text"))
                if turn_text:
                    plain_turns.append({
                        "role": "Aadi" if msg.get("role") == "user" else "Atlas",
                        "text": turn_text,
                    })
            extract_facts(plain_turns[-4:])
        except Exception as exc:
            logger.error(f"extract_facts failed (reply already sent): {exc}")

    except Exception as exc:
        logger.error(f"Unhandled error: {exc}", exc_info=True)
        await update.message.reply_text(f"Something went wrong: {str(exc)}")


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "JARVIS Online.\n"
        "I control your Surface Pro.\n\n"
        "Commands:\n"
        "  _coding <project> -> open a Claude Code session\n"
        "  _f <name>         -> open folder or file\n"
        "  _app <name>       -> open application\n"
        "  _web <site>       -> open website\n"
        "  _reload           -> reload self-built tools\n"
        "  _clear            -> reset the conversation\n"
        "(!f, !app, !web still work too.)\n\n"
        "Or just ask me anything."
    )


async def clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not is_authorized(update.effective_user):
        return
    sessions.pop(user_id, None)
    await update.message.reply_text("Context cleared. Fresh start.")


def main():
    print("\n" + "=" * 60)
    print("  JARVIS Telegram Relay")
    print("  Bot: @Aadi_Personal_Bot")
    print("=" * 60)
    print(f"  Models: {', '.join(GEMINI_MODELS)}")

    try:
        requests.get("http://localhost:5000/docs", timeout=2)
        print("  Bridge connected at localhost:5000")
    except Exception:
        print("  Bridge not found, run 'python bridge.py' first.")

    if not GEMINI_API_KEY:
        print("  GEMINI_API_KEY is missing from .env")
        return

    try:
        test_response = requests.post(
            _gemini_url(GEMINI_MODELS[0]),
            json={"contents": [{"role": "user", "parts": [{"text": "hi"}]}]},
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        test_response.raise_for_status()
        print("  Gemini API connected")
    except Exception:
        print("  Gemini API not reachable, check your internet connection or API key.")

    if not TELEGRAM_TOKEN:
        print("  TELEGRAM_TOKEN is missing from .env")
        return

    if not ALLOWED_USER_IDS and not ALLOWED_USERNAMES:
        print("  WARNING: TELEGRAM_ALLOWED_USERS is not set in .env —")
        print("  ALL messages will be rejected. Add your Telegram username")
        print("  or user ID (from @userinfobot) to use the bot.")

    print("  Polling for messages...\n")

    async def _on_startup(application):
        humanize.set_bot(application.bot)
        n = fetch_dynamic_tools()
        if n:
            print(f"  Loaded {n} self-built tool(s) from atlas_tools/")
        asyncio.create_task(heartbeat_loop())

    app = Application.builder().token(TELEGRAM_TOKEN).post_init(_on_startup).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("clear", clear_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
