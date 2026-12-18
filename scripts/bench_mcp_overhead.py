"""What Freefall adds to each step when Claude drives it over MCP (no-API mode).

Claude Desktop or Claude Code plans; every step is a `freefall_observe`
(screenshot to Claude) and a `freefall_act` (lines through the safety gate).
This measures Freefall's side only, never a model:

- cold start: `python -I -m freefall.cli mcp --no-api` (the command
  `freefall connect-claude` registers) until it has listed its tools, as
  Claude pays once per session;
- per call: freefall_observe and freefall_act over an in-memory MCP
  connection to the no-API server and a session holding one 1280x800 JPEG
  frame, the gate's offline checker, dry-run. Screen capture and the wait for
  a fresh frame are left out (the app's capture, the same for every planner).

    .venv/bin/python scripts/bench_mcp_overhead.py --runs 200 --out benchmarks/mcp-no-api-overhead.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import time
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from freefall.config import Config
from freefall.connect_claude import server_command
from freefall.mcp import Bridge, build
from freefall.server.session import Session
from freefall.types import Frame


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))], 1)


def summary(xs: list[float]) -> dict:
    return {"p50": pct(xs, 50), "p95": pct(xs, 95), "mean": round(statistics.fmean(xs), 1), "n": len(xs)}


async def cold_start(runs: int) -> list[float]:
    cmd = server_command()
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "TMPDIR")}
    env["FREEFALL_PORT"] = "1"
    out = []
    for _ in range(runs):
        t = time.perf_counter()
        params = StdioServerParameters(command=cmd[0], args=cmd[1:], env=env)
        async with stdio_client(params) as (r, w), ClientSession(r, w) as c:
            await c.initialize()
            await c.list_tools()
            out.append((time.perf_counter() - t) * 1000)
    return out


class LocalBridge(Bridge):
    def __init__(self, session):
        super().__init__(no_api=True)
        self.session = session

    async def _call(self, op, **args):
        return await self.session.call(op, **args)


def jpeg(w=1280, h=800) -> bytes:
    img = Image.new("RGB", (w, h), "white")
    for i in range(0, w, 40):  # some structure, so the JPEG is not trivially small
        img.paste((i % 255, 120, 200), (i, 0, i + 20, h))
    buf = BytesIO()
    img.save(buf, "JPEG", quality=70)
    return buf.getvalue()


async def per_call(runs: int) -> tuple[list[float], list[float], int]:
    s = Session(Config(provider="openrouter:anthropic/claude-haiku-5.5", decider="openai:gpt-6-luna"))
    s.capture = SimpleNamespace(stop=Mock())
    data = jpeg()
    s.ring.push(Frame(data, 1280, 800, s.clock.now()))

    async def fresh(*a, **k):
        return None

    s.fresh = fresh
    observe, act = [], []
    try:
        async with create_connected_server_and_client_session(build(LocalBridge(s), no_api=True)) as c:
            await c.call_tool("freefall_observe", {})  # warm imports
            for _ in range(runs):
                t = time.perf_counter()
                r = await c.call_tool("freefall_observe", {})
                observe.append((time.perf_counter() - t) * 1000)
                assert not r.isError
                t = time.perf_counter()
                r = await c.call_tool("freefall_act", {"lines": ["click 640 400", 'type "hello"']})
                act.append((time.perf_counter() - t) * 1000)
                assert not r.isError, r
    finally:
        await s.close()
    return observe, act, len(data)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=200)
    ap.add_argument("--cold-runs", type=int, default=10)
    ap.add_argument("--out")
    a = ap.parse_args()
    cold = asyncio.run(cold_start(a.cold_runs))
    observe, act, size = asyncio.run(per_call(a.runs))
    result = {
        "machine": f"{platform.machine()}, {platform.system()} {platform.release()}, Python {platform.python_version()}",
        "date": time.strftime("%Y-%m-%d"),
        "jpeg_bytes": size,
        "cold_start_ms": summary(cold),
        "observe_ms": summary(observe),
        "act_ms": summary(act),
    }
    text = json.dumps(result, indent=1)
    print(text)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
