"""Let Claude drive Freefall, on the user's Claude plan, with no API key.

Anthropic lets only its own apps use a Claude Free, Pro, Max or Ultra plan:
"Anthropic does not permit third-party developers to offer Claude.ai login
into their own applications, or to route requests through Free, Pro, Max, or
Ultra plan credentials on behalf of their users"
(https://code.claude.com/docs/en/legal-and-compliance). So Freefall never
signs in to Claude and never runs Claude as its own planner.

The other direction is ordinary use of Anthropic's apps: Claude Desktop or
Claude Code, signed in by the user through Anthropic's own sign-in, plans on
the user's plan and calls Freefall's MCP tools. Freefall then needs no key:
it shows Claude the screen (freefall_observe) and runs the lines Claude
writes (freefall_act) through its safety gate, in the mode the user picked.
The server is registered as `freefall mcp --no-api`, so the brain also
refuses any tool call that would plan or judge with a model billed to an API
key (server/session.py, NO_API_OP).

`freefall connect-claude` with no flag only reports. `--code` registers the
server with the user's Claude Code (`claude mcp add-json --scope user`, the
CLI's own command); `--desktop` adds it to Claude Desktop's MCP config file
(the file its Settings > Developer > Edit Config opens), keeping a copy of
the previous file. Neither reads or touches Claude's sign-in: the `claude`
CLI is found and run as in accounts.py (trusted path, trimmed environment,
home folder), and its output is reduced to a category.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

from . import accounts
from .providers import chatgpt

SERVER_NAME = "freefall"
CLAUDE = next(c for c in accounts.CLIS if c.id == "claude")
TIMEOUT = 30.0  # seconds for one `claude mcp ...` command (Node starts slowly)

# Outcomes, one word each, for the app and for tests.
ADDED, REPLACED, PRESENT, DIFFERENT, MISSING, UNSUPPORTED, FAILED, INVALID = (
    "added",
    "replaced",
    "present",
    "different",
    "missing",
    "unsupported",
    "failed",
    "invalid-config",
)
NO_CLI = "no-cli"


def server_command(python: str | None = None) -> list[str]:
    """The command Claude starts: this install's own Python, isolated (-I: no
    PYTHONPATH, no user site folder, not the current folder), in no-API mode."""
    return [python or sys.executable, "-I", "-m", "freefall.cli", "mcp", "--no-api"]


def server_entry(python: str | None = None, env: Mapping[str, str] | None = None) -> dict:
    """The MCP server entry, as Claude Code and Claude Desktop write it."""
    env = os.environ if env is None else env
    cmd = server_command(python)
    entry: dict = {"type": "stdio", "command": cmd[0], "args": cmd[1:]}
    port = env.get("FREEFALL_PORT", "").strip()
    if port.isdigit():
        # The MCP server finds the app's brain by its port (mcp.Bridge); a
        # non-default port must reach it. Nothing else of this environment does.
        entry["env"] = {"FREEFALL_PORT": port}
    return entry


def importable(python: str, run: Callable[..., subprocess.CompletedProcess | None] | None = None) -> bool:
    """True when `python -I` can import Freefall, so the entry would start."""
    argv = [python, "-I", "-c", "import freefall.mcp"]
    if run is not None:
        r = run(argv)
    else:
        try:
            r = subprocess.run(argv, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return False
    return r is not None and r.returncode == 0


# ---------------------------------------------------------------- Claude Code
def _run_claude(argv: list[str], env: dict[str, str] | None = None, home: Path | None = None) -> tuple[int, str] | None:
    """Run the user's `claude` with a trimmed environment (no API keys, no
    token variables) from the home folder, where no project config applies.
    (exit code, output) or None. The output is never printed."""
    env = dict(os.environ if env is None else env)
    home = home or Path.home()
    child = chatgpt.child_env(argv[0], env, home)
    child.update({k: env[k] for k in accounts._CONFIG_VARS if k in env})
    return accounts.run_status(argv, child, str(home), TIMEOUT)


@dataclass
class ClaudeCode:
    """The user's Claude Code, found as accounts.py finds it."""

    exe: str | None
    run: Callable[[list[str]], tuple[int, str] | None] = field(default=_run_claude)

    @classmethod
    def find(cls, env: dict[str, str] | None = None, home: Path | None = None) -> "ClaudeCode":
        exe = accounts.find(CLAUDE, env, home)
        return cls(exe, lambda argv: _run_claude(argv, env, home))

    def signed_in(self) -> str:
        """accounts' category for `claude auth status`."""
        if not self.exe:
            return accounts.MISSING
        r = self.run([self.exe, *CLAUDE.args])
        return accounts.TIMED_OUT if r is None else CLAUDE.classify(*r)

    def registered(self) -> bool | None:
        """Whether Claude Code has a server named freefall (None: no answer).
        Run from the home folder, which Claude Code does not trust as a
        project, so a user-scope stdio server is not started to check it."""
        if not self.exe:
            return None
        r = self.run([self.exe, "mcp", "get", SERVER_NAME])
        if r is None:
            return None
        return r[0] == 0

    def add(self, entry: dict, replace: bool = False) -> str:
        if not self.exe:
            return NO_CLI
        state = self.registered()
        if state is None:
            return FAILED
        if state and not replace:
            return PRESENT
        if state:
            r = self.run([self.exe, "mcp", "remove", "--scope", "user", SERVER_NAME])
            if r is None or r[0] != 0:
                return FAILED
        r = self.run([self.exe, "mcp", "add-json", "--scope", "user", SERVER_NAME, json.dumps(entry)])
        if r is None or r[0] != 0:
            return FAILED
        return REPLACED if state else ADDED


