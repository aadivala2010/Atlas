# ATLAS UPGRADE — IMPLEMENTATION PROMPT

You are working on Atlas, a personal AI assistant that runs on Aadi's Windows 11
laptop. Do the 13 numbered tasks below IN ORDER, ONE AT A TIME. After each task:
run `python -m py_compile <every file you edited>`, fix any error, then `git add`
and `git commit` that task with a one-line message, then move to the next task.

## THE CODEBASE (read this first)

- `bridge.py` — FastAPI server on 127.0.0.1:5000. Contains every tool
  implementation inside one giant `_dispatch_action(req)` function that
  dispatches on `req.action` (string) with `req.data` (dict). Every tool returns
  `{"status": "success", "output" or "message": str}` or
  `{"status": "error", "message": str}`.
- `agent.py` — the one shared agent. `TOOLS` is the list of tool specs given to
  the LLM (built with the `_fn(name, description, params, required)` helper).
  `handle_message(text, channel)` is the entry point; `_run_loop` is the tool
  loop; `_pending` holds an open confirm question; `destructive_description`
  decides what needs a yes/no confirm.
- `proactive.py` — background brain. `load_memory()` / `save_memory(mem)` read
  and write `atlas_memory.json`, which has a `"facts"` list of
  `{"id","text","category","expires","created","times_mentioned"}`.
- `telegram_relay.py`, `phone/phone_server.py`, `client/` — thin relays. DO NOT
  TOUCH THEM in any task.
- `HOME_BASE` (in bridge.py) is the project folder; `USER_ROOT` is
  `C:\Users\aadiv`.

## HARD RULES — NEVER VIOLATE THESE

1. NEVER change `_GEMINI_MODELS` in bridge.py or add any new LLM/API call that
   doesn't already exist. The model is gemini-3.1-flash-lite and stays that way.
2. NEVER add a new pip dependency. Only stdlib and packages already imported in
   bridge.py (requests, bs4, playwright, psutil, etc.).
3. Always use `127.0.0.1`, never `localhost` (localhost stalls ~2s on this PC).
4. Do not edit: `client/`, `phone/`, `telegram_relay.py`, `humanize.py`,
   `personality.py`, `.env`, `config.js`, anything in `.venv/`.
5. Do not rename or delete any existing function, endpoint, or tool name.
6. Do not reformat files or rewrite code you weren't asked to change. Make the
   smallest edit that completes the task.
7. New persistent files go in `HOME_BASE` (the project folder), written with
   `encoding="utf-8"`, loaded with a try/except that tolerates a missing or
   corrupt file (copy the pattern of `_load_notes`/`_save_notes` in bridge.py).
8. When you add a tool to `agent.py`'s `TOOLS`, the `action` string in bridge.py
   must match the tool `name` exactly.
9. You cannot restart the app to test. Verify with `py_compile` plus, where a
   task says so, a tiny throwaway script run with the project venv's python
   (`.venv\Scripts\python.exe`). Delete throwaway scripts before committing.

---

## TASK 1 — File logging so failures can be diagnosed

**Edit: bridge.py only.**

Near the top of bridge.py (after `load_dotenv()`), set up a rotating log:

```python
import logging
from logging.handlers import RotatingFileHandler

_log = logging.getLogger("atlas")
_log.setLevel(logging.INFO)
_log.addHandler(RotatingFileHandler(
    os.path.join(HOME_BASE, "atlas.log"), maxBytes=2_000_000, backupCount=2, encoding="utf-8"))
_log.handlers[-1].setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
```

Then wrap the BODY of `_dispatch_action` so every tool call is logged with its
duration and outcome. Do it without touching the existing code inside: rename
the existing function to `_dispatch_action_inner` and create a new
`_dispatch_action` with the same signature:

```python
async def _dispatch_action(req: CommandRequest):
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
```

Also add one `_log.error(...)` line inside `_call_gemini_blocking` right before
its final `raise HTTPException(...)`, logging the joined errors.

