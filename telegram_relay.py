"""
JARVIS Telegram Relay — a thin door into the one shared agent (agent.py,
served by bridge.py). This process holds no conversation, no personality, no
tool list, and makes no LLM calls of its own; it just forwards chat text to
bridge's /api/agent/chat and speaks the reply back on Telegram. The only
things that stay local here are Telegram-specific concerns: the allowlist
(who's allowed to control the laptop remotely), the underscore deterministic
commands (Telegram reserves /commands for its own bot menu), and presentation
(typing indicator, double-texted bubbles via humanize.send_human).
"""
import asyncio
import logging
import os

import requests
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from env_config import load_dotenv
import humanize
from humanize import send_human
from proactive import record_user_activity, heartbeat_loop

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
_API_BASE = BRIDGE_URL.rsplit("/", 1)[0]  # http://127.0.0.1:5000/api
AGENT_CHAT_URL = f"{_API_BASE}/agent/chat"
AGENT_CLEAR_URL = f"{_API_BASE}/agent/clear"
# The agent's own wall-clock budget is 120s, but a single in-flight tool call
# (e.g. a video download) isn't cut off mid-flight — give real headroom.
AGENT_CHAT_TIMEOUT = 300

logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

message_count = 0


def call_bridge(action: str, data: dict, timeout: int = 30) -> str:
    try:
        resp = requests.post(BRIDGE_URL, json={"action": action, "data": data}, timeout=timeout)
        result = resp.json()
        return result.get("output") or result.get("message") or "Done."
    except requests.exceptions.ConnectionError:
        return "Error: Bridge is not running. Start bridge.py first."
    except Exception as exc:
        return f"Bridge error: {str(exc)}"


def call_agent_chat(text: str) -> dict:
    try:
        resp = requests.post(AGENT_CHAT_URL, json={"text": text, "channel": "telegram"}, timeout=AGENT_CHAT_TIMEOUT)
        return resp.json()
    except requests.exceptions.ConnectionError:
        return {"text": "Error: Bridge is not running. Start bridge.py first.", "pending": None}
    except Exception as exc:
        return {"text": f"Bridge error: {exc}", "pending": None}


async def _typing_loop(bot, chat_id, stop_event: asyncio.Event) -> None:
    """Keeps Telegram's native typing indicator alive for the whole wait —
    replaces the old one-shot 'on it, gimme a sec' filler bubble."""
    while not stop_event.is_set():
        try:
            await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=4)
        except asyncio.TimeoutError:
            pass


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

    # Underscore commands — Telegram reserves /commands for its own bot menu
    # (the TEXT & ~COMMAND filter never even delivers them), so _ is the
    # remote-command prefix. Handled directly, no agent round trip.
    stripped = text.strip()
    if stripped.startswith("_"):
        parts = stripped[1:].split(None, 1)
        cmd = (parts[0] if parts else "").lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd == "clear":
            try:
                await asyncio.to_thread(requests.post, AGENT_CLEAR_URL, timeout=10)
            except Exception as exc:
                logger.warning(f"agent clear failed: {exc}")
            await update.message.reply_text("Context cleared — the shared conversation is reset everywhere.")
            return
        if cmd == "reload":
            result = await asyncio.to_thread(call_bridge, "reload_tools", {}, 30)
            await update.message.reply_text(result)
            return
        if cmd in ("f", "app", "web"):
            action = {"f": "open_folder", "app": "open_app", "web": "open_web"}[cmd]
            key = {"f": "name", "app": "app", "web": "url"}[cmd]
            if not arg:
                await update.message.reply_text(f"Usage: _{cmd} <name>")
                return
            await update.message.reply_text(await asyncio.to_thread(call_bridge, action, {key: arg}))
            return
        await update.message.reply_text(
            f"Unknown command _{cmd}. Available: _f <file/folder>, _app <name>, _web <site>, _clear, _reload"
        )
        return

    message_count += 1
    logger.info(f"[#{message_count}] User {user_id}: {text}")

    stop_event = asyncio.Event()
    typing_task = asyncio.create_task(_typing_loop(context.bot, chat_id, stop_event))
    try:
        result = await asyncio.to_thread(call_agent_chat, text)
    except Exception as exc:
        logger.error(f"Unhandled error: {exc}", exc_info=True)
        result = {"text": f"Something went wrong: {exc}", "pending": None}
    finally:
        stop_event.set()
        await typing_task

    await send_human(chat_id, result.get("text") or "Done.")


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "JARVIS Online.\n"
        "I control your Surface Pro.\n\n"
        "Commands:\n"
        "  _f <name>         -> open folder or file\n"
        "  _app <name>       -> open application\n"
        "  _web <site>       -> open website\n"
        "  _reload           -> reload self-built tools\n"
        "  _clear            -> reset the shared conversation (everywhere, not just here)\n"
        "(!f, !app, !web still work too.)\n\n"
        "Or just ask me anything — this is the same Atlas as on your desktop, same memory."
    )


async def clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_authorized(update.effective_user):
        return
    try:
        await asyncio.to_thread(requests.post, AGENT_CLEAR_URL, timeout=10)
    except Exception as exc:
        logger.warning(f"agent clear failed: {exc}")
    await update.message.reply_text("Context cleared — the shared conversation is reset everywhere.")


def main():
    print("\n" + "=" * 60)
    print("  JARVIS Telegram Relay")
    print("  Bot: @Aadi_Personal_Bot")
    print("=" * 60)

    try:
        requests.get("http://localhost:5000/docs", timeout=2)
        print("  Bridge connected at localhost:5000")
    except Exception:
        print("  Bridge not found, run 'python bridge.py' first.")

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
        asyncio.create_task(heartbeat_loop())

    app = Application.builder().token(TELEGRAM_TOKEN).post_init(_on_startup).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("clear", clear_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
