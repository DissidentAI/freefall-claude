"""Claude plan (`claude-plan:`): Claude drives Freefall; Freefall plans nothing itself.

Anthropic lets only its own apps use a Claude Free, Pro, Max or Ultra plan
(code.claude.com/docs/en/legal-and-compliance), so Freefall never plans with
it. With this provider selected, Claude Desktop or Claude Code, signed in by
the user, plans on the user's plan and drives Freefall over MCP (`freefall
mcp --no-api`, set up with `freefall connect-claude`). Freefall's own planner
is then this stand-in: it calls no model and sends nothing anywhere, so it
needs no key, and the session is not held in dry run as with the Demo model:
Claude's lines run in the mode the user picked, through the safety gate.

Instant commands (scroll down, press return...) still run from push to talk,
since they never call a model (instant.py). Any other request is answered
with one sentence that says where to ask instead.
"""

from __future__ import annotations

from typing import AsyncIterator, Sequence

from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

VENDOR = "claude-plan"
MESSAGE = (
    'With your Claude plan, ask Claude in Claude Desktop or Claude Code, e.g. "Use Freefall to open Safari". '
    'Short commands like "scroll down" still work here. Connect Claude in Settings > Models.'
)


class ClaudePlanProvider:
    """Plans nothing: Claude, in Anthropic's own app, writes the lines over MCP."""

    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, model: str = ""):
        self.name = f"{VENDOR}:{model or 'default'}"
        self.timing = StreamTiming()

    async def warm(self) -> None:
        return None

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        raise ProviderError(MESSAGE)
        yield ""  # pragma: no cover  (makes this an async generator)


def create(model: str, config: object) -> ClaudePlanProvider:
    return ClaudePlanProvider(model)
