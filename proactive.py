"""
Atlas's proactive brain: memory (atlas_memory.json), fact extraction, the
heartbeat loop, and the morning briefing. See personality.py for tone and
humanize.py for how messages actually get sent.
"""
import asyncio
import email as email_lib
import imaplib
import json
import os
import re
import time
import uuid
from datetime import date, datetime, timedelta

import requests

from env_config import load_dotenv
from personality import PERSONALITY
from humanize import send_human

load_dotenv()

# ── Config ──────────────────────────────────────────────────────────────────
HEARTBEAT_MINUTES = 180
QUIET_HOURS_START = 22            # 10 PM
QUIET_HOURS_END = 8               # 8 AM
ACTIVE_CONVO_WINDOW_MINUTES = 10
MIN_GAP_BETWEEN_PROACTIVE_HOURS = 2
MAX_PROACTIVE_PER_DAY = 4          # morning briefing does NOT count toward this
BRIEFING_HOUR = 8
BRIEFING_MINUTE = 30
FOLLOWUP_MAX_MENTIONS = 2          # never nag about the same open loop more than twice
LANCASTER_LAT = 40.04
LANCASTER_LON = -76.31
BRAIN_LOOKAHEAD_DAYS = 3           # only wake the AI brain if something is happening within 3 days
MIN_EXTRACT_LENGTH = 25            # skip fact extraction on tiny messages like "lol"

# extract_facts fires a full LLM call on EVERY message this long, but almost all
# chatter/commands ("open spotify", "what's the weather") hold nothing worth
# remembering. Only spend the call when the message plausibly mentions a plan,
# date, event, or stated preference — the only things extract_facts saves.
# ponytail: keyword gate, a rare casual preference ("I love the A350") slips
# through unremembered; widen the pattern if that turns out to matter.
_MEMORABLE = re.compile(
    r"\b(remember|remind|don'?t forget|note that|"
    r"flight|fly(ing)?|trip|travel|vacation|visit|airport|hotel|book(ed|ing)?|"
    r"appointment|meeting|interview|deadline|due|exam|test|event|party|reservation|"
    r"tomorrow|tonight|today|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"favorite|favourite|prefer|i love|i like|i hate|i always|i usually|i'?m going|i will|i plan|"
    r"next week|next month|at \d|on the \d|\d\s?(am|pm)|\d/\d)\b",
    re.IGNORECASE,
)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
# Cheapest Flash-class model the project's key already uses (telegram_relay.py
# and bridge.py both lead their fallback chains with this one).
CHEAP_MODEL = "gemini-3.1-flash-lite"

BRIDGE_URL = os.getenv("BRIDGE_URL", "http://127.0.0.1:5000/api/execute").strip()
# Base (…:5000) for the non-/api/execute endpoints (proactive desktop routing).
BRIDGE_API_BASE = BRIDGE_URL.rsplit("/api/", 1)[0] if "/api/" in BRIDGE_URL else BRIDGE_URL


def _desktop_is_open() -> bool:
    """True if the desktop app has polled the bridge recently. Blocking — call
    via asyncio.to_thread from async code."""
    try:
        r = requests.get(f"{BRIDGE_API_BASE}/api/proactive/presence", timeout=3)
        return bool(r.json().get("open"))
    except Exception:
        return False


async def deliver_proactive(chat_id, message: str) -> None:
    """Route a proactive check-in to the desktop if the app is open, else
    Telegram (Aadi's choice — one place, based on app state, never both). Any
    desktop-delivery hiccup falls back to Telegram so a check-in is never lost."""
    if await asyncio.to_thread(_desktop_is_open):
        try:
            await asyncio.to_thread(
                lambda: requests.post(
                    f"{BRIDGE_API_BASE}/api/proactive/enqueue",
                    json={"text": message}, timeout=5,
                )
            )
            print("[heartbeat] delivered check-in to desktop")
            return
        except Exception as exc:
            print(f"[heartbeat] desktop enqueue failed, using Telegram: {exc}")
    await send_human(chat_id, message)
