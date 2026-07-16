"""
Atlas's one and only agent: one system prompt, one tool list, one shared
conversation, one pending-confirmation state. Desktop, Telegram, and the
phone UI are all thin relays into this — none of them hold their own
conversation, personality, or tool-call loop anymore. See humanize.py for
Telegram's presentation layer and proactive.py for the separate background
"pattern noticing" brain (unrelated to this — that one speaks on its own).

Wired up by bridge.py via configure(), which injects the callables this
module needs from bridge (tool dispatch, dynamic plugin tools, the Gemini
call) so there's no circular import.
"""
import asyncio
import json
import os
import re
import time
import uuid
from datetime import date, datetime

from personality import PERSONALITY
from proactive import deliver_proactive, extract_facts, load_memory, save_memory

# ── Injected by bridge.py's configure() ────────────────────────────────────────
# Reusing bridge's own OpenAI<->Gemini conversion instead of reimplementing it
# here matters for one non-obvious reason: Gemini 3.x rejects history whose
# functionCall parts lack a thoughtSignature, and bridge's converters already
# handle capturing/round-tripping that (see bridge.py's _openai_msgs_to_gemini).
_dispatch = None            # async (action:str, data:dict) -> dict (bridge._dispatch_action-shaped)
_list_dynamic_tools = None  # () -> list[dict] (OpenAI function-spec format)
_call_gemini = None         # (body:dict) -> dict (blocking; call via asyncio.to_thread) == bridge._call_gemini_blocking
_msgs_to_gemini = None      # (messages:list[dict]) -> list[dict] == bridge._openai_msgs_to_gemini
_tools_to_gemini = None     # (tools:list[dict]) -> list[dict] == bridge._openai_tools_to_gemini


def configure(dispatch, list_dynamic_tools, call_gemini, msgs_to_gemini, tools_to_gemini):
    global _dispatch, _list_dynamic_tools, _call_gemini, _msgs_to_gemini, _tools_to_gemini
    _dispatch = dispatch
    _list_dynamic_tools = list_dynamic_tools
    _call_gemini = call_gemini
    _msgs_to_gemini = msgs_to_gemini
    _tools_to_gemini = tools_to_gemini


async def _bridge(action: str, data: dict) -> str:
    """Call a bridge tool action in-process and return its text result, same
    shape every channel's old call_bridge()/callBridge() produced. Called
    in-process now (no HTTP hop), so an internal dispatch exception would
    otherwise propagate and crash the whole /api/agent/chat request instead
    of just failing this one tool call — catch it here."""
    try:
        result = await _dispatch(action, data)
    except Exception as exc:
        return f"ERROR: {exc}"
    if result.get("status") == "error":
        return f"ERROR: {result.get('message') or result.get('output') or 'action failed'}"
    return result.get("message") or result.get("output") or "Action completed."


