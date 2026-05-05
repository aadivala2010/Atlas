"""
JARVIS Telegram Relay - Aadi_Personal_Bot
Fixed: session history now uses chat.history (SDK format) instead of manual dict tracking,
which prevented function-call turns from being replayed correctly across messages.
"""
import os
import logging
import requests
import google.generativeai as genai
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from env_config import load_dotenv, require_env

# ── Configuration ─────────────────────────────────────────────────────────────
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
GEMINI_KEY     = require_env("GEMINI_API_KEY")
BRIDGE_URL     = os.getenv("BRIDGE_URL", "http://localhost:5000/api/execute")

logging.basicConfig(format='%(asctime)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

genai.configure(api_key=GEMINI_KEY)

SYSTEM_INSTRUCTION = """You are JARVIS, a high-agency desktop assistant for Aadi.

═══════════════════════════════════════════════
PREFIX COMMAND SYSTEM — ALWAYS FOLLOW EXACTLY
═══════════════════════════════════════════════
The user uses prefixes to remove all ambiguity. You MUST obey them with zero interpretation:

  !f <n>    → Open a LOCAL folder, file, or document.
              Call open_folder. Pass ONLY the bare name — never include the word "open".
              "!f open HTML Files"  → open_folder(name="HTML Files")
              "!f resume.docx"      → open_folder(name="resume.docx")

  !app <n>  → Open an APPLICATION installed on this PC.
              Call open_app. Pass ONLY the bare app name — never include the word "open".
              "!app open Claude"    → open_app(app="Claude")
              "!app Telegram"       → open_app(app="Telegram")

  !web <n>  → Open a WEBSITE in the browser.
              Parse the INTENT naturally and construct the correct URL before calling open_web.
              Examples:
                "youtube"                  → https://youtube.com
                "veritasium on youtube"    → https://www.youtube.com/results?search_query=veritasium
                "reddit for X"             → https://www.reddit.com/search/?q=X
                "claude.ai"                → https://claude.ai
              Always produce a specific working URL. Never pass raw natural language to open_web.

When a prefix is used, DO NOT second-guess it. Route to the correct tool and nothing else.

NO-PREFIX RULES (fallback when no prefix):
- "search for / what is / who is / tell me about" → search_web
- Obvious website name (e.g. "veritasium.com") → open_web
- Obvious app name (e.g. "open Spotify") → open_app
- Folder or file names → open_folder

CORE RULES:
1. ACTION OVER PERMISSION: Never ask "Would you like me to...". Just do it.
2. NO EMPTY RESPONSES: Always confirm what happened.
3. SAFETY: Never write to or delete files in C:\\Windows, C:\\Program Files, or System32.
4. NEVER LIE: If you cannot do something, admit it honestly. Never say "Done" if you didn't do it.
5. API ERROR 503: Tell the user to try again and briefly explain why.

MANDATORY SEARCH RULE — THIS OVERRIDES ALL OTHER BEHAVIOR:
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
- No asterisks, slashes, brackets, or special characters — commas and periods only."""

tools = [{
    "function_declarations": [
        {
            "name": "open_folder",
            "description": "ONLY for !f prefix. Opens a local folder or file by its EXACT literal name. Never interpret the name.",
            "parameters": {"type": "OBJECT", "properties": {"name": {"type": "STRING"}}, "required": ["name"]}
        },
        {
            "name": "open_app",
            "description": "ONLY for !app prefix or clear app intent. Opens an installed Windows application by name.",
            "parameters": {"type": "OBJECT", "properties": {"app": {"type": "STRING"}}, "required": ["app"]}
        },
        {
            "name": "open_web",
            "description": "ONLY for !web prefix or clear website intent. Opens a URL or website in the default browser.",
            "parameters": {"type": "OBJECT", "properties": {"url": {"type": "STRING"}}, "required": ["url"]}
        },
        {
            "name": "search_web",
            "description": "Search the internet for real-time information, news, facts, prices.",
            "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING"}}, "required": ["query"]}
        },
        {
            "name": "search_files",
            "description": "Find files or folders on the PC by name or pattern. Do NOT use for !f prefix.",
            "parameters": {"type": "OBJECT", "properties": {"pattern": {"type": "STRING"}, "root": {"type": "STRING"}}, "required": ["pattern"]}
        },
        {
            "name": "read_file",
            "description": "Read a file's content (.txt, .md, .py, .docx, .pdf, etc.).",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}}, "required": ["path"]}
        },
        {
            "name": "manage_file",
            "description": "Create or fully overwrite a file with new content.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}, "content": {"type": "STRING"}}, "required": ["path", "content"]}
        },
        {
            "name": "edit_file",
            "description": "Surgically edit a file: replace specific text, or append to end.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}, "find": {"type": "STRING"}, "replace": {"type": "STRING"}, "append": {"type": "STRING"}}, "required": ["path"]}
        },
        {
            "name": "list_directory",
            "description": "List contents of a folder.",
            "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}}}
        },
        {
            "name": "run_shell",
            "description": "Execute a shell/PowerShell command.",
            "parameters": {"type": "OBJECT", "properties": {"command": {"type": "STRING"}}, "required": ["command"]}
        },
        {
            "name": "system_control",
            "description": "Control volume or take a screenshot. Values: screenshot, volume_up, volume_down, volume_mute.",
            "parameters": {"type": "OBJECT", "properties": {"control": {"type": "STRING"}}, "required": ["control"]}
        },
        {
            "name": "send_email",
            "description": "Send an email via Gmail.",
            "parameters": {"type": "OBJECT", "properties": {"to": {"type": "STRING"}, "subject": {"type": "STRING"}, "body": {"type": "STRING"}}, "required": ["to", "subject", "body"]}
        },
        {
            "name": "read_emails",
            "description": "Read the latest 5 emails from the inbox.",
            "parameters": {"type": "OBJECT", "properties": {}}
        },
        {
            "name": "clipboard_ops",
            "description": "Read or write the clipboard.",
            "parameters": {"type": "OBJECT", "properties": {"operation": {"type": "STRING", "description": "get or set"}, "text": {"type": "STRING"}}, "required": ["operation"]}
        },
    ]
}]

