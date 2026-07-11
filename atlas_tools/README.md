# atlas_tools/ — Atlas's self-expanding toolkit

Every `.py` file here (except ones starting with `_`) is a **plugin tool** Atlas
can call in agent mode. Atlas builds these itself by hiring Claude Code when it
hits something it can't do yet — but only after you say yes on whatever channel
you're talking to it on (Telegram or the desktop app).

Each tool file must define:

```python
TOOL_SPEC = {
    "name": "my_tool",                 # unique, snake_case — becomes the LLM tool name
    "description": "when to call it",  # one clear sentence for the model
    "parameters": {
        "type": "object",
        "properties": {"arg": {"type": "string", "description": "..."}},
        "required": [],
    },
}

def run(data: dict) -> dict:
    return {"status": "success", "output": "..."}   # or {"status": "error", "message": "..."}
```

A file that doesn't match this shape is **skipped**, not fatal — Atlas keeps
running and tells you which tool is disabled and why. After a new tool lands,
say `_reload` on Telegram (or `/reload` on the desktop) to pick it up without a
restart. Startup loads them automatically.
