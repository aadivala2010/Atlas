"""Self-check for agent.py's quick-confirm shortcut (_QUICK_CONFIRM_TOOLS):
a single system_control/media_control/notification call should return the
tool's own message without a second Gemini round-trip. Run: python test_quick_confirm.py
"""
import asyncio
import json
import time

import agent

calls = {"n": 0}


async def fake_dispatch(action, data):
    return {"status": "success", "message": "Volume set to 30%"}


def fake_call_gemini(body):
    calls["n"] += 1
    return {
        "content": "",
        "tool_calls": [{
            "id": "1",
            "function": {"name": "system_control", "arguments": json.dumps({"control": "volume_set", "value": 30})},
        }],
    }


def demo():
    agent.configure(fake_dispatch, lambda: [], fake_call_gemini, lambda h: h, lambda t: t)
    history = [{"role": "user", "content": "lower volume to 30%"}]
    text, _, pending = asyncio.run(agent._run_loop(history, 0, True, time.monotonic(), "sys", []))
    assert calls["n"] == 1, f"expected exactly one Gemini call, got {calls['n']}"
    assert text == "Volume set to 30%", text
    assert pending is None
    print("ok:", text, "| gemini calls:", calls["n"])


if __name__ == "__main__":
    demo()