# Same Gmail app-password account bridge.py's send_email/read_emails already
# use — no separate Google API/OAuth needed for the "important email" signal.
EMAIL_ADDRESS = os.getenv("EMAIL_ADDRESS") or os.getenv("ATLAS_EMAIL", "")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD") or os.getenv("ATLAS_PASSWORD", "")

MEMORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "atlas_memory.json")

# Last few plain-text turns, kept only for the brain/briefing's "context"
# section. Not persisted — it's conversational color, not a remembered fact.
_recent_conversation: list[dict] = []


def _gemini_url(model: str) -> str:
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"


def _call_cheap_gemini(prompt_text: str, max_tokens: int = 512) -> str:
    """One-shot Gemini call for background judgment tasks — same request shape
    telegram_relay.py already uses, minus the tool loop and big model."""
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": max_tokens},
    }
    for attempt in range(2):
        try:
            resp = requests.post(
                _gemini_url(CHEAP_MODEL), json=payload,
                headers={"Content-Type": "application/json"}, timeout=30,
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


def _format_messages(msgs: list[dict]) -> str:
    return "\n".join(f"{m.get('role', 'Aadi')}: {m.get('text', '')}" for m in msgs)


# ── Memory ──────────────────────────────────────────────────────────────────
def _fresh_memory() -> dict:
    now = datetime.now().isoformat()
    return {
        "telegram_chat_id": None,
        "last_user_message_time": None,
        "last_briefing_date": None,
        "last_brain_call_time": None,
        "facts": [{
            "id": "seed0001",
            "text": "Aadi is on vacation until the end of August 2026",
            "category": "event",
            "expires": "2026-09-01",
            "created": now,
            "times_mentioned": 0,
        }],
        "proactive_log": [],
    }


def load_memory() -> dict:
    try:
        with open(MEMORY_PATH, "r", encoding="utf-8") as f:
            mem = json.load(f)
        if not isinstance(mem, dict) or "facts" not in mem or "proactive_log" not in mem:
            raise ValueError("unexpected atlas_memory.json structure")
        return mem
    except (FileNotFoundError, json.JSONDecodeError, ValueError):
        mem = _fresh_memory()
        save_memory(mem)
        return mem


def save_memory(mem: dict) -> None:
    with open(MEMORY_PATH, "w", encoding="utf-8") as f:
        json.dump(mem, f, indent=2)


def record_user_activity(chat_id) -> None:
    mem = load_memory()
    mem["last_user_message_time"] = datetime.now().isoformat()
    if mem.get("telegram_chat_id") is None:
        mem["telegram_chat_id"] = chat_id
    save_memory(mem)


# ── Fact extraction ───────────────────────────────────────────────────────
def extract_facts(recent_messages: list[dict]) -> None:
    """Runs after Atlas replies. recent_messages: last 4 turns as
    [{"role": "Aadi"|"Atlas", "text": ...}, ...], oldest first."""
    global _recent_conversation
    try:
        if not recent_messages:
            return
        _recent_conversation = list(recent_messages[-4:])

        aadi_msgs = [m for m in recent_messages if m.get("role") == "Aadi"]
        if not aadi_msgs or len(aadi_msgs[-1].get("text", "")) < MIN_EXTRACT_LENGTH:
            return
        # Skip the LLM call entirely unless the message looks like it holds
        # something durable — saves a full Gemini call on ordinary chatter/commands.
        if not _MEMORABLE.search(aadi_msgs[-1].get("text", "")):
            return

        mem = load_memory()
        existing_facts = mem.get("facts", [])
        existing_facts_json = json.dumps(
            [{"text": f["text"], "category": f["category"]} for f in existing_facts],
            ensure_ascii=False,
        )
        convo_text = _format_messages(recent_messages[-4:])
        now_str = datetime.now().isoformat()

        prompt = (
            "You are the memory system for a personal AI assistant named Atlas. Read the recent conversation below and extract any NEW facts worth remembering so Atlas can be proactively helpful later.\n\n"
            "Worth remembering: flights, travel plans, appointments, events, deadlines, things the user said he WILL do or PLANS to do (category \"open_loop\"), and stable preferences he reveals (favorite airline, favorite plane, etc — category \"preference\").\n"
            "NOT worth remembering: small talk, questions, opinions on news, jokes, anything already in the existing facts list below.\n\n"
            f"Existing facts (do not repeat these):\n{existing_facts_json}\n\n"
            f"Recent conversation:\n{convo_text}\n\n"
            f"Today's date and time: {now_str}\n\n"
            "For each fact, set \"expires\" to the date after which the fact is useless (the day AFTER a flight or event — leaving one day after an event lets Atlas ask how it went). For open_loops, expire about 7 days out. For preferences, use null.\n\n"
            "Respond with ONLY valid JSON, no other text, no markdown, no code fences:\n"
            "{\"new_facts\": [{\"text\": \"...\", \"category\": \"travel|event|deadline|open_loop|preference|other\", \"expires\": \"YYYY-MM-DD or null\"}]}\n\n"
            "If nothing new is worth remembering, respond exactly: {\"new_facts\": []}"
        )

        raw = _call_cheap_gemini(prompt)
        cleaned = raw.replace("```json", "").replace("```", "").strip()
        try:
            parsed = json.loads(cleaned) if cleaned else {"new_facts": []}
        except json.JSONDecodeError:
            print(f"[extract_facts] failed to parse response: {cleaned[:200]}")
            return

        new_facts = parsed.get("new_facts") or []
        if not new_facts:
            return

        existing_texts = {f["text"] for f in existing_facts}
        changed = False
        for nf in new_facts:
            text = (nf.get("text") or "").strip()
            if not text or text in existing_texts:
                continue
            existing_facts.append({
                "id": uuid.uuid4().hex[:8],
                "text": text,
                "category": nf.get("category", "other"),
                "expires": nf.get("expires"),
                "created": datetime.now().isoformat(),
                "times_mentioned": 0,
            })
            existing_texts.add(text)
            changed = True

        if changed:
            mem["facts"] = existing_facts
            save_memory(mem)
    except Exception as exc:
        print(f"[extract_facts] error (reply already sent, ignoring): {exc}")


# ── Proactive brain ─────────────────────────────────────────────────────────
def decide_proactive(mem: dict, sports: str | None = None, important_email: str | None = None) -> dict:
    try:
        now = datetime.now()
        facts_json = json.dumps(mem.get("facts", []), ensure_ascii=False)
        log_json = json.dumps(mem.get("proactive_log", [])[-20:], ensure_ascii=False)
        convo_text = _format_messages(_recent_conversation) if _recent_conversation else "(no recent conversation)"

        prompt = PERSONALITY + "\n\n" + (
            "You just woke up on a scheduled self-check — Aadi did NOT message you. Decide whether there is something genuinely relevant to say right now, the way a great human assistant would. Most checks should end in silence.\n\n"
            f"Current date and time: {now.isoformat()}\n\n"
            "Facts you remember (each shows times_mentioned — how often you've already brought it up):\n"
            f"{facts_json}\n\n"
            "Sports/interest check for this tick (Real Madrid, Man United, Al Nassr, Portugal, F1/Verstappen) — only reflects something that actually happened, e.g. a match result:\n"
            f"{sports or 'nothing notable right now'}\n\n"
            "Important unread email check for this tick (unread inbox mail — use judgment on what's genuinely important):\n"
            f"{important_email or 'none'}\n\n"
            "Proactive messages you have ALREADY sent recently — never repeat these or send anything with a similar meaning:\n"
            f"{log_json}\n\n"
            "The last few messages of your most recent conversation, for context:\n"
            f"{convo_text}\n\n"
            "Rules for deciding — you may ONLY speak about one of these, nothing else:\n"
            "1. A fact Aadi actually told you (the facts list above): an event/flight coming up, a deadline near, or a follow-up on something he said he'd do. If an event happened in the last day, asking how it went is great (\"How was the flight?\"). Never bring up an open_loop fact that already has times_mentioned >= 2 — two reminders max, then let it go.\n"
            "2. A real result in the sports/interest check above — e.g. his team won or lost, or an F1 race happened. If it says nothing notable, that is NOT a reason to speak.\n"
            "3. A genuinely important unread email above that needs his attention. Routine/promotional mail is not a reason to speak.\n\n"
            "- No small talk, ever. Never say \"how are you\", \"just checking in\", ask an unprompted casual question to learn about him, or manufacture a reason to say hi. If none of the three categories above has something real, choose SILENT.\n"
            "- Offering to do something is ideal: \"Want me to check the weather in Ahmedabad before your flight tomorrow?\"\n"
            "- If you speak: short, casual, ONE idea only, no greeting filler.\n\n"
            "Respond with ONLY valid JSON, no other text, no markdown, no code fences. Either:\n"
            "{\"decision\": \"SILENT\"}\n"
            "or:\n"
            "{\"decision\": \"SPEAK\", \"message\": \"the exact message to send\", \"reason\": \"one short line why now\", \"related_fact_ids\": [\"id1\"]}"
        )

        raw = _call_cheap_gemini(prompt)
        cleaned = raw.replace("```json", "").replace("```", "").strip()
        try:
            parsed = json.loads(cleaned) if cleaned else {"decision": "SILENT"}
        except json.JSONDecodeError:
            print(f"[decide_proactive] failed to parse response: {cleaned[:200]}")
            return {"decision": "SILENT"}

        if parsed.get("decision") != "SPEAK" or not parsed.get("message"):
            return {"decision": "SILENT"}
        return parsed
    except Exception as exc:
        print(f"[decide_proactive] error: {exc}")
        return {"decision": "SILENT"}


# ── Morning briefing ─────────────────────────────────────────────────────────
def _gather_weather():
    try:
        url = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={LANCASTER_LAT}&longitude={LANCASTER_LON}"
            "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
            "&temperature_unit=fahrenheit&timezone=auto&forecast_days=1"
        )
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        daily = resp.json().get("daily", {})
        high = (daily.get("temperature_2m_max") or [None])[0]
        low = (daily.get("temperature_2m_min") or [None])[0]
        precip = (daily.get("precipitation_probability_max") or [None])[0]
        if high is None or low is None:
            return None
        return f"high {round(high)}°F, low {round(low)}°F, {precip if precip is not None else 0}% chance of rain"
    except Exception as exc:
        print(f"[briefing] weather fetch failed: {exc}")
        return None