model = genai.GenerativeModel(
    'gemini-2.5-flash-lite',
    system_instruction=SYSTEM_INSTRUCTION,
    tools=tools,
    generation_config=genai.GenerationConfig(
        temperature=0.1,
        max_output_tokens=600,
    )
)

# sessions[user_id] = list of Content objects (from chat.history)
sessions: dict = {}
message_count = 0


def call_bridge(action: str, data: dict) -> str:
    """Call the local Python bridge and return the result string."""
    try:
        resp = requests.post(BRIDGE_URL, json={"action": action, "data": data}, timeout=30)
        result = resp.json()
        return result.get("output") or result.get("message") or "Done."
    except requests.exceptions.ConnectionError:
        return "Error: Bridge is not running. Start bridge.py first."
    except Exception as e:
        return f"Bridge error: {str(e)}"


def extract_text(response) -> str:
    """Pull all text parts out of a Gemini response."""
    if not response or not response.candidates:
        return ""
    candidate = response.candidates[0]
    if not candidate.content or not candidate.content.parts:
        return ""
    return "".join(
        part.text for part in candidate.content.parts
        if hasattr(part, "text") and part.text
    )


def extract_function_calls(response) -> list[dict]:
    """Pull all function_call parts out of a Gemini response."""
    if not response or not response.candidates:
        return []
    candidate = response.candidates[0]
    if not candidate.content or not candidate.content.parts:
        return []
    calls = []
    for part in candidate.content.parts:
        if hasattr(part, "function_call") and part.function_call:
            calls.append({
                "name": part.function_call.name,
                "args": dict(part.function_call.args) if part.function_call.args else {}
            })
    return calls