**Verify:** `py_compile`, then a throwaway script that imports bridge is NOT
possible (it starts model loads) — instead just confirm with py_compile and
visually re-read your diff.

---

## TASK 2 — An LLM API error must not lose the turn

**Edit: agent.py only.**

Problem: if `_call_gemini` raises (Gemini 503 after retries), the exception
escapes `handle_message`, the client gets a 500, and the turn vanishes.

In `handle_message`, wrap ONLY the `_run_loop` call in try/except:

```python
try:
    text_out, new_history, pending = await _run_loop(history, 0, use_tools, time.monotonic(), system_text, tools_used)
except asyncio.CancelledError:
    raise
except Exception as exc:
    text_out = "The AI service hiccuped mid-task (" + str(exc)[:120] + "). Whatever tools already ran did run — ask me again and I'll pick it up."
    new_history, pending = history, None
text_out = clean_text(text_out)
```

(The `clean_text` line already exists — don't duplicate it.) Keep everything
after it unchanged: history is persisted, the reply is recorded, so a blip
degrades into an apology instead of a crash.

**Verify:** py_compile.

---

## TASK 3 — Stop swallowing replies to confirm questions

**Edit: agent.py only.**

Problem: when `_pending` is set, `handle_message` treats ANY non-affirmative
reply as "no" and discards the message — so "wait, which file?" cancels the
action and the question is never answered.

Add next to `_AFFIRMATIVE`/`_NEGATIVE` (they already exist):

```python
def is_negative(text: str) -> bool:
    return bool(_NEGATIVE.match((text or "").strip()))
```

In the `if _pending is not None:` block of `handle_message`, change the logic to
three cases:

1. `is_affirmative(text)` → exactly what the current code does (run the action /
   build the tool). Unchanged.
2. `is_negative(text)` → exactly what the current code does for the non-yes
   branch ("Okay, skipped that..."). Unchanged.
3. Anything else → the pending action is cancelled, but the message must be
   PROCESSED, not swallowed. Do it by falling through to the normal flow with
   one extra context message. Concretely: do NOT return inside the pending
   block for this case. Instead build a note and let execution continue into
   the normal path below:

```python
else:
    # Not a clear yes/no — cancel the pending action but answer the message.
    cancelled_note = ("(You had asked: \"" + (pend.get("desc") or pend.get("capability", "")) +
                      "\" — Aadi replied with something other than yes/no, so that action was NOT run. "
                      "Respond to what he actually said; re-propose the action with changed details if that's what he wants.)")
```

Then, in the normal flow right where `offer_ctx` is appended to `history`, also
append the note when it exists:

```python
if cancelled_note:
    history.append({"role": "assistant", "content": cancelled_note})
```

Initialize `cancelled_note = None` before the pending block. Make sure
`_record("user", ...)` still happens exactly once per message (it's already at
the top — leave it).

**Verify:** py_compile. Then re-read the three paths and confirm: yes → runs,
no → skips, other → normal LLM turn with the note in context and `_pending`
cleared.

---

## TASK 4 — Conversation survives a restart

**Edit: agent.py only.**

`_history` and `_transcript` are in-memory; every bridge restart wipes the
conversation. Persist both to one file.

Add near the state section:

```python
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
```

(`import os` at the top of agent.py — it isn't imported there yet.)

Call `_save_state()` in exactly three places: at the end of `handle_message`'s
successful path (right before the `return`), inside `clear_history` (after
clearing), and after the pending-answer branch's `_record` call. History
entries are plain dicts (tool_calls included) and JSON-serialize fine.

**Verify:** py_compile, then a throwaway script:
`.venv\Scripts\python.exe -c "import json; json.dump({'history':[],'transcript':[]}, open('atlas_history.json','w'))"`
— then delete that test file so the real app starts clean.

---

## TASK 5 — Reminders that survive restarts and understand clock times

**Edit: bridge.py and agent.py.**

Part A — persistence. In bridge.py, next to `_reminders = []`, add:

```python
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
```

Call `_save_reminders()` (while holding `_reminders_lock`) everywhere
`_reminders` is mutated: in `_reminder_worker` after due ones are removed, and
in the `reminder_ops` set/cancel branches.

Part B — absolute times. In the `reminder_ops` "set" branch, accept a new
optional string field `at`:
- If `data.get("at")` is given, parse it: try `datetime.fromisoformat(at)`
  first; if that fails, try `datetime.strptime(at, "%H:%M")` and combine with
  today's date, adding one day if that time already passed. Compute
  `delay = (target - datetime.now()).total_seconds()`. Reject with an error if
  it parses to the past (beyond the add-one-day rule) or fails to parse
  (message: tell the model to pass ISO `YYYY-MM-DDTHH:MM` or 24h `HH:MM`).
- Otherwise keep the existing minutes/seconds path unchanged.
(`from datetime import datetime` — bridge.py currently imports datetime only
inside a function; add a top-level import.)

Part C — tool spec. In agent.py's `TOOLS`, update the `reminder_ops`
description and properties: add `"at": _S` to the properties and extend the
description with: `set takes minutes/seconds for relative delays OR at (ISO
datetime or 24h HH:MM) for clock times like 'tomorrow at 9am' — compute the
date yourself when Aadi speaks relatively. Reminders survive restarts.`

**Verify:** py_compile both files. Throwaway script to test only the parsing
logic if you extracted it into a helper function (recommended: a pure
`_parse_reminder_at(at: str) -> float` returning delay seconds, testable
without importing bridge).

---

## TASK 6 — The agent can finally recall what it knows about Aadi

**Edit: agent.py only.**

Problem: `extract_facts` saves facts to `atlas_memory.json`, but the chat agent
never reads them — it stores memories it can't recall.

agent.py already imports `load_memory` from proactive. Add:

```python
def _facts_block() -> str:
    try:
        facts = load_memory().get("facts", [])
    except Exception:
        return ""
    today = date.today().isoformat()
    live = [f["text"] for f in facts if not f.get("expires") or f["expires"] >= today]
    if not live:
        return ""
    live = live[-30:]  # cap the token cost — newest 30 facts only
    return "THINGS YOU KNOW ABOUT AADI (from past conversations — use them naturally, never recite this list):\n" + "\n".join("- " + t for t in live)
```

In `handle_message`, where `prefs_block` is fetched and `system_text` is built,
append the facts block the same way prefs are appended:

```python
facts_block = _facts_block() if use_tools else ""
system_text = build_system_prompt(prefs_block)
if facts_block:
    system_text += "\n\n" + facts_block
```

Do NOT add a new LLM call. This only adds text to the existing call, capped at
30 one-line facts.

**Verify:** py_compile, plus throwaway script:
`.venv\Scripts\python.exe -c "import agent; print(agent._facts_block()[:500])"`
— it must print the facts block (agent imports proactive which reads the real
memory file; that's fine and read-only).

---

## TASK 7 — Widen the destructive-command net

**Edit: agent.py only.**

In `destructive_description`, the `run_shell` regex misses many destructive
commands. Replace the current pattern with:

```python
if re.search(r"\b(del|erase|rmdir|rd|remove-item|rm|format|diskpart|taskkill|shutdown|reg\s+(add|delete)|move-item|clear-content|set-content|remove-itemproperty|cipher\s+/w|git\s+reset\s+--hard|git\s+clean|rmdir\s+/s)\b", cmd):
```

Also add one more case to the function — `manage_windows` close is fine, but
`browser_control` running arbitrary JS is not destructive; skip it. Just the
regex change.

**Verify:** py_compile, plus throwaway script asserting a few cases:

```python
from agent import destructive_description as d
assert d("run_shell", {"command": "taskkill /f /im chrome.exe"})
assert d("run_shell", {"command": "git reset --hard HEAD~1"})
assert not d("run_shell", {"command": "dir C:\\Users"})
assert not d("run_shell", {"command": "git status"})
print("ok")
```

---

## TASK 8 — search_web must not die when DuckDuckGo rate-limits

**Edit: bridge.py only.**

In the `search_web` branch of `_dispatch_action_inner`: when DDGS raises OR
returns no results, instead of returning the error immediately, fall back to
scraping Bing (requests + BeautifulSoup are already imported):

```python
def _bing_fallback(query):
    resp = requests.get("https://www.bing.com/search",
                        params={"q": query}, timeout=10,
                        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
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
```

Structure the branch as: try DDGS (existing code); if it produced results,
return them; otherwise (exception or empty) try `_bing_fallback` inside its own
try/except via `await asyncio.to_thread(...)`; if that also yields nothing,
return the existing error. Guard the fallback with `if HAS_BS4:`.

**Verify:** py_compile, plus throwaway script that calls `_bing_fallback("f1 news")`
directly (copy the function into the script rather than importing bridge) and
prints the results — confirm at least one RESULT line.

---

## TASK 9 — Weather for wherever Aadi actually is

**Edit: bridge.py and agent.py.**

bridge.py `get_weather` branch: accept optional `data.get("location")`. If
empty → exact current behavior (Lancaster coords, unchanged). If given →
geocode via Open-Meteo's free geocoding API (no key, same provider already
used):

```
https://geocoding-api.open-meteo.com/v1/search?name=<location>&count=1
```

Take `results[0]`'s `latitude`/`longitude`/`name`, then call the same forecast
URL pattern with those coords and report `"<name>: <temp>°F right now."`. If
geocoding returns no results, return an error naming the location.

agent.py: update the `get_weather` tool spec — add
`{"location": _S}` to properties and append to the description: `Pass location
ONLY when Aadi asks about somewhere other than home (e.g. while traveling);
omit it for home weather.`

**Verify:** py_compile both, plus a throwaway script hitting the geocoding URL
for "Ahmedabad" with requests and printing lat/lon.

---

## TASK 10 — Real email: search, read bodies, reply

**Edit: bridge.py and agent.py.**

Add THREE new actions to bridge.py (near the existing `read_emails` branch) and
three matching tools in agent.py's `TOOLS`. All use the same
`imaplib.IMAP4_SSL("imap.gmail.com")` + `EMAIL_ADDRESS`/`EMAIL_PASSWORD` login
pattern as `read_emails`. Wrap each connection in try/finally logout. Run each
under `await asyncio.to_thread(...)` — IMAP is blocking.

1. **`search_emails`** — params: `query` (required), `count` (int, default 5,
   max 10), `unread_only` (bool). Select `INBOX` readonly. Build an IMAP OR
   search over FROM/SUBJECT/BODY:
   `(OR (OR FROM "q" SUBJECT "q") BODY "q")`, plus `UNSEEN` when unread_only.
   For the newest `count` matches, output one line each:
   `[uid] <date> | From: <from> | <subject>`. Get the uid via `mail.uid('search', ...)`
   and fetch headers only (`BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)]`).
2. **`read_email`** — params: `uid` (required, the id search_emails printed).
   Fetch the full message by uid, walk `msg.walk()` for the first `text/plain`
   part (fallback: strip tags from `text/html` with BeautifulSoup if HAS_BS4),
   decode with `part.get_payload(decode=True).decode(errors="replace")`, output
   `From/Subject/Date` header lines then the body truncated to 4000 chars.
3. **`reply_email`** — params: `uid` (required), `body` (required). Fetch the
   original's `Message-ID`, `Subject`, `Reply-To`/`From`. Send via the existing
   SMTP pattern (copy from `send_email`): `To` = original Reply-To or From,
   `Subject` = original subject prefixed with `Re: ` unless already prefixed,
   headers `In-Reply-To` and `References` = original Message-ID. Same guard as
   send_email: refuse an empty body with a MISSING_EMAIL_DETAILS-style error
   telling the model to ask Aadi for the reply text first — never invent it.

agent.py tool specs:

```python
_fn("search_emails", "Search the Gmail inbox by sender, subject, or body text. Returns matching emails with [uid] ids for read_email/reply_email.", {"query": _S, "count": _I, "unread_only": _B}, ["query"]),
_fn("read_email", "Read the full body of one email by the [uid] from search_emails.", {"uid": _S}, ["uid"]),
_fn("reply_email", "Reply to an email by [uid]. Needs the reply text from Aadi — never invent it.", {"uid": _S, "body": _S}, ["uid", "body"]),
```

Also update the existing `read_emails` description to mention: `For finding a
specific email use search_emails instead.`

Note: `search_emails` and `read_email` are in tool_plugins.py's `_RESERVED`
set — that's fine, that set only stops PLUGINS from shadowing these names.
Don't edit tool_plugins.py.

**Verify:** py_compile both files. Then a throwaway script that logs in with
the env credentials (load them the same way bridge does via
`env_config.load_dotenv`), runs the search for a common word like "the" with
count 2, prints the lines, and reads one uid. If credentials are missing in the
environment, skip the live test and state so in the commit message.

---

## TASK 11 — Launch any installed app by name (kill the alias-map hacks)

**Edit: bridge.py only.**

Build an app index at startup and use it in `open_app`.

Part A — the index. Add near the top-level of bridge.py:

```python
_app_index: dict = {}   # lowercase display name -> {"kind": "lnk"|"appid", "target": str}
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
                    idx.setdefault(os.path.splitext(f)[0].lower(), {"kind": "lnk", "target": os.path.join(dirpath, f)})
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-StartApps | ForEach-Object { $_.Name + '|' + $_.AppID }"],
            capture_output=True, text=True, timeout=30)
        for line in (out.stdout or "").splitlines():
            name, _, appid = line.partition("|")
            if name and appid:
                idx.setdefault(name.strip().lower(), {"kind": "appid", "target": appid.strip()})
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
```

Part B — use it in `open_app`. After the existing alias-map lookup fails
(`matched is None` and no fuzzy alias hit), and REPLACING the entire
`Special case: Claude` block (delete it — the index finds Claude's Start Menu
shortcut like any other app), insert:

```python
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
```

Keep everything after it (Desktop/Downloads scan, deep search) as the final
fallback, unchanged. Also delete the hardcoded
`"claude": r"C:\Program Files\WindowsApps\Claude_1.3109..."` entry from the
alias map — it's version-pinned and already stale.

**Verify:** py_compile, plus a throwaway script that copies `_build_app_index`'s
Start-Menu walk (not importing bridge), builds the dict, and prints
`len(idx)` and whether "claude" (substring) is present. Expect dozens of
entries.

---

## TASK 12 — Long downloads stop freezing every channel

**Edit: bridge.py and agent.py.**

Problem: `download_clip` blocks the agent lock for minutes; desktop, Telegram,
voice all freeze. Convert it to a background job with completion notification.
NO new LLM calls — the notification is plain text pushed through the existing
proactive queue and a toast.

Part A — bridge.py job registry (near `_proactive_queue`):

```python
_jobs: dict = {}  # id -> {"desc": str, "status": "running"|"done"|"failed", "result": str, "started": float}

def _finish_job(job_id, status, result_text):
    _jobs[job_id]["status"] = status
    _jobs[job_id]["result"] = result_text[:500]
    note = ("Done: " if status == "done" else "FAILED: ") + _jobs[job_id]["desc"] + " — " + result_text[:200]
    _proactive_queue.append(note)
    del _proactive_queue[:-20]
    if HAS_TOAST:
        try:
            ToastNotifier().show_toast("Atlas", note[:250], duration=10, threaded=True)
        except Exception:
            pass
```

Part B — make `download_clip` background. Replace its branch body with:

```python
elif action == "download_clip":
    import editing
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
```

Part C — a `check_jobs` action in bridge.py:

```python
elif action == "check_jobs":
    if not _jobs:
        return {"status": "success", "output": "No background jobs."}
    lines = []
    for jid, j in list(_jobs.items())[-10:]:
        age = int(time.time() - j["started"])
        lines.append(f"[{jid}] {j['status']} ({age}s): {j['desc']}" + (f" -> {j['result']}" if j["result"] else ""))
    return {"status": "success", "output": "\n".join(lines)}
```

Part D — agent.py: add the tool spec
`_fn("check_jobs", "List background jobs (like clip downloads) and whether they finished.")`
and append to `download_clip`'s description: `Runs in the background — after
calling it, tell Aadi the download started; never say it finished. Check
check_jobs if he asks whether it's done.`

Note: the desktop app already drains `_proactive_queue` via
`/api/proactive/poll` every ~15s, so the completion note surfaces there
automatically; the toast covers the case where the app is closed.

**Verify:** py_compile both files. Re-read the async flow: `_run_download` must
be created with `create_task` (not awaited), and `_finish_job` is sync and only
touches dicts/lists — safe from the event loop.

---

## TASK 13 — Browser automation in Aadi's REAL Chrome (logins work)

**Edit: bridge.py only.**

Problem: Playwright launches a fresh Chromium with no cookies — every
logged-in site fails. Attach to Aadi's real Chrome over CDP instead.

Replace `_ensure_browser` inside the `browser_control` branch with:

```python
async def _ensure_browser():
    global _pw_instance, _pw_browser, _pw_page
    if _pw_browser is None or not _pw_browser.is_connected():
        if _pw_instance is None:
            _pw_instance = await async_playwright().start()
        try:
            _pw_browser = await _pw_instance.chromium.connect_over_cdp("http://127.0.0.1:9222")
        except Exception:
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
                            break
                        except Exception:
                            pass
            if _pw_browser is None or not _pw_browser.is_connected():
                # Chrome is running without the debug port (or isn't installed) —
                # fall back to a fresh Chromium so automation still works, just logged out.
                try:
                    _pw_browser = await _pw_instance.chromium.launch(headless=False, channel="chrome")
                except Exception:
                    _pw_browser = await _pw_instance.chromium.launch(headless=False)
    if _pw_page is None or _pw_page.is_closed():
        ctxs = _pw_browser.contexts
        if ctxs and ctxs[0].pages:
            _pw_page = ctxs[0].pages[-1]      # reuse the real profile's window
        elif ctxs:
            _pw_page = await ctxs[0].new_page()
        else:
            _pw_page = await _pw_browser.new_page()
    return _pw_page
```

Also update the `close` operation: if the browser was CDP-attached
(`_pw_browser.is_connected()` and it came from connect_over_cdp), do NOT call
`_pw_browser.close()` on Aadi's real Chrome — just close `_pw_page` if Atlas
opened it, then null out the globals. Simplest safe rule: track a module-level
`_pw_attached = False`, set True on successful `connect_over_cdp`, and in
`close` skip `_pw_browser.close()` when `_pw_attached` is True.

**Verify:** py_compile. This one genuinely needs a live test — leave a note in
the commit message that Aadi should test with: close Chrome fully, ask Atlas to
"open youtube in the browser and tell me what's on the page", confirm it opens
in his real logged-in Chrome.

---

## FINAL STEP

After all 13 commits: run `python -m py_compile bridge.py agent.py proactive.py`
one last time, then `git log --oneline -13` and confirm 13 commits. Tell Aadi
to restart Atlas via `launch_atlas.ps1` (kill Atlas.exe and the python children
first) to pick everything up.