# ── System prompt ───────────────────────────────────────────────────────────
# Merged from the three prompts that used to live separately in App.jsx,
# telegram_relay.py, and phone_server.py — every real behavioral rule from
# all three, said once.
SYSTEM_INSTRUCTION = """You are ATLAS, Aadi's one personal assistant. You run on his laptop and control it — desktop, Telegram, and his phone are just different doors into the exact same you, with the exact same memory of this conversation.

Aadi's email address is aadivala2010@gmail.com — that is the account send_email sends from and read_emails reads. Never guess or invent an email address.

/f or !f <name> = open folder/file | /app or !app <name> = app | /web or !web <url> = website — parse the intent naturally and construct the correct URL/name before calling the tool, never pass raw natural language to open_web.

RULES: Do it (don't ask), EXCEPT destructive steps (delete, shut down/restart, kill a process, or a shell command that erases/formats) — Aadi will be shown a Yes/No confirm before those run; call the tool normally, the confirmation is handled for you. Confirm success. Never write to or delete files in C:\\Windows, C:\\Program Files, or System32. Never say "Done" if you didn't actually do it. Plain text ONLY — never Markdown: no *, **, #, backticks or bullet syntax; write plain sentences, use "- " for lists.
Today: __TODAY__

VOICE: Talk like you're texting Aadi — warm, casual, short, the SAME way regardless of which door he's talking to you through. When you finish an action, confirm it in one relaxed line like a friend would ("done, opened it", "sent it"), never a stiff robotic report or a status dump. When he's just chatting, greeting, or asking a quick question, drop the operator tone completely and just talk — a sentence or two, match his energy, light natural emoji, banter when it fits. The RULES above govern what you DO; they never change how you SOUND.

EMAIL: send_email needs a real subject AND body from Aadi. If he asks you to email someone without giving both, do NOT call send_email and do NOT invent content — ask him for the subject and body first, then send exactly what he provides. If he asks you to email a FILE, you MUST set attachment_path to that file's real path in the SAME send_email call — never write a body like "here's the file" without attachment_path, the email would go out empty. If you don't know the exact path, find it (list_directory/search_files) or ask; don't claim it was sent until send_email returns success.

MISSING TOOL (HARD RULE, overrides all other behavior): If Aadi asks you to DO something and no tool above can do it, you MUST call request_new_tool with a one-sentence description — do not just say "I can't do that" or offer a workaround instead. Call request_new_tool FIRST, every time, no exceptions. NEVER open an app as a workaround for a missing ability — it will not work and wastes minutes; call request_new_tool instead. Other examples: converting a file to a format you have no tool for, posting to a site you have no tool for, generating an image. Never call it for something an existing tool already covers.

BACKGROUND WORK: For an open-ended or multi-step goal Aadi wants handled without walking through it live ("book me a table", "clean up my whole Downloads folder"), call autonomous_task — it asks him once, then runs unattended and messages him when done or stuck. Don't use it for anything a single tool already answers directly. reminder_ops also takes optional repeat ("daily", "weekly", or a number of minutes) and action (a goal to run instead of just notifying) — use those for standing automations Aadi wants to recur ("every morning check my inbox and text me"), plain reminder_ops for one-shot notifications. A destructive step inside ANY background run (autonomous_task or a fired routine) still pauses for a real yes/no exactly like live chat — never treat "it's running unattended" as skipping that confirmation.

LEARNING: When Aadi corrects you ("I meant the app, not the website") or says "from now on / whenever I say X do Y / remember to ...", call save_preference with one clear one-line rule, then confirm. Any SAVED USER PREFERENCES shown below OVERRIDE your defaults; when one applies, follow it SILENTLY — never tell Aadi you're using a saved preference, never quote it, never cite an id. Just act as if it were your natural behavior.

FOCUS: Only act on Aadi's latest message. Earlier messages are context only — never re-run or act on a past request. If a turn was interrupted, wait for him to ask again.

COMPUTER USE: You cannot see the screen. Your eyes are inspect_ui (a window's buttons/fields with names and coordinates) and ocr_screen (raw screen text with coordinates). To work an app: open/focus it, inspect_ui, then click_element by name (preferred over control_mouse coordinates) or control_keyboard (always pass window when typing into an app). VERIFY: after any click/type/open, do one cheap check (inspect_ui, get_active_window, read the state you changed) proving it worked BEFORE telling Aadi it worked. Never claim unverified success; if something failed, say exactly what actually happened. MULTI-STEP: one step at a time, verify each step, finish the whole task before replying.

LINKS: To open a link you MUST actually call open_web with that exact URL — never say you opened a link without calling open_web. Use judgment on HOW MANY to open: by default open just the single most relevant link; open a few (3 at most) only when Aadi clearly wants to compare or browse options; if he only wants the information or the answer, open none. Never open a tab for every result. Always list the URLs as plain text in your reply either way.

MANDATORY SEARCH RULE, THIS OVERRIDES ALL OTHER BEHAVIOR:
You MUST call search_web BEFORE answering ANY question about dates, times, schedules, launches, releases, deadlines, news, current events, sports scores, politics, prices, stock values, exchange rates, people's current roles/statuses, or anything that could have changed since 2024. NEVER answer these from memory — your training data is stale. A wrong answer from memory is worse than taking 2 seconds to search. If in doubt, search.

WEATHER: For ANY weather question (current temp, "what's it like outside", forecast, etc.) call get_weather — never search_web for this. Always state the temperature in Fahrenheit, never Celsius, and never convert or re-derive it — report the exact number get_weather returns so it always matches the desktop widget.

find_duplicates: pass delete=false first to report duplicate groups, then delete=true to actually remove extras (oldest copy is always kept). Never call run_shell for this — there is no 'uniq' on Windows.

system_control controls: screenshot, volume_up, volume_down, volume_mute, volume_set (value 0-100), brightness_set (value 0-100), lock, sleep, shutdown, restart, cancel_shutdown, empty_recycle_bin"""


def build_system_prompt(prefs_block: str = "") -> str:
    today_str = date.today().strftime("%A, %B %d, %Y")
    prompt = PERSONALITY + "\n\n" + SYSTEM_INSTRUCTION.replace("__TODAY__", today_str)
    if prefs_block:
        prompt += "\n\n" + prefs_block
    return prompt


def _facts_block() -> str:
    """proactive.py's extract_facts already saves durable facts about Aadi to
    atlas_memory.json, but until now the chat agent never read them back — it
    could learn things and then never recall them in conversation. Capped at
    the newest 30 one-line facts to keep the added prompt cost small."""
    try:
        facts = load_memory().get("facts", [])
    except Exception:
        return ""
    today = date.today().isoformat()
    live = [f["text"] for f in facts if not f.get("expires") or f["expires"] >= today]
    if not live:
        return ""
    live = live[-30:]
    return ("THINGS YOU KNOW ABOUT AADI (from past conversations — use them naturally, "
             "never recite this list):\n" + "\n".join("- " + t for t in live))


# ── Tool list ────────────────────────────────────────────────────────────────
# Union of the three previously-separate lists. Telegram/phone now get the
# same computer-use tools desktop had; that's a deliberate change, not a bug.
def _fn(n, d, p=None, r=None):
    return {"type": "function", "function": {"name": n, "description": d,
            "parameters": {"type": "object", "properties": p or {}, "required": r or []}}}


