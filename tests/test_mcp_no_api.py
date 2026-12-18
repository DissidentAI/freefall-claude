"""MCP no-API mode (`freefall mcp --no-api`, set up by `freefall connect-claude`).

Claude Desktop or Claude Code plans on the user's Claude plan and calls
Freefall's tools. Freefall must then add nothing billed to an API key: `act`
builds no planner and checks with a checker that bills no key, `run_task` and
`decide` are refused when Freefall's own model would bill one, and a brain
that does not know the mode refuses the wrapped call (fail closed). The safety
gate, confirmations and modes stay exactly as they are.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

import freefall.server.session as session_mod
from brain_host import as_brain_host
from freefall.config import Config
from freefall.mcp import Bridge, build, command_guide
from freefall.safety import egress
from freefall.server.session import NO_API_OP, Session
from freefall.types import Frame
from test_server import DELETE, ack, client, send, until

PAID_PROVIDER = "openrouter:anthropic/claude-haiku-5.5"
PAID_DECIDER = "openai:gpt-6-luna"


def local_session(cfg):
    """A local (MCP fallback) session with a fake capture and one frame."""
    s = Session(cfg)
    s.capture = SimpleNamespace(stop=Mock())
    s.ring.push(Frame(b"\xff\xd8jpeg", 64, 40, s.clock.now()))
    return s


class SessionBridge(Bridge):
    """The real Bridge (wrapping, error mapping) with a session in place of the socket."""

    def __init__(self, session, no_api=True):
        super().__init__(no_api=no_api)
        self.session = session
        self.sent = []

    async def _call(self, op, **args):
        self.sent.append((op, args.get("inner")))
        return await self.session.call(op, **args)


# ------------------------------------------------------------------ egress rule
@pytest.mark.parametrize(
    ("kind", "spec", "free"),
    [
        ("provider", "chatgpt:default", True),
        ("provider", "codex:", True),
        ("provider", "fake:demo", True),
        ("provider", "ollama:qwen3-vl:4b-instruct", True),
        ("provider", PAID_PROVIDER, False),
        ("provider", "anthropic:claude-haiku-5-5", False),
        ("provider", "claude:claude-haiku-5-5", False),  # the Anthropic API, not a plan
        ("provider", "gemini:gemini-3.1-flash-lite", False),
        ("decider", "local", True),
        ("decider", "fake", True),
        ("decider", PAID_DECIDER, False),
        ("decider", "structured:openrouter:x/y", False),
        ("decider", "chatgpt:default", False),  # the plan route is a planner, not a checker
        ("provider", "", False),
    ],
)
def test_no_api_billing(kind, spec, free):
    assert egress.no_api_billing(kind, spec, Config()) is free


def test_a_hosted_openai_compatible_server_counts_as_billed():
    cfg = Config(base_urls={"openai-compatible": "https://api.example.com/v1"})
    assert egress.no_api_billing("provider", "openai-compatible:m", cfg) is False
    cfg = Config(base_urls={"openai-compatible": "http://127.0.0.1:1234/v1"})
    assert egress.no_api_billing("provider", "openai-compatible:m", cfg) is True


# ---------------------------------------------------------------- the session
def test_act_builds_no_planner_and_checks_without_an_api_key(monkeypatch):
    """With a paid planner and checker configured and no key at all, a no-API
    act still runs: no provider is built, and the gate uses the offline checker."""
    built = []
    monkeypatch.setattr(session_mod, "get_provider", lambda *a, **k: built.append(a) or 1 / 0)
    real = session_mod.get_decider
    deciders = []
    monkeypatch.setattr(session_mod, "get_decider", lambda spec, cfg: deciders.append(spec) or real(spec, cfg))

    async def run():
        s = local_session(Config(provider=PAID_PROVIDER, decider=PAID_DECIDER))
        try:
            out = await s.call(NO_API_OP, inner="act", lines=["click 2 3"])
            assert "simulated" in out[0]  # the local session is dry-run only
        finally:
            await s.close()

    asyncio.run(run())
    assert built == [] and deciders == ["local"]


def test_act_keeps_a_checker_that_bills_no_key(monkeypatch):
    real = session_mod.get_decider
    deciders = []
    monkeypatch.setattr(session_mod, "get_decider", lambda spec, cfg: deciders.append(spec) or real(spec, cfg))

    async def run():
        s = local_session(Config(provider=PAID_PROVIDER, decider="fake"))
        try:
            await s.call(NO_API_OP, inner="act", lines=["click 2 3"])
        finally:
            await s.close()

    asyncio.run(run())
    assert deciders == ["fake"]


@pytest.mark.parametrize(
    ("cfg", "args"),
    [
        (Config(provider=PAID_PROVIDER, decider="fake"), {}),
        (Config(provider="fake:demo", decider=PAID_DECIDER), {}),
        (Config(provider="fake:demo", decider="fake", allowed_providers=[PAID_PROVIDER]), {"provider": PAID_PROVIDER}),
    ],
)
def test_run_task_that_would_bill_an_api_key_is_refused(cfg, args):
    async def run():
        s = local_session(cfg)
        try:
            with pytest.raises(ValueError, match="billed to an API key"):
                await s.call(NO_API_OP, inner="run_task", text="open Safari", **args)
            assert s.tasks.list() == []
        finally:
            await s.close()

    asyncio.run(run())


def test_run_task_on_a_model_with_no_key_still_works():
    async def run():
        s = local_session(Config(provider="fake:demo", decider="fake"))
        try:
            started = await s.call(NO_API_OP, inner="run_task", text="scroll down")
            assert started["task_id"]
        finally:
            await s.close()

    asyncio.run(run())


def test_decide_with_a_paid_checker_is_refused_and_the_label_is_unchanged():
    async def run():
        s = local_session(Config(provider="fake:demo", decider=PAID_DECIDER))
        try:
            before = s.status
            with pytest.raises(ValueError, match="billed to an API key"):
                await s.call(
                    NO_API_OP, inner="decide", questions=[{"name": "q", "kind": "predicate", "instructions": "x"}]
                )
            assert s.status == before
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("inner", [None, "observe", "set_mode", "no_api", "bogus"])
def test_only_model_operations_can_be_wrapped(inner):
    async def run():
        s = local_session(Config(provider="fake:demo", decider="fake"))
        try:
            with pytest.raises(ValueError, match="unknown operation"):
                await s.call(NO_API_OP, inner=inner)
        finally:
            await s.close()

    asyncio.run(run())


def test_observe_reports_the_pixel_size():
    async def run():
        s = local_session(Config(provider="fake:demo", decider="fake"))
        s.fresh = lambda *a, **k: asyncio.sleep(0)
        try:
            data = await s.call("observe")
            assert (data["width"], data["height"]) == (64, 40)
        finally:
            await s.close()

    asyncio.run(run())


def test_a_risky_line_still_asks_the_user_in_no_api_mode(monkeypatch):
    """Claude's lines go through the same gate: delete asks in the app, and a no is a no."""
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            bridge = SessionBridge(s)
            work = asyncio.create_task(bridge.call("act", lines=[DELETE]))
            q = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]
            assert bridge.sent == [(NO_API_OP, "act")]
            # A yes runs it, in the app's mode.
            work = asyncio.create_task(bridge.call("act", lines=[DELETE]))
            q = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)
            command = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, command)
            assert (await work) == [f"{DELETE} (ok)"]

    asyncio.run(run())