# -------------------------------------------------------------- Claude Desktop
def desktop_config_path(
    platform: str = sys.platform, home: Path | None = None, env: Mapping[str, str] | None = None
) -> Path | None:
    """Claude Desktop's MCP config file, or None where there is no Claude Desktop."""
    home = home or Path.home()
    env = os.environ if env is None else env
    if platform == "darwin":
        return home / "Library/Application Support/Claude/claude_desktop_config.json"
    if platform == "win32" and env.get("APPDATA"):
        return Path(env["APPDATA"]) / "Claude" / "claude_desktop_config.json"
    return None


def desktop_app_paths(
    platform: str = sys.platform, home: Path | None = None, env: Mapping[str, str] | None = None
) -> list[Path]:
    """Where Claude Desktop is usually installed (empty where there is none)."""
    home = home or Path.home()
    env = os.environ if env is None else env
    if platform == "darwin":
        return [Path("/Applications/Claude.app"), home / "Applications/Claude.app"]
    if platform == "win32" and env.get("LOCALAPPDATA"):
        return [Path(env["LOCALAPPDATA"]) / "AnthropicClaude" / "claude.exe"]
    return []


def desktop_installed(paths: list[Path]) -> bool:
    return any(p.exists() for p in paths)


def desktop_state(path: Path | None, entry: dict) -> str:
    """present (same entry), different (another freefall entry), missing, invalid-config or unsupported."""
    if path is None:
        return UNSUPPORTED
    data = _read_json(path)
    if data is None:
        return INVALID
    current = (data.get("mcpServers") or {}).get(SERVER_NAME) if isinstance(data.get("mcpServers"), dict) else None
    if current is None:
        return MISSING
    return PRESENT if _desktop_entry(entry) == current else DIFFERENT


def _desktop_entry(entry: dict) -> dict:
    """Claude Desktop's format: command, args and env, no type."""
    return {k: v for k, v in entry.items() if k != "type"}