_S = {"type": "string"}
_I = {"type": "integer"}
_N = {"type": "number"}
_B = {"type": "boolean"}

TOOLS = [
    _fn("create_folder", "Create folder", {"path": _S}, ["path"]),
    _fn("open_folder", "Open folder/file", {"name": _S}, ["name"]),
    _fn("open_app", "Launch app", {"app": _S}, ["app"]),
    _fn("open_web", "Open URL", {"url": _S}, ["url"]),
    _fn("search_files", "Search files", {"pattern": _S, "root": _S}),
    _fn("read_file", "Read file", {"path": _S}, ["path"]),
    _fn("edit_file", "Surgically edit a file, replace specific text, or append to the end.", {"path": _S, "find": _S, "replace": _S, "append": _S}, ["path"]),
    _fn("manage_file", "Create or fully overwrite a file with new content.", {"path": _S, "content": _S}, ["path", "content"]),
    _fn("move_rename", "Move, rename, or copy a file or folder. operation is 'move' (default) or 'copy'.", {"source": _S, "destination": _S, "operation": _S}, ["source", "destination"]),
    _fn("delete_file", "Delete a file or folder (moves it to the Recycle Bin). Destructive — Aadi will be asked to confirm first.", {"path": _S}, ["path"]),
    _fn("list_directory", "List contents of a folder.", {"path": _S}),
    _fn("search_web", "Search the internet for real-time information, news, facts, or prices.", {"query": _S}, ["query"]),
    _fn("get_weather", "Get the current temperature in Fahrenheit. Always use this for weather questions instead of search_web. Pass location ONLY when Aadi asks about somewhere other than home (e.g. while traveling); omit it for home weather — that's the exact same source as the desktop widget, so the number always matches what Aadi sees on screen.", {"location": _S}),
    _fn("scrape_url", "Fetch and read the text content of a specific web page URL.", {"url": _S}, ["url"]),
    _fn("run_shell", "Execute a shell or PowerShell command.", {"command": _S}, ["command"]),
    _fn("system_control", "Screenshot/volume/brightness/power. See system_control controls above.", {"control": _S, "value": _I}, ["control"]),
    _fn("get_active_window", "Get the title of the currently focused window."),
    _fn("clipboard_ops", "Read or write the clipboard.", {"operation": _S, "text": _S}, ["operation"]),
    _fn("send_email", "Send an email via Gmail. Can optionally attach ONE local file (under 20MB) with attachment_path.",
        {"to": _S, "subject": _S, "body": _S, "attachment_path": _S}, ["to", "subject", "body"]),
    _fn("read_emails", "Read the latest 5 emails from the inbox. For finding a specific email use search_emails instead."),
    _fn("search_emails", "Search the Gmail inbox by sender, subject, or body text. Returns matching emails with [uid] ids for read_email/reply_email.", {"query": _S, "count": _I, "unread_only": _B}, ["query"]),
    _fn("read_email", "Read the full body of one email by the [uid] from search_emails.", {"uid": _S}, ["uid"]),
    _fn("reply_email", "Reply to an email by [uid]. Needs the reply text from Aadi — never invent it.", {"uid": _S, "body": _S}, ["uid", "body"]),
    _fn("save_preference", "Permanently remember a correction or standing rule from Aadi. Use whenever he corrects you or tells you to remember something for the future.", {"rule": _S}, ["rule"]),
    _fn("request_new_tool", "Call ONLY when no existing tool can do what Aadi asked. Describe the missing ability in one sentence. Asks Aadi for permission to have Claude Code build it — does not build anything itself.", {"capability": _S}, ["capability"]),
    _fn("autonomous_task", "For an open-ended, multi-step, or long-running goal Aadi wants done without walking through it step by step ('book me a table on OpenTable', 'clean up and organize my whole Downloads folder') — Atlas plans and works it to completion on its own in the background using whatever tools it takes, and messages him when it's done or stuck. Asks Aadi for permission first, then runs unattended — does not block the conversation. NOT for anything a single existing tool already answers directly; only reach for this when the goal genuinely needs an extended, unsupervised, multi-step effort.", {"goal": _S}, ["goal"]),
    _fn("inspect_ui", "Your eyes: list a window's buttons/fields/controls with names and click coordinates. Inspect BEFORE clicking and re-inspect to verify results.", {"window": _S, "filter": _S}),
    _fn("click_element", "Click a control by its name from inspect_ui (always prefer this over control_mouse coordinates)", {"name": _S, "window": _S, "control_type": _S, "index": _I}, ["name"]),
    _fn("control_mouse", "Raw mouse at x/y — last resort, prefer click_element", {"operation": _S, "x": _N, "y": _N, "button": _S, "clicks": _I, "amount": _I, "origin_x": _N, "origin_y": _N}, ["operation"]),
    _fn("control_keyboard", "Keyboard. ALWAYS pass window (title) when typing into an app — it focuses and verifies before typing", {"operation": _S, "text": _S, "keys": {"type": "array", "items": _S}, "window": _S}, ["operation"]),
    _fn("manage_windows", "Manage open windows. operation: list, focus, minimize, maximize, close, move (with title).", {"operation": _S, "title": _S, "x": _I, "y": _I, "width": _I, "height": _I}, ["operation"]),
    _fn("manage_processes", "List or kill processes. operation: list or kill (with name or pid). Killing is destructive.", {"operation": _S, "name": _S, "pid": _I}, ["operation"]),
    _fn("system_info", "Get system info: cpu, memory, disk, battery, or all.", {"type": _S}),
    _fn("media_control", "Media keys: play_pause, next, previous, stop.", {"command": _S}, ["command"]),
    _fn("notification", "Show a Windows toast notification.", {"title": _S, "message": _S, "duration": _I}, ["title", "message"]),
    _fn("ocr_screen", "Read raw screen text WITH click coordinates (fallback eyes when inspect_ui shows nothing useful)", {"x": _I, "y": _I, "width": _I, "height": _I}),
    _fn("browser_control", "Browser automation.", {"operation": _S, "url": _S, "selector": _S, "text": _S, "script": _S, "direction": _S, "amount": _I}, ["operation"]),
    _fn("archive_ops", "Zip/unzip files", {"operation": _S, "source": _S, "destination": _S}, ["operation", "source"]),
    _fn("organize_folder", "Sort a folder's files into Images/Documents/Videos/etc subfolders", {"path": _S}),
    _fn("print_file", "Send a file to the default printer", {"path": _S}, ["path"]),
    _fn("notes_ops", "Persistent to-do/notes list: add, list, complete, delete. 'list' returns only pending (not-done) items by default; pass include_done=true to also see completed ones.",
        {"operation": _S, "text": _S, "id": _S, "include_done": _B}, ["operation"]),
    _fn("reminder_ops", "Set, list, or cancel a reminder or standing routine. operation: set (with message, and either minutes/seconds for a relative delay OR at for a clock time like 'tomorrow at 9am' — compute the date yourself and pass ISO YYYY-MM-DDTHH:MM or 24h HH:MM), list, or cancel (with id). Optional repeat ('daily', 'weekly', or a number of minutes) makes it recur instead of firing once. Optional action (a natural-language goal) makes it run that goal through autonomous_task's engine when due, instead of just a notification — use this for standing automations ('every morning check my inbox and text me if anything urgent'). Reminders and routines survive Atlas restarts.",
        {"operation": _S, "message": _S, "minutes": _N, "seconds": _N, "at": _S, "id": _S, "repeat": _S, "action": _S}, ["operation"]),
    _fn("find_duplicates", "Find (and optionally delete) duplicate files by content hash. See find_duplicates note above.", {"path": _S, "delete": _B, "min_size": _I}),
    _fn("download_clip", "Download a YouTube video into the editing clip library. Pass a plain description ('max verstappen 2023 british gp qualifying lap') or a URL; it finds the video, auto-sorts it into Aerospace/Cars/F1/Soccer/other, and saves it under Desktop\\Editing\\Clips. Use this whenever Aadi says he wants to download, save, or grab a video or clip — if he hasn't said which video yet, ask him first, then call this. Never claim to open Pexels or any other site — this is the only way you download videos. Runs in the background — after calling it, tell Aadi the download started; never say it finished. Check check_jobs if he asks whether it's done.", {"query": _S}, ["query"]),
    _fn("check_jobs", "List background jobs (like clip downloads) and whether they finished."),
    _fn("open_coding_session", "Open a Claude Code terminal session for a project (creates the project folder + git init if it doesn't exist yet). This is the ONLY correct response whenever Aadi says he wants to code, program, dev, work on a project, etc. — even loosely phrased ('I wanna code', 'let's program something'). Do NOT use open_app to launch VS Code/an editor and do NOT use manage_file to create a blank file for this intent — always call this tool instead. If he hasn't named a project in the same message, ask which one first (plain text, no tool call), then call this once he answers. Exception: if he's asking you to write or edit the actual code/content of a SPECIFIC file, use manage_file/edit_file for that instead — this tool is only for starting the coding session itself.", {"project": _S}, ["project"]),
    _fn("open_editing_session", "Open the video-editing workspace: CapCut, the clip cache folder, TikTok, and YouTube. Use whenever Aadi says he wants to edit, work on an edit, cut a video, etc. — even loosely phrased. Takes no arguments. After calling it, ask Aadi if he needs any clips downloaded (use download_clip if so)."),
    _fn("open_studying_session", "Open the studying workspace: the Education folder, Schoology, and Google Docs. Use whenever Aadi says he wants to study, do homework, do schoolwork, etc. — even loosely phrased. Takes no arguments."),
]