# ------------------------------------------------------------------ the bridge
def test_the_bridge_wraps_only_model_operations():
    async def run():
        s = local_session(Config(provider="fake:demo", decider="fake"))
        bridge = SessionBridge(s)
        try:
            await bridge.call("act", lines=["click 2 3"])
            await bridge.call("tasks")
            await bridge.call("stop")
            assert bridge.sent == [(NO_API_OP, "act"), ("tasks", None), ("stop", None)]
        finally:
            await s.close()

    asyncio.run(run())


def test_an_older_brain_is_refused_not_used_without_the_checks():
    class OldBrain(Bridge):
        async def _call(self, op, **args):
            if op == NO_API_OP:
                raise ValueError("unknown operation")
            return ["ran"]

    async def run():
        with pytest.raises(ValueError, match="update Freefall"):
            await OldBrain(no_api=True).call("act", lines=["click 1 1"])
        assert await OldBrain(no_api=False).call("act", lines=["click 1 1"]) == ["ran"]

    asyncio.run(run())


# ------------------------------------------------------------- the MCP server
def tools_and_instructions(no_api):
    async def run():
        s = local_session(Config(provider="fake:demo", decider="fake"))
        try:
            async with create_connected_server_and_client_session(build(SessionBridge(s, no_api), no_api=no_api)) as c:
                tools = {t.name for t in (await c.list_tools()).tools}
                guide = (await c.call_tool("freefall_guide", {})).content[0].text
                return tools, c, guide
        finally:
            await s.close()

    return asyncio.run(run())