def _gather_sports():
    try:
        today_str = date.today().strftime("%A, %B %d, %Y")
        query = "Formula 1 grand prix this weekend schedule Real Madrid Manchester United Al Nassr Portugal match today tomorrow"
        resp = requests.post(BRIDGE_URL, json={"action": "search_web", "data": {"query": query}}, timeout=30)
        result = resp.json()
        raw = result.get("output") or ""
        if not raw or "No search results" in raw:
            return None

        prompt = (
            f"Today is {today_str}. Two quick questions: (1) Is there a Formula 1 grand prix this weekend, and if so what's the schedule? "
            "(2) Are Real Madrid, Manchester United, Al Nassr, or Portugal playing today or tomorrow? Answer in 2 short lines maximum. "
            "If the answer to both is no, reply exactly: NONE.\n\n"
            f"Web search results:\n{raw[:2000]}"
        )
        answer = _call_cheap_gemini(prompt, max_tokens=150).strip()
        if not answer or answer.upper() == "NONE":
            return None
        return answer
    except Exception as exc:
        print(f"[briefing] sports fetch failed: {exc}")
        return None


def _gather_important_email():
    """Unread mail via the same IMAP app-password account bridge.py's
    send_email/read_emails use (no separate Google API/OAuth). Note: plain IMAP
    has no equivalent of Gmail's web Promotions/Social tabs — those are just
    labels Gmail's own UI applies within INBOX, not separate IMAP folders — so
    this is unread INBOX mail generally, not filtered to "Primary" specifically.
    Returns None (not an empty string) when there's nothing or it's not
    configured, so callers can tell "no signal" apart from "checked, nothing"."""
    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        return None
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
        mail.select("INBOX", readonly=True)
        _, data_list = mail.search(None, "UNSEEN")
        ids = data_list[0].split()
        if not ids:
            mail.logout()
            return None
        lines = []
        for m_id in ids[-5:]:
            _, msg_data = mail.fetch(m_id, "(RFC822)")
            for part in msg_data:
                if isinstance(part, tuple):
                    msg = email_lib.message_from_bytes(part[1])
                    lines.append(f"- {msg.get('from', '')}: {msg.get('subject', '(no subject)')}")
                    break
        mail.close()
        mail.logout()
        return "\n".join(lines) if lines else None
    except Exception as exc:
        print(f"[heartbeat] email fetch failed: {exc}")
        return None