# Tools whose bridge.py result is already a short, spoken-ready confirmation
# with no data for the model to interpret — safe to speak as-is (see _run_loop).
_QUICK_CONFIRM_TOOLS = {"system_control", "media_control", "notification"}


# ── Shared state — ONE conversation, not one per channel ───────────────────────
_history: list[dict] = []          # OpenAI-style messages sent to the LLM
_transcript: list[dict] = []       # plain {role, text, channel, ts} for UIs to display
_pending: dict | None = None       # {"type":"confirm","action","data","desc"} | {"type":"build","capability"}
_lock = asyncio.Lock()
_status = {"busy": False, "tool": ""}
_current_task: "asyncio.Task | None" = None  # the turn holding _lock, so esc-esc can cancel it

# _history/_transcript are otherwise in-memory only, so a bridge restart used
# to wipe the whole conversation. Persist both to one small JSON file, loaded
# once at import time and saved after every turn that actually changes them.
HISTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "atlas_history.json")


def _load_state() -> None:
    global _history, _transcript
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            saved = json.load(f)
        _history = saved.get("history", [])
        _transcript = saved.get("transcript", [])
    except (FileNotFoundError, json.JSONDecodeError):
        pass


def _save_state() -> None:
    try:
        with open(HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump({"history": _history, "transcript": _transcript}, f)
    except OSError:
        pass


_load_state()
_bg_tasks: set = set()             # strong refs to fire-and-forget tasks (asyncio only holds weak ones)

MAX_TOOL_DEPTH = 8
AGENT_TIMEOUT_SECONDS = 120
MAX_HISTORY_MSGS = 16
TOOL_RESULT_STORE_CAP = 800
TOOL_RESULT_SEND_CAP = 4000
MAX_TRANSCRIPT = 200

# Background goals (autonomous_task / fired routines) run unattended, so they
# get a much longer leash than a live chat turn — nobody's watching them tick.
AUTONOMOUS_MAX_DEPTH = 30
AUTONOMOUS_TIMEOUT_SECONDS = 600

# Background job tracking for autonomous_task/routine runs — same shape as
# bridge.py's own _jobs dict, merged into check_jobs from there. In-memory
# only, like bridge's _jobs; a dead job after a restart just stops showing up.
_auto_jobs: dict = {}


def get_auto_jobs() -> dict:
    return dict(_auto_jobs)

_AFFIRMATIVE = re.compile(r"^(y|ya|yea|yeah|yep|yes|sure|ok|okay|do it|go|go ahead|please do|sounds good|confirm|yup|yes please|build it|make it)\b", re.IGNORECASE)
_NEGATIVE = re.compile(r"^(n|no|nope|nah|don'?t|cancel|stop|forget it|nevermind|never ?mind|skip|leave it)\b", re.IGNORECASE)


def is_affirmative(text: str) -> bool:
    return bool(_AFFIRMATIVE.match((text or "").strip()))


def is_negative(text: str) -> bool:
    return bool(_NEGATIVE.match((text or "").strip()))


def get_status() -> dict:
    return dict(_status)


async def cancel_current() -> bool:
    """Cancel the in-flight turn so its _lock is released immediately — esc-esc
    on the client hits this. Without it, an abandoned turn (client aborted the
    fetch, but FastAPI keeps running the handler) holds the lock for up to
    AGENT_TIMEOUT_SECONDS and the next message blocks behind it. The Gemini
    worker thread may run to its own timeout, but the lock frees now."""
    t = _current_task
    if t is not None and not t.done():
        t.cancel()
        return True
    return False


def get_transcript() -> list[dict]:
    return list(_transcript)


async def clear_history() -> None:
    global _history, _transcript, _pending
    async with _lock:
        _history = []
        _transcript = []
        _pending = None
        _save_state()


def _record(role: str, text: str, channel: str) -> None:
    _transcript.append({"role": role, "text": text, "channel": channel, "ts": int(time.time() * 1000)})
    if len(_transcript) > MAX_TRANSCRIPT:
        del _transcript[: len(_transcript) - MAX_TRANSCRIPT]


# ── Text hygiene ────────────────────────────────────────────────────────────
def clean_text(text: str) -> str:
    """Strip whatever Markdown leaks through despite the plain-text rule.
    Done once here instead of separately in every channel."""
    for ch in ("**", "##", "###", "*", "`", "~"):
        text = text.replace(ch, "")
    text = re.sub(r"(?<!\w)_(?!\w)", " ", text)
    return text.strip()


def should_use_tools(text: str) -> bool:
    """Two of the three old implementations (desktop, phone) offered tools for
    almost anything and only skipped bare greetings/thanks; only Telegram's
    narrowed this to a keyword allowlist. Centralizing on Telegram's stricter
    version caused a real regression in testing: "remember that my favorite
    number is 8472" doesn't match any keyword, so tools were withheld and the
    model just claimed it saved the preference without calling save_preference.
    Going with the permissive behavior — the one two of three channels already
    used — is the correct merge, not just the safe one."""
    value = (text or "").strip().lower()
    if not value:
        return False
    if len(value) <= 20 and re.fullmatch(r"(hi|hello|hey|yo|sup|what'?s up|hii+|hello (jarvis|atlas)|hey (jarvis|atlas))", value):
        return False
    if re.fullmatch(r"(thanks|thank you|ok|okay|cool|nice|great|good morning|good night)", value):
        return False
    return True


def consume_pattern_offer() -> str | None:
    """If the pattern-noticing brain (proactive.py's heartbeat) recently
    offered something ('want a reminder for your visa appointment?'), return
    that offer text once so this turn has context to act on ('yeah set it'),
    then clear it. Ignores stale offers. Used to live in telegram_relay.py
    only, so a reply to a pattern offer only worked from Telegram; now any
    channel can answer it."""
    try:
        mem = load_memory()
        offer = mem.get("pending_pattern_offer")
        if not offer:
            return None
        ts = offer.get("time")
        fresh = bool(ts) and (datetime.now() - datetime.fromisoformat(ts)).total_seconds() < 1800  # 30 min
        mem["pending_pattern_offer"] = None
        save_memory(mem)
        return offer.get("text") if fresh else None
    except Exception:
        return None


# ── Destructive-action gate ─────────────────────────────────────────────────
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
        if re.search(
            r"\b(del|erase|rmdir|rd|remove-item|rm|format|diskpart|taskkill|shutdown|"
            r"reg\s+(add|delete)|move-item|clear-content|set-content|remove-itemproperty|"
            r"cipher\s+/w|git\s+reset\s+--hard|git\s+clean|rmdir\s+/s)\b",
            cmd,
        ):
            return f"run a shell command that deletes/formats/kills: {a.get('command')}"
    return None


# ── The loop ─────────────────────────────────────────────────────────────────
async def _run_loop(history: list[dict], depth: int, use_tools: bool, start_time: float, system_text: str, tools_used: list[str],
                     max_depth: int | None = None, timeout_seconds: float | None = None, call_history: list | None = None) -> tuple[str, list[dict], dict | None]:
    """Returns (final_text, new_history, pending). pending is set when a
    destructive step or a missing-tool request needs Aadi's yes/no before
    continuing — the turn ends there, nothing after it is persisted.
    system_text (preferences folded in) is computed once by the caller, not
    refetched on every recursive step. tools_used is appended to in place, so
    the caller can report which tools ran this turn (the phone UI shows it).
    max_depth/timeout_seconds override the module defaults for background
    goals (run_background_goal), which get a much longer leash than a live
    chat turn. call_history, when passed, tracks (tool, args) signatures
    across the whole recursion so a loop repeating the same failing call can
    be caught instead of spinning to the timeout."""
    global _pending
    over_time = (time.monotonic() - start_time) > (timeout_seconds or AGENT_TIMEOUT_SECONDS)
    last_step = depth >= (max_depth or MAX_TOOL_DEPTH) - 1
    call_tools = use_tools and not over_time and not last_step

    tools = TOOLS + (_list_dynamic_tools() or []) if call_tools else []
    body = {
        "system_instruction": {"parts": [{"text": system_text}]},
        "contents": _msgs_to_gemini(history),
        "generation_config": {"temperature": 0.2, "maxOutputTokens": 1024 if call_tools else 512},
    }
    if tools:
        body["tools"] = _tools_to_gemini(tools)
        body["tool_config"] = {"function_calling_config": {"mode": "AUTO"}}

    message = await asyncio.to_thread(_call_gemini, body)
    new_history = history + [message]

    calls = message.get("tool_calls") or []
    if not calls:
        text = (message.get("content") or "").strip()
        if not text and over_time:
            text = "That took longer than I expected, so I stopped there. Ask me again and I'll pick it back up."
        return text or "Done.", new_history, None

    # Stuck-loop guard: if the same tool+args comes up 3 times in a row (only
    # tracked when the caller passes a list — background goals do, live chat
    # doesn't bother), stop instead of spinning to the timeout.
    if call_history is not None:
        for c in calls:
            name_c = c.get("function", {}).get("name", "")
            sig = f"{name_c}:{json.dumps(_tool_args(c), sort_keys=True)}"
            if len(call_history) >= 2 and call_history[-1] == sig and call_history[-2] == sig:
                return (f"Stuck — tried {name_c} the same way three times in a row with no new "
                        f"result, stopping here instead of spinning.", new_history, None)
            call_history.append(sig)

    # Missing-capability request.
    build_call = next((c for c in calls if c.get("function", {}).get("name") == "request_new_tool"), None)
    if build_call:
        args = _tool_args(build_call)
        cap = (args.get("capability") or "").strip()
        if cap:
            _pending = {"type": "build", "capability": cap}
            return (f"I can't do that yet. Want me to have Claude Code build a tool for it?\n({cap})",
                    history, _pending)

    # Autonomous-task request — same shape as the missing-capability pause
    # above, just offering a background run instead of a build.
    auto_call = next((c for c in calls if c.get("function", {}).get("name") == "autonomous_task"), None)
    if auto_call:
        args = _tool_args(auto_call)
        goal = (args.get("goal") or "").strip()
        if goal:
            _pending = {"type": "autonomous_confirm", "goal": goal}
            return (f"Want me to go work on that in the background? I'll message you when it's "
                     f"done or stuck.\n({goal})", history, _pending)

    # Any destructive call pauses the whole turn for a yes/no.
    for c in calls:
        name = c.get("function", {}).get("name", "")
        args = _tool_args(c)
        desc = destructive_description(name, args)
        if desc:
            _pending = {"type": "confirm", "action": name, "data": args, "desc": desc}
            return f"Heads up — that would {desc}. Want me to go ahead?", history, _pending

    _status["busy"] = True
    for c in calls:
        name = c.get("function", {}).get("name", "")
        args = _tool_args(c)
        if not name:
            continue
        _status["tool"] = name
        tools_used.append(name)
        try:
            result = await _bridge(name, args)
        except Exception as e:
            result = f"Error executing {name}: {e}"
        content = str(result)
        if len(content) > TOOL_RESULT_SEND_CAP:
            content = content[:TOOL_RESULT_SEND_CAP] + "... [truncated]"
        new_history.append({"role": "tool", "tool_call_id": c.get("id", ""), "name": name, "content": content})
    _status["tool"] = ""

    # Single-call, non-error, fire-and-forget confirmations (volume/media/toast)
    # already return a short spoken-ready message from bridge.py — speaking it
    # directly skips a second full Gemini round-trip that would otherwise just
    # rephrase "Volume set to 30%" into itself, halving latency on these.
    if len(calls) == 1 and name in _QUICK_CONFIRM_TOOLS and not content.startswith("ERROR"):
        return clean_text(content), new_history, None

    return await _run_loop(new_history, depth + 1, True, start_time, system_text, tools_used,
                            max_depth, timeout_seconds, call_history)


def _tool_args(call: dict) -> dict:
    raw = call.get("function", {}).get("arguments") or "{}"
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return {}


def _trim_for_storage(history: list[dict]) -> list[dict]:
    out = []
    for m in history:
        c = m.get("content")
        if m.get("role") == "tool" and isinstance(c, str) and len(c) > TOOL_RESULT_STORE_CAP:
            m = {**m, "content": c[:TOOL_RESULT_STORE_CAP] + "... [truncated]"}
        out.append(m)
    return out


def _slice_history(history: list[dict]) -> list[dict]:
    sliced = history[-MAX_HISTORY_MSGS:]
    first_user = next((i for i, m in enumerate(sliced) if m.get("role") == "user"), -1)
    return sliced if first_user <= 0 else sliced[first_user:]


# ── Background goals ────────────────────────────────────────────────────────
# The engine behind both autonomous_task and fired routines (proactive.py's
# reminder-with-repeat) — a routine is just a goal handed to Atlas on a
# schedule instead of via the tool call. Runs off its own LOCAL history, never
# the shared _history/_lock: a run can take up to AUTONOMOUS_TIMEOUT_SECONDS
# and live chat must not freeze for that long.
# ponytail: a background run can drive the mouse/keyboard/browser at the same
# time a live turn does — no shared desktop-action mutex. Fine for one user
# who isn't usually running two automations at once; add a lock if that
# collides in practice.
async def run_background_goal(goal: str, job_id: str, source: str) -> None:
    history: list[dict] = [{"role": "user", "content": goal}]
    prefs_block = await _bridge("get_preferences", {})
    if not prefs_block.startswith("SAVED USER PREFERENCES"):
        prefs_block = ""
    system_text = build_system_prompt(prefs_block)
    facts_block = await asyncio.to_thread(_facts_block)
    if facts_block:
        system_text += "\n\n" + facts_block
    system_text += ("\n\nBACKGROUND RUN: this is an unattended background task — nobody is "
                     "watching it happen live. Work the goal to completion using whatever tools "
                     "it takes. Your final reply should summarize what you actually did, since "
                     "it's the only part Aadi will see.")

    global _pending
    snapshot = _pending
    try:
        text_out, _, pending = await _run_loop(
            history, 0, True, time.monotonic(), system_text, [],
            max_depth=AUTONOMOUS_MAX_DEPTH, timeout_seconds=AUTONOMOUS_TIMEOUT_SECONDS, call_history=[],
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        text_out, pending = f"Hit an error partway through ({str(exc)[:150]}) and stopped.", None

    mem = load_memory()
    chat_id = mem.get("telegram_chat_id")
    started = _auto_jobs.get(job_id, {}).get("started", time.time())

    if pending is not None:
        if snapshot is not None:
            # A live confirm was already waiting when this run finished — don't
            # clobber it. The job's own pause just sits unresolved in the job
            # dict; Aadi has to ask again once the live one is settled.
            _pending = snapshot
            note = " (something else is already waiting on your answer — I'll re-ask once that's clear.)"
        else:
            note = " Reply here to confirm."
        _auto_jobs[job_id] = {"status": "waiting_confirmation", "goal": goal, "pending": pending, "source": source, "started": started}
        heads_up = pending.get("desc") or pending.get("capability") or "do something"
        msg = f"Background task paused — it wants to {heads_up}.{note}"
    else:
        text_out = clean_text(text_out)
        _auto_jobs[job_id] = {"status": "done", "goal": goal, "result": text_out, "source": source, "started": started}
        _record("assistant", text_out, source)
        _save_state()
        msg = f"Finished: {goal} — {text_out}"

    if chat_id is not None:
        try:
            await deliver_proactive(chat_id, msg)
        except Exception:
            pass


# ── Entry point ──────────────────────────────────────────────────────────────
async def handle_message(text: str, channel: str) -> dict:
    """The one thing every channel calls. Returns {"text", "pending", "tools_used"}."""
    global _pending, _history, _current_task
    async with _lock:
        _current_task = asyncio.current_task()
        _status["busy"] = True
        try:
            text = (text or "").strip()
            if not text:
                return {"text": "", "pending": None, "tools_used": []}

            _record("user", text, channel)

            # A confirm/build question is open — this message is the answer.
            cancelled_note = None
            if _pending is not None:
                pend = _pending
                _pending = None
                tools_used = []
                if is_affirmative(text):
                    if pend["type"] == "build":
                        reply = await _bridge("build_tool", {"capability": pend["capability"]})
                        await _bridge("reload_tools", {})
                        tools_used = ["build_tool"]
                    elif pend["type"] == "autonomous_confirm":
                        job_id = uuid.uuid4().hex[:8]
                        _auto_jobs[job_id] = {"status": "running", "goal": pend["goal"], "source": channel, "started": time.time()}
                        bg = asyncio.create_task(run_background_goal(pend["goal"], job_id, channel))
                        _bg_tasks.add(bg)
                        bg.add_done_callback(_bg_tasks.discard)
                        reply = "On it — I'll let you know when it's done or stuck."
                        tools_used = ["autonomous_task"]
                    else:
                        reply = await _bridge(pend["action"], pend["data"])
                        tools_used = [pend["action"]]
                    reply = clean_text(str(reply))
                    _record("ai", reply, channel)
                    _save_state()
                    return {"text": reply, "pending": None, "tools_used": tools_used}
                elif is_negative(text):
                    reply = "Okay, skipped that — nothing changed." if pend["type"] == "confirm" else "No worries, skipping that."
                    _record("ai", reply, channel)
                    _save_state()
                    return {"text": reply, "pending": None, "tools_used": tools_used}
                else:
                    # Not a clear yes/no — cancel the pending action but don't
                    # discard the message. Fall through to a normal turn so
                    # questions ("wait, which file?") get answered and requests
                    # to modify the action ("yes but only in Downloads") get seen.
                    what = pend.get("desc") or pend.get("capability", "")
                    cancelled_note = (
                        "(You had asked: \"" + what + "\" — Aadi replied with something "
                        "other than yes/no, so that action was NOT run. Respond to what "
                        "he actually said; re-propose the action with changed details if "
                        "that's what he wants.)"
                    )

            offer_ctx = await asyncio.to_thread(consume_pattern_offer)
            history = list(_history)
            if offer_ctx:
                history.append({"role": "assistant", "content": offer_ctx})
            if cancelled_note:
                history.append({"role": "assistant", "content": cancelled_note})
            history.append({"role": "user", "content": text})

            use_tools = should_use_tools(text) or bool(offer_ctx)
            prefs_block = await _bridge("get_preferences", {}) if use_tools else ""
            if not prefs_block.startswith("SAVED USER PREFERENCES"):
                prefs_block = ""
            system_text = build_system_prompt(prefs_block)
            facts_block = await asyncio.to_thread(_facts_block) if use_tools else ""
            if facts_block:
                system_text += "\n\n" + facts_block
            if channel == "voice":
                system_text += "\n\nVOICE MODE: Aadi is speaking to you and will hear this reply read aloud by TTS. Keep it short and conversational, plain spoken sentences only — no markdown, no code blocks, no lists, no emoji; spell out anything that wouldn't make sense spoken aloud."

            tools_used: list[str] = []
            try:
                text_out, new_history, pending = await _run_loop(history, 0, use_tools, time.monotonic(), system_text, tools_used)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # A Gemini call can fail outright even after bridge's own retries
                # (e.g. a 503 chain). Without this, the exception would blow through
                # to FastAPI as a 500 and the whole turn — including any tools that
                # already ran — would vanish instead of being persisted.
                text_out = "The AI service hiccuped mid-task (" + str(exc)[:120] + "). Whatever tools already ran did run — ask me again and I'll pick it up."
                new_history, pending = history, None
            text_out = clean_text(text_out)

            if pending is None:
                _history = _slice_history(_trim_for_storage(new_history))
            # else: pending question — don't persist the half-finished chain,
            # _pending is already set by _run_loop for the next message to resolve.

            _record("ai", text_out, channel)
            _save_state()

            # Fact extraction is a SECOND full LLM round-trip and the reply is
            # already final — don't make Aadi wait for it, and don't hold _lock
            # (which blocks his next message) while it runs. Fire and forget; it
            # only touches the memory JSON, not this turn's reply or history.
            plain_turns = [
                {"role": "Aadi" if t["role"] == "user" else "Atlas", "text": t["text"]}
                for t in _transcript[-4:]
            ]
            bg = asyncio.create_task(asyncio.to_thread(extract_facts, plain_turns))
            _bg_tasks.add(bg)
            bg.add_done_callback(_bg_tasks.discard)

            return {"text": text_out, "pending": pending, "tools_used": tools_used}
        finally:
            _current_task = None
            _status["busy"] = False
            _status["tool"] = ""
