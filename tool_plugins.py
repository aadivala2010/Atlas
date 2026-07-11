"""
Self-expanding toolkit — the plugin loader.

Atlas can gain new abilities without anyone touching its core files. Each new
ability is ONE file in atlas_tools/ that exports:

    TOOL_SPEC = {
        "name": "some_tool",
        "description": "what it does, for the LLM to decide when to call it",
        "parameters": {"type": "object", "properties": {...}, "required": [...]},
    }

    def run(data: dict) -> dict:
        # data is the arguments the model passed
        return {"status": "success", "output": "..."}   # or status "error"

The loader scans that folder, validates each file, and registers the good ones.
A broken plugin is skipped (never crashes Atlas) and its error is remembered so
Atlas can tell Aadi which tool is disabled and why. bridge.py calls load_all()
at startup and on the /reload command.
"""
import importlib.util
import os
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS_DIR = os.path.join(_HERE, "atlas_tools")

# name -> {"spec": dict, "run": callable, "file": str}
_registry: dict = {}
# file basename -> error string, for the ones that failed to load
_errors: dict = {}

# Core action names a plugin may NOT shadow — protects Atlas's built-ins.
_RESERVED = {
    "search_web", "open_app", "open_web", "open_folder", "run_shell", "read_file",
    "manage_file", "edit_file", "delete_file", "search_files", "system_control",
    "clipboard_ops", "reminder_ops", "notes_ops", "search_emails", "read_email",
    "list_calendar_events", "request_new_tool", "build_tool",
}


def _validate(mod, filename: str):
    spec = getattr(mod, "TOOL_SPEC", None)
    run = getattr(mod, "run", None)
    if not isinstance(spec, dict):
        raise ValueError("missing TOOL_SPEC dict")
    name = spec.get("name")
    if not name or not isinstance(name, str):
        raise ValueError("TOOL_SPEC needs a string 'name'")
    if not callable(run):
        raise ValueError("missing run(data) function")
    if name in _RESERVED:
        raise ValueError(f"name '{name}' collides with a built-in tool")
    spec.setdefault("description", "")
    spec.setdefault("parameters", {"type": "object", "properties": {}})
    return name, spec, run


def load_all() -> dict:
    """(Re)scan atlas_tools/ from scratch. Returns a summary dict."""
    global _registry, _errors
    _registry = {}
    _errors = {}

    os.makedirs(TOOLS_DIR, exist_ok=True)
    for filename in sorted(os.listdir(TOOLS_DIR)):
        if not filename.endswith(".py") or filename.startswith("_"):
            continue
        path = os.path.join(TOOLS_DIR, filename)
        try:
            spec = importlib.util.spec_from_file_location(f"atlas_tools.{filename[:-3]}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            name, tool_spec, run = _validate(mod, filename)
            if name in _registry:
                raise ValueError(f"duplicate tool name '{name}'")
            _registry[name] = {"spec": tool_spec, "run": run, "file": filename}
        except Exception as e:
            _errors[filename] = f"{type(e).__name__}: {e}"
            print(f"[tool_plugins] skipped {filename}: {e}")
            traceback.print_exc()

    print(f"[tool_plugins] loaded {len(_registry)} tool(s): {', '.join(_registry) or '(none)'}")
    if _errors:
        print(f"[tool_plugins] {len(_errors)} disabled: {', '.join(_errors)}")
    return summary()


def summary() -> dict:
    return {
        "loaded": [
            {"name": n, "file": v["file"], "description": v["spec"].get("description", "")}
            for n, v in _registry.items()
        ],
        "disabled": [{"file": f, "error": e} for f, e in _errors.items()],
    }


def specs_openai() -> list:
    """Plugin specs as OpenAI-style function tools (what the desktop brain and
    the /api/tools endpoint hand to the model)."""
    return [
        {"type": "function", "function": {
            "name": n, "description": v["spec"].get("description", ""),
            "parameters": v["spec"].get("parameters", {"type": "object", "properties": {}}),
        }}
        for n, v in _registry.items()
    ]


def has(name: str) -> bool:
    return name in _registry


def run_tool(name: str, data: dict) -> dict:
    """Execute a plugin by name. A crash inside the plugin is caught and turned
    into an error result — it must never take down the bridge."""
    entry = _registry.get(name)
    if not entry:
        return {"status": "error", "message": f"No such tool: {name}"}
    try:
        result = entry["run"](data or {})
        if isinstance(result, dict):
            return result
        return {"status": "success", "output": str(result)}
    except Exception as e:
        # Disable the tool for the rest of this run so a reliably-broken plugin
        # stops being offered until the next reload.
        _errors[entry["file"]] = f"runtime {type(e).__name__}: {e}"
        _registry.pop(name, None)
        traceback.print_exc()
        return {"status": "error", "message": f"Tool '{name}' errored and was disabled: {e}"}