def _gather_open_loops(mem: dict):
    loops = [
        f for f in mem.get("facts", [])
        if f.get("category") == "open_loop" and f.get("times_mentioned", 0) < FOLLOWUP_MAX_MENTIONS
    ]
    if not loops:
        return None
    return "; ".join(f["text"] for f in loops)


def compose_briefing(mem: dict) -> str:
    weather = _gather_weather()
    sports = _gather_sports()
    open_loops = _gather_open_loops(mem)
    important_email = _gather_important_email()  # unread inbox mail via IMAP

    date_string = date.today().strftime("%A, %B %d, %Y")
    prompt = PERSONALITY + "\n\n" + (
        f"Write Aadi's short good-morning briefing for {date_string}. Here is the data:\n\n"
        f"Weather in Lancaster, PA today: {weather or 'unavailable'}\n"
        f"Unread important emails: {important_email or 'none'}\n"
        f"Open loops (things Aadi said he'd do): {open_loops or 'none'}\n"
        f"Sports relevant to Aadi today: {sports or 'nothing today'}\n\n"
        "Rules: write it like a friend texting a quick morning rundown — warm, short, under 90 words total. Skip any section with no data completely (don't say \"no events today\"). For emails, just mention who they're from and the gist, never the full text. No headers, no bullet symbols. One emoji maximum. Respond with only the message text."
    )
    return _call_cheap_gemini(prompt, max_tokens=220).strip()