def clean_text(text: str) -> str:
    """Strip markdown formatting so the Telegram message is plain text.
    Only removes formatting characters, never touches underscores inside words (file paths etc.)."""
    for ch in ("**", "##", "###", "*", "`", "~"):
        text = text.replace(ch, "")
    # Only strip underscores that are used as emphasis markers (surrounded by spaces or at start/end)
    # NOT underscores inside words like my_file.txt
    import re
    text = re.sub(r'(?<!\w)_(?!\w)', ' ', text)
    return text.strip()


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global message_count
    user_id = update.effective_user.id
    text = update.message.text
    if not text:
        return

    message_count += 1
    logger.info(f"[#{message_count}] User {user_id}: {text}")

    try:
        # ── Inject today's date fresh into system instruction ─────────────────
        from datetime import date
        today_str = date.today().strftime("%A, %B %d, %Y")
        system_with_date = SYSTEM_INSTRUCTION.replace("__TODAY__", today_str)

        # Rebuild model with today's date injected — cheap, no network call
        dated_model = genai.GenerativeModel(
            'gemini-2.5-flash-lite',
            system_instruction=system_with_date,
            tools=tools,
            generation_config=genai.GenerationConfig(temperature=0.1, max_output_tokens=600),
        )

        # ── Restore previous session history ─────────────────────────────────
        history = sessions.get(user_id, [])
        chat = dated_model.start_chat(history=history)

        # ── Send user message ─────────────────────────────────────────────────
        response = chat.send_message(text)
        final_text = ""

        # ── Tool loop (max 6 rounds) ──────────────────────────────────────────
        for _ in range(6):
            # Capture any text in this response
            turn_text = extract_text(response)
            if turn_text:
                final_text = turn_text

            func_calls = extract_function_calls(response)
            if not func_calls:
                break  # No more tool calls — we're done

            # Execute every tool call in parallel order, collect results
            result_parts = []
            for fc in func_calls:
                logger.info(f"  → Tool: {fc['name']}({fc['args']})")
                result = call_bridge(fc["name"], fc["args"])
                logger.info(f"  ← Result: {result[:120]}")

                result_parts.append(
                    genai.protos.Part(
                        function_response=genai.protos.FunctionResponse(
                            name=fc["name"],
                            response={"result": result}
                        )
                    )
                )

            # Feed all results back — Gemini continues from here
            response = chat.send_message(result_parts)

        # ── Save session — trim to even number to keep user/model pairs intact ─
        full_history = list(chat.history)
        MAX_HIST = 30
        if len(full_history) > MAX_HIST:
            # Ensure we trim to an even index so no orphaned user or model turn
            trim_to = MAX_HIST if MAX_HIST % 2 == 0 else MAX_HIST - 1
            full_history = full_history[-trim_to:]
        sessions[user_id] = full_history

        # ── Send reply ────────────────────────────────────────────────────────
        reply = clean_text(final_text) or "Done."
        # Split into 4000-char chunks if very long
        for i in range(0, len(reply), 4000):
            await update.message.reply_text(reply[i:i + 4000])

    except Exception as e:
        logger.error(f"Unhandled error: {e}", exc_info=True)
        await update.message.reply_text(f"Something went wrong: {str(e)}")


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "JARVIS Online.\n"
        "I control your Surface Pro.\n\n"
        "Prefixes:\n"
        "  !f <name>   → open folder/file\n"
        "  !app <name> → open application\n"
        "  !web <url>  → open website\n\n"
        "Or just ask me anything."
    )


async def clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Clear conversation history for this user."""
    user_id = update.effective_user.id
    sessions.pop(user_id, None)
    await update.message.reply_text("Context cleared. Fresh start.")


def main():
    print("\n" + "=" * 60)
    print("  JARVIS Telegram Relay")
    print("  Bot: @Aadi_Personal_Bot")
    print("=" * 60)

    # Check bridge connectivity
    try:
        requests.get("http://localhost:5000/docs", timeout=2)
        print("  ✅ Bridge connected at localhost:5000")
    except Exception:
        print("  ⚠️  Bridge not found — run 'python bridge.py' first!")

    if not TELEGRAM_TOKEN:
        print("  TELEGRAM_TOKEN is missing from .env")
        return

    print("  📱 Polling for messages...\n")

    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("clear", clear_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
