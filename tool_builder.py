"""
Self-expanding toolkit — hiring Claude Code to build a missing ability.

This is ONLY ever called after Aadi has explicitly said yes (the permission gate
lives in the brains: telegram_relay.py for Telegram, App.jsx for the desktop).
It runs Claude Code non-interactively, pointed at the atlas_tools/ folder, with a
strict prompt that forces the new file to match the plugin contract in
tool_plugins.py and forbids touching any of Atlas's core files.
"""
import json
import os
import shutil
import subprocess
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS_DIR = os.path.join(_HERE, "atlas_tools")

# Claude Code's max wall-clock. Bumped from 4 to 8 minutes for --effort high
# (slower, more thorough) and because this pipeline now also backs bigger asks
# from autonomous tasks/routines, not just small one-off tools.
BUILD_TIMEOUT_SECONDS = 480


def find_claude() -> str | None:
    """Locate the claude CLI. On Windows the npm shim is claude.cmd, which
    shutil.which finds when PATHEXT includes .CMD; we also probe the known npm
    global path as a fallback."""
    for name in ("claude", "claude.cmd", "claude.exe"):
        found = shutil.which(name)
        if found:
            return found
    guess = os.path.join(os.environ.get("APPDATA", ""), "npm", "claude.cmd")
    return guess if os.path.exists(guess) else None


def cli_available() -> bool:
    return find_claude() is not None


def _build_prompt(capability: str) -> str:
    return f"""Build ONE new tool for Atlas, a local Python assistant. Create it as a single new Python file inside the atlas_tools/ subfolder of this project.

WHAT THE TOOL SHOULD DO:
{capability}

HARD REQUIREMENTS (the file will not load unless you follow these EXACTLY):
1. Create exactly ONE new .py file inside the atlas_tools/ folder. Choose a short, clear, snake_case filename that does not already exist. Do NOT start the filename with an underscore.
2. Do NOT modify, open for writing, or delete ANY of Atlas's core files: bridge.py, personality.py, humanize.py, telegram_relay.py, proactive.py, tool_plugins.py, tool_builder.py, google_integration.py, or any memory/JSON/.env file. Only create your one new file inside atlas_tools/.
3. The file MUST define a module-level dict named TOOL_SPEC and a function named run, with these exact shapes:

TOOL_SPEC = {{
    "name": "<snake_case_tool_name>",            # must be unique, becomes the LLM tool name
    "description": "<one clear sentence telling the LLM when to call this tool>",
    "parameters": {{
        "type": "object",
        "properties": {{ "<arg>": {{"type": "string", "description": "..."}} }},
        "required": [ ]
    }},
}}

def run(data: dict) -> dict:
    # `data` holds the arguments the model passed, keyed by the parameter names above.
    # Do the work, then return one of:
    #   {{"status": "success", "output": "<text the assistant will read back>"}}
    #   {{"status": "error", "message": "<what went wrong>"}}
    ...

4. Keep it self-contained and robust: wrap risky work in try/except and return a clean error dict instead of raising. Only use the Python standard library or packages already installed in this project's environment; do not assume new pip installs.
5. No interactive prompts, no input(), no long-running loops, no background threads. It must return promptly.

Write the file now. When done, briefly state the filename and the tool name you chose."""


def build_tool(capability: str) -> dict:
    """Runs Claude Code to create a new tool. Returns a result dict for the brain
    to relay to Aadi. Never raises."""
    claude = find_claude()
    if not claude:
        return {
            "status": "error",
            "message": "I can't find the Claude Code CLI on this machine, so I can't build new tools. "
                       "Make sure `claude` runs in a terminal (npm i -g @anthropic-ai/claude-code).",
        }

    os.makedirs(TOOLS_DIR, exist_ok=True)
    before = set(os.listdir(TOOLS_DIR))
    prompt = _build_prompt(capability)

    # Per Aadi: raise Claude Code's output ceiling before launching (equivalent
    # to `set CLAUDE_CODE_MAX_OUTPUT_TOKENS=1000000` then running claude), and
    # open the session in the Atlas PROJECT ROOT so Claude has the full repo in
    # view — the prompt still confines writes to the atlas_tools/ subfolder.
    env = {**os.environ, "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "1000000"}

    try:
        proc = subprocess.run(
            [claude, "-p", prompt, "--model", "claude-sonnet-5", "--effort", "high",
             "--permission-mode", "auto"],
            cwd=_HERE,
            env=env,
            capture_output=True,
            text=True,
            timeout=BUILD_TIMEOUT_SECONDS,
            # .cmd shims need shell resolution on Windows; use shell only when
            # the resolved path is a .cmd/.bat shim.
            shell=claude.lower().endswith((".cmd", ".bat")),
        )
    except subprocess.TimeoutExpired:
        return {"status": "error", "message": "Claude Code took too long (over 8 min) and I stopped it. Nothing was finalized."}
    except Exception as e:
        return {"status": "error", "message": f"Couldn't run Claude Code: {e}"}

    after = set(os.listdir(TOOLS_DIR))
    new_files = [f for f in (after - before) if f.endswith(".py") and not f.startswith("_")]

    if not new_files:
        tail = (proc.stdout or proc.stderr or "").strip()[-400:]
        return {"status": "error", "message": f"Claude Code ran but didn't create a new tool file. Output tail:\n{tail}"}

    # Validate the new file actually loads as a plugin before celebrating.
    import tool_plugins
    tool_plugins.load_all()
    built_names = [t["name"] for t in tool_plugins.summary()["loaded"]
                   if t["file"] in new_files]

    _log_built(new_files, built_names, capability)

    if not built_names:
        disabled = [d for d in tool_plugins.summary()["disabled"] if d["file"] in new_files]
        reason = disabled[0]["error"] if disabled else "it didn't match the required format"
        return {"status": "error",
                "message": f"Claude Code wrote {new_files[0]} but it didn't load ({reason}). I've left it disabled."}

    return {
        "status": "success",
        "output": f"Built and loaded new tool(s): {', '.join(built_names)} (file {', '.join(new_files)}). "
                  f"Give it a try and let me know if it works.",
        "tools": built_names,
    }


def _log_built(files: list, names: list, capability: str) -> None:
    try:
        import proactive
        mem = proactive.load_memory()
        mem.setdefault("built_tools", []).append({
            "date": datetime.now().isoformat(),
            "files": files,
            "tools": names,
            "capability": capability[:300],
        })
        proactive.save_memory(mem)
    except Exception as e:
        print(f"[tool_builder] could not log built tool: {e}")


if __name__ == "__main__":
    print("Claude CLI:", find_claude() or "NOT FOUND")