# ── Pattern noticing (Feature 3) ─────────────────────────────────────────────
# Runs at most once per day. Reviews the facts Aadi has told Atlas plus recent
# chat and past offers, and looks for exactly three things: a deadline/event he
# mentioned but never set a reminder for, something he's asked about more than
# once, or a commitment he made ("I'll call them tomorrow") with no follow-up.
# It OFFERS to help (never acts), never repeats an offer, counts toward the
# daily cap, and respects quiet hours (it's gated inside the heartbeat). This is
# NOT small talk — every offer is about something Aadi himself brought up.
def detect_patterns(mem: dict) -> dict:
    try:
        facts = mem.get("facts", [])
        if not facts and not _recent_conversation:
            return {"decision": "SILENT"}

        now = datetime.now()
        facts_json = json.dumps(facts, ensure_ascii=False)
        # Everything we've offered before, so the model never re-offers the same
        # thing. We key on the stable pattern_key stored on each past offer.
        log = mem.get("proactive_log", [])
        prior_keys = [e.get("pattern_key") for e in log if e.get("pattern_key")]
        recent_offers = json.dumps(
            [e.get("message", "") for e in log[-20:]], ensure_ascii=False)
        convo_text = _format_messages(_recent_conversation) if _recent_conversation else "(no recent conversation)"

        prompt = PERSONALITY + "\n\n" + (
            "You are doing a once-a-day review of what Aadi has told you, to catch things slipping through the cracks. "
            "You are NOT making small talk. Only flag one of these THREE kinds of things, and only if it's genuinely actionable:\n"
            "1. A deadline, appointment, or event Aadi mentioned but likely never set a reminder for.\n"
            "2. Something Aadi has asked about more than once (a recurring worry or question).\n"
            "3. A commitment Aadi said he'd do ('I'll call them tomorrow', 'I need to book that') with no sign of follow-up.\n\n"
            f"Current date and time: {now.isoformat()}\n\n"
            f"Facts you remember about Aadi:\n{facts_json}\n\n"
            f"Things you've already offered before — NEVER offer any of these again or anything similar:\n{recent_offers}\n\n"
            f"Recent conversation for context:\n{convo_text}\n\n"
            "Rules:\n"
            "- OFFER to help, never assume. Example: 'hey you mentioned that visa appointment twice but I don't think you set a reminder — want me to set one?'\n"
            "- Pick the single most useful one. If nothing clearly fits the three categories, choose SILENT. Silence is the right answer most days.\n"
            "- Never invent a reason to reach out. No greetings, no 'how are you', no generic check-ins.\n"
            "- Keep it short and casual, one idea only.\n\n"
            "Respond with ONLY valid JSON, no markdown. Either:\n"
            "{\"decision\": \"SILENT\"}\n"
            "or:\n"
            "{\"decision\": \"OFFER\", \"message\": \"the exact message to send\", \"reason\": \"one short line\", \"pattern_key\": \"a-short-stable-slug-for-this-thing\", \"related_fact_ids\": [\"id1\"]}"
        )

        raw = _call_cheap_gemini(prompt, max_tokens=300)
        cleaned = raw.replace("```json", "").replace("```", "").strip()
        try:
            parsed = json.loads(cleaned) if cleaned else {"decision": "SILENT"}
        except json.JSONDecodeError:
            print(f"[detect_patterns] parse fail: {cleaned[:200]}")
            return {"decision": "SILENT"}

        if parsed.get("decision") != "OFFER" or not parsed.get("message"):
            return {"decision": "SILENT"}
        # Belt-and-suspenders: skip if we've already used this pattern_key.
        if parsed.get("pattern_key") and parsed["pattern_key"] in prior_keys:
            return {"decision": "SILENT"}
        return parsed
    except Exception as exc:
        print(f"[detect_patterns] error: {exc}")
        return {"decision": "SILENT"}