def _read_json(path: Path) -> dict | None:
    """The config as a dict; {} when the file does not exist; None when it is not a JSON object."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def add_to_desktop(path: Path | None, entry: dict, replace: bool = False) -> str:
    """Merge the freefall entry into Claude Desktop's config: every other
    server and setting is kept as it is, the previous file is copied to
    `<name>.bak`, and the new file replaces it in one step (written next to it
    first). A file that is not a JSON object is left alone."""
    if path is None:
        return UNSUPPORTED
    data = _read_json(path)
    if data is None:
        return INVALID
    servers = data.get("mcpServers", {})
    if not isinstance(servers, dict):
        return INVALID
    new = _desktop_entry(entry)
    existed = SERVER_NAME in servers
    if existed and servers[SERVER_NAME] == new:
        return PRESENT
    if existed and not replace:
        return DIFFERENT
    servers[SERVER_NAME] = new
    data["mcpServers"] = servers
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            backup = path.with_name(path.name + ".bak")
            backup.write_bytes(path.read_bytes())
            os.chmod(backup, 0o600)
        fd, tmp = tempfile.mkstemp(prefix=".freefall-", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.write("\n")
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError:
        return FAILED
    return REPLACED if existed else ADDED


# ------------------------------------------------------------------------ CLI
WORDS = {
    ADDED: "added",
    REPLACED: "replaced",
    PRESENT: "already set up",
    DIFFERENT: "has another freefall entry (run again with --replace to use this install)",
    MISSING: "not set up",
    UNSUPPORTED: "no Claude Desktop on this system",
    FAILED: "could not be changed",
    INVALID: "its config file is not valid JSON; fix or remove it first",
    NO_CLI: "not found: install Claude Code (code.claude.com), then run claude auth login",
}


def report(code: ClaudeCode, desktop: Path | None, entry: dict) -> dict:
    signed = code.signed_in()
    reg = code.registered() if code.exe else None
    return {
        "claude_code": {
            "cli": "found" if code.exe else "missing",
            "signed_in": signed,
            "freefall": NO_CLI if not code.exe else (PRESENT if reg else MISSING if reg is False else FAILED),
        },
        "claude_desktop": {
            "app": "found" if desktop_installed(desktop_app_paths()) else "missing",
            "config": str(desktop) if desktop else None,
            "freefall": desktop_state(desktop, entry),
        },
        "server": entry,
    }


def main(args) -> int:
    entry = server_entry()
    code = ClaudeCode.find()
    desktop = desktop_config_path()
    out: dict = {}
    if args.code or args.desktop:
        if not importable(entry["command"]):
            msg = f"{entry['command']} -I cannot import Freefall, so Claude could not start it"
            print(json.dumps({"error": msg}) if args.json else f"error: {msg}")
            return 1
    if args.code:
        out["claude_code"] = code.add(entry, args.replace)
    if args.desktop:
        out["claude_desktop"] = add_to_desktop(desktop, entry, args.replace)
    if not out:
        state = report(code, desktop, entry)
        if args.json:
            print(json.dumps(state))
            return 0
        cc = state["claude_code"]
        signed = {accounts.SIGNED_IN: "signed in", accounts.SIGNED_OUT: "not signed in (run: claude auth login)"}
        print(
            f"Claude Code: {'not found' if cc['cli'] == 'missing' else signed.get(cc['signed_in'], cc['signed_in'])}"
            + (f"; Freefall {WORDS[cc['freefall']]}" if cc["cli"] == "found" else "")
        )
        desk = state["claude_desktop"]["freefall"]
        app = "" if state["claude_desktop"]["app"] == "found" else "not installed (claude.ai/download); "
        print(
            "Claude Desktop: "
            + ("not available on this system" if desk == UNSUPPORTED else f"{app}Freefall {WORDS[desk]}")
        )
        print("\nSet up: freefall connect-claude --code   (Claude Code)")
        print("        freefall connect-claude --desktop  (Claude Desktop, then quit and reopen it)")
        print("\nThe server entry, for any other MCP client:")
        print(json.dumps({"mcpServers": {SERVER_NAME: _desktop_entry(entry)}}, indent=2))
        return 0
    if args.json:
        print(json.dumps(out))
    else:
        for where, state in out.items():
            print(f"{'Claude Code' if where == 'claude_code' else 'Claude Desktop'}: {WORDS[state]}")
        if out.get("claude_desktop") in (ADDED, REPLACED):
            print("Quit and reopen Claude Desktop to load Freefall.")
    return 0 if all(v in (ADDED, REPLACED, PRESENT) for v in out.values()) else 1