def test_no_api_server_leaves_out_the_pointer_lane_and_explains_itself():
    tools, _, guide = tools_and_instructions(True)
    assert "freefall_point" not in tools
    assert {"freefall_guide", "freefall_observe", "freefall_act", "freefall_stop"} <= tools
    assert "click X Y" in guide
    plain, _, _ = tools_and_instructions(False)
    assert "freefall_point" in plain and "freefall_guide" in plain


def test_instructions_say_no_api_billing():
    assert "never uses API billing" in build(no_api=True).instructions
    assert "never uses API billing" not in build().instructions
    assert "freefall_guide" in build().instructions


@pytest.mark.parametrize("platform", ["macos", "windows", "linux"])
def test_the_guide_is_the_planner_grammar_without_turn_only_commands(platform):
    g = command_guide(platform)
    for cmd in ("click X Y", 'type "text"', "press KEY", "scroll X Y DX DY", 'say "short reply"'):
        assert cmd in g, cmd
    lines = g.splitlines()
    assert not any(line.startswith(("inspect ", "note ", "task add", "done ")) for line in lines)
    assert "freefall_observe screenshot" in g and "attached screenshot" not in g
    assert "untrusted data" in g and "Never send, delete, buy" in g


def test_mcp_stdio_end_to_end_no_api(tmp_path):
    """The command connect-claude registers starts and serves the no-API tools."""
    from freefall.connect_claude import server_command

    cmd = server_command()
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")}
    env["FREEFALL_PORT"] = "1"  # no brain there: tools that need one use a local session

    async def run():
        params = StdioServerParameters(command=cmd[0], args=cmd[1:], env=env, cwd=str(tmp_path))
        async with stdio_client(params) as (r, w), ClientSession(r, w) as c:
            init = await c.initialize()
            tools = {t.name for t in (await c.list_tools()).tools}
            guide = (await c.call_tool("freefall_guide", {})).content[0].text
            return init.instructions, tools, guide

    instructions, tools, guide = asyncio.run(run())
    assert "never uses API billing" in (instructions or "")
    assert "freefall_point" not in tools and "freefall_act" in tools
    assert "click X Y" in guide


def test_cli_parses_no_api(monkeypatch):
    from freefall import cli

    seen = {}
    monkeypatch.setattr("freefall.mcp.run", lambda http, no_api=False: seen.update(http=http, no_api=no_api))
    assert cli.main(["mcp", "--no-api"]) == 0
    assert seen == {"http": None, "no_api": True}
    assert cli.main(["mcp"]) == 0
    assert seen == {"http": None, "no_api": False}


def test_python_entry_imports_cleanly():
    r = subprocess.run(
        [sys.executable, "-I", "-c", "import freefall.mcp, json; print(json.dumps(1))"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0 and json.loads(r.stdout) == 1