# ── Heartbeat loop ───────────────────────────────────────────────────────────
async def heartbeat_loop():
    while True:
        await asyncio.sleep(HEARTBEAT_MINUTES * 60)
        try:
            await _heartbeat_tick()
        except Exception as exc:
            print(f"[heartbeat] error: {exc}")


async def _heartbeat_tick():
    mem = load_memory()
    now = datetime.now()
    today_str = now.date().isoformat()

    # 2. Purge expired facts
    before = len(mem.get("facts", []))
    mem["facts"] = [f for f in mem.get("facts", []) if not f.get("expires") or f["expires"] >= today_str]
    if len(mem["facts"]) != before:
        save_memory(mem)

    # 3. Do we know where to send yet?
    chat_id = mem.get("telegram_chat_id")
    if chat_id is None:
        print("[heartbeat] skipped: no chat_id known yet")
        return

    # 4. Never interrupt an active conversation
    last_user_time = mem.get("last_user_message_time")
    if last_user_time:
        elapsed_min = (now - datetime.fromisoformat(last_user_time)).total_seconds() / 60
        if elapsed_min < ACTIVE_CONVO_WINDOW_MINUTES:
            print("[heartbeat] skipped: active conversation")
            return

    # 5. Morning briefing
    briefing_start = now.replace(hour=BRIEFING_HOUR, minute=BRIEFING_MINUTE, second=0, microsecond=0)
    noon = now.replace(hour=12, minute=0, second=0, microsecond=0)
    if briefing_start <= now < noon and mem.get("last_briefing_date") != today_str:
        try:
            message = compose_briefing(mem)
            if message:
                await deliver_proactive(chat_id, message)
                mem["last_briefing_date"] = today_str
                save_memory(mem)
                print("[heartbeat] sent briefing")
                return
        except Exception as exc:
            print(f"[heartbeat] briefing failed: {exc}")
            return

    # 6. Quiet hours (window crosses midnight)
    hour = now.hour
    if hour >= QUIET_HOURS_START or hour < QUIET_HOURS_END:
        print("[heartbeat] skipped: quiet hours")
        return

    # 7. Minimum gap between proactive messages
    log = mem.get("proactive_log", [])
    if log:
        last_time = datetime.fromisoformat(log[-1]["time"])
        if (now - last_time).total_seconds() / 3600 < MIN_GAP_BETWEEN_PROACTIVE_HOURS:
            print("[heartbeat] skipped: min gap not met")
            return

    # 8. Daily cap
    today_count = sum(1 for e in log if e.get("time", "")[:10] == today_str)
    if today_count >= MAX_PROACTIVE_PER_DAY:
        print("[heartbeat] skipped: daily cap reached")
        return

    # 8b. Pattern noticing (Feature 3) — at most once per day. Offers help on
    # things Aadi told Atlas (missed reminders, repeated asks, open commitments);
    # never small talk. Counts toward the cap via proactive_log above.
    if mem.get("last_pattern_scan_date") != today_str:
        mem["last_pattern_scan_date"] = today_str
        save_memory(mem)
        offer = detect_patterns(mem)
        if offer.get("decision") == "OFFER" and offer.get("message"):
            await deliver_proactive(chat_id, offer["message"])
            mem = load_memory()
            mem.setdefault("proactive_log", []).append({
                "time": datetime.now().isoformat(),
                "message": offer["message"],
                "reason": "pattern: " + offer.get("reason", ""),
                "pattern_key": offer.get("pattern_key", ""),
                "related_fact_ids": offer.get("related_fact_ids", []),
            })
            # Stash the offer so a "yeah, set it" reply on Telegram has context
            # to act on (telegram_relay.consume_pattern_offer picks this up).
            mem["pending_pattern_offer"] = {"text": offer["message"], "time": datetime.now().isoformat()}
            save_memory(mem)
            print(f"[heartbeat] pattern OFFER: {offer['message']}")
            return

    # 9. Gather live signals — facts, Aadi's teams/F1, important email
    facts = mem.get("facts", [])
    sports = _gather_sports()
    important_email = _gather_important_email()

    # 10. Relevance gate — pure code, no AI call
    lookahead_cutoff = (now.date() + timedelta(days=BRAIN_LOOKAHEAD_DAYS)).isoformat()
    upcoming = any(f.get("expires") and today_str <= f["expires"] <= lookahead_cutoff for f in facts)
    followup_due = any(
        f.get("category") == "open_loop" and f.get("times_mentioned", 0) < FOLLOWUP_MAX_MENTIONS
        for f in facts
    )
    fresh = any(
        f.get("created") and (now - datetime.fromisoformat(f["created"])).total_seconds() < 86400
        for f in facts
    )

    if not (upcoming or followup_due or fresh or sports or important_email):
        print("[heartbeat] skipped: nothing relevant")
        return

    # 11. Wake the brain
    mem["last_brain_call_time"] = now.isoformat()
    save_memory(mem)

    decision = decide_proactive(mem, sports=sports, important_email=important_email)
    if decision.get("decision") == "SPEAK" and decision.get("message"):
        await deliver_proactive(chat_id, decision["message"])
        mem = load_memory()
        mem.setdefault("proactive_log", []).append({
            "time": datetime.now().isoformat(),
            "message": decision["message"],
            "reason": decision.get("reason", ""),
            "related_fact_ids": decision.get("related_fact_ids", []),
        })
        related_ids = set(decision.get("related_fact_ids", []))
        for f in mem.get("facts", []):
            if f["id"] in related_ids:
                f["times_mentioned"] = f.get("times_mentioned", 0) + 1
        save_memory(mem)
        print(f"[heartbeat] SPEAK: {decision['message']}")
    else:
        print("[heartbeat] silent")
