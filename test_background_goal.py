"""Self-check for the background-goal machinery added for autonomous_task and
routines: the stuck-loop guard in agent._run_loop (call_history param) and
_next_fire_at's repeat-interval math in bridge.py. Run: python test_background_goal.py
"""
import asyncio
import json
import time

import agent
from bridge import _next_fire_at


async def fake_dispatch_stuck(action, data):
    return {"status": "error", "message": "click failed, nothing changed"}


def fake_call_gemini_stuck(body):
    return {
        "content": "",
        "tool_calls": [{
            "id": "1",
            "function": {"name": "click_element", "arguments": json.dumps({"name": "Submit"})},
        }],
    }


def test_stuck_loop_guard():
    agent.configure(fake_dispatch_stuck, lambda: [], fake_call_gemini_stuck, lambda h: h, lambda t: t)
    history = [{"role": "user", "content": "click submit"}]
    text, _, pending = asyncio.run(agent._run_loop(
        history, 0, True, time.monotonic(), "sys", [],
        max_depth=30, timeout_seconds=600, call_history=[],
    ))
    assert pending is None
    assert "Stuck" in text, text
    print("ok: stuck-loop guard ->", text)


def test_next_fire_at():
    now = 1_000_000.0
    assert _next_fire_at(now, "daily") == now + 86400
    assert _next_fire_at(now, "weekly") == now + 7 * 86400
    assert _next_fire_at(now, "30") == now + 30 * 60
    assert _next_fire_at(now, "not-a-real-value") == now + 86400  # unrecognized -> daily fallback
    print("ok: _next_fire_at daily/weekly/interval/fallback")


if __name__ == "__main__":
    test_stuck_loop_guard()
    test_next_fire_at()
