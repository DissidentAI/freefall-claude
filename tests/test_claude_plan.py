"""The Claude plan (`claude-plan:`), the app's "Use my Claude plan".

Claude Desktop or Claude Code plans on the user's Claude plan and drives
Freefall over MCP; Freefall's own planner is a stand-in that calls no model
and sends nothing. So it needs no key, the session keeps the mode the user
picked (it is not the scripted Demo), instant commands still run from push to
talk, and any other request is answered with where to ask instead, never
with "model call failed".
"""

from __future__ import annotations

import asyncio

import pytest

from freefall import cli
from freefall.config import Config
from freefall.providers import ProviderError, get_provider
from freefall.providers.claude_plan import MESSAGE
from freefall.safety import egress
from freefall.server.dispatch import scripted
from test_instant import NoNetwork, ack, client, send, until

SPEC = "claude-plan:default"


def test_the_provider_needs_no_key_and_calls_nothing():
    p = get_provider("claude-plan:", Config())
    assert p.name == "claude-plan:default" and p.coordinate_space == "pixels"
    assert get_provider(SPEC, Config()).name == SPEC
    assert cli._key_vendor(SPEC) is None
    assert egress.no_api_billing("provider", SPEC, Config())
    assert not scripted(SPEC)  # not the Demo model: the session is not held in dry run

    async def run():
        with pytest.raises(ProviderError) as err:
            async for _ in p.stream([]):
                pass
        return str(err.value)

    assert asyncio.run(run()) == MESSAGE
    assert len(MESSAGE) < 300  # shown whole in the overlay and History


def test_an_mcp_caller_may_name_it_when_it_is_the_users_choice():
    cfg = Config(provider=SPEC)
    assert egress.check("provider", SPEC, cfg) == SPEC


def test_instant_commands_still_run_in_the_picked_mode(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("background", provider=SPEC, decider="local") as (ws, s):
            await send(ws, "input.text.append", text="next tab")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press control+tab" and c["mode"] == "background"
            await ack(ws, c)
            assert (await until(ws, "task.updated", state="done"))["title"] == "next tab"

    asyncio.run(run())


def test_any_other_request_says_where_to_ask_without_a_model_error():
    async def run():
        async with client("background", provider=SPEC, decider="local") as (ws, s):
            await send(ws, "input.text.append", text="find the cheapest flight to Lisbon")
            err = await until(ws, "error")
            assert err["message"] == MESSAGE
            assert "failed" not in err["message"].lower()
            stopped = await until(ws, "task.updated", state="stopped")
            assert stopped["notes"] == [MESSAGE]
            await asyncio.wait_for(s.job, 3)

    asyncio.run(run())


def test_claude_drives_it_over_mcp_in_no_api_mode():
    """The point of the Claude plan: Claude's lines run in the picked mode,
    through the gate, with no key at all."""
    from freefall.server.session import NO_API_OP

    async def run():
        async with client("background", provider=SPEC, decider="local") as (ws, s):
            work = asyncio.create_task(s.call(NO_API_OP, inner="act", lines=["press control+tab"]))
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press control+tab" and c["mode"] == "background"
            await ack(ws, c)
            assert await work == ["press control+tab (ok)"]

    asyncio.run(run())
