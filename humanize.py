"""
Human-feeling outgoing messages: splits a reply into short Telegram bubbles,
shows a typing indicator before each one, and reuses the SAME bot instance
telegram_relay.py already built (no new Telegram bot, no new send function).
"""
import asyncio
import re

from telegram.constants import ChatAction

MAX_BUBBLE_LEN = 240
MAX_BUBBLES = 3

# The live telegram.Bot, set once at startup by telegram_relay via set_bot().
# Stored HERE (not on telegram_relay) because telegram_relay runs as __main__:
# code that does `import telegram_relay` would get a SECOND copy of that module
# whose bot is never set. humanize is only ever imported under its own name, so
# every caller — the relay's handler AND the proactive heartbeat — sees the
# same bot_instance.
bot_instance = None


def set_bot(bot):
    global bot_instance
    bot_instance = bot


def _split_at_sentence_near_middle(text: str) -> list[str]:
    mid = len(text) // 2
    best_idx, best_dist = None, None
    for m in re.finditer(r"[.!?](?:\s+|$)", text):
        idx = m.end()
        dist = abs(idx - mid)
        if best_dist is None or dist < best_dist:
            best_idx, best_dist = idx, dist
    if not best_idx or best_idx <= 0 or best_idx >= len(text):
        return [text]
    head, tail = text[:best_idx].strip(), text[best_idx:].strip()
    return [p for p in (head, tail) if p]


def split_bubbles(text: str) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    if not paragraphs:
        return []

    bubbles = []
    for p in paragraphs:
        if len(p) > MAX_BUBBLE_LEN:
            bubbles.extend(_split_at_sentence_near_middle(p))
        else:
            bubbles.append(p)

    if len(bubbles) > MAX_BUBBLES:
        head = bubbles[:MAX_BUBBLES - 1]
        tail = " ".join(bubbles[MAX_BUBBLES - 1:])
        bubbles = head + [tail]

    return bubbles


async def send_human(chat_id, text: str):
    text = (text or "").strip()
    if not text:
        return

    bubbles = split_bubbles(text)
    if not bubbles:
        return

    bot = bot_instance
    if bot is None:
        print("[send_human] no bot set yet — dropping message")
        return

    for bubble in bubbles:
        try:
            await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
        except Exception:
            pass
        await asyncio.sleep(min(3, max(1, len(bubble) / 90)))
        try:
            await bot.send_message(chat_id=chat_id, text=bubble)
        except Exception as exc:
            print(f"[send_human] failed to send bubble: {exc}")
