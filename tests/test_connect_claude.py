"""`freefall connect-claude`: Claude Desktop or Claude Code drives Freefall on
the user's Claude plan, through `freefall mcp --no-api`.

It registers the server with Claude Code's own command (`claude mcp add-json
--scope user`) and merges it into Claude Desktop's MCP config, keeping every
other entry and a copy of the previous file. It never touches Claude's
sign-in: no credential file is read, and the CLI runs with a trimmed
environment, as for every other agent CLI (accounts.py).
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall import accounts, connect_claude as cc


def entry(python="/opt/freefall/python3"):
    return cc.server_entry(python, env={})


def test_server_entry_runs_this_python_isolated_in_no_api_mode():
    e = entry()
    assert e == {
        "type": "stdio",
        "command": "/opt/freefall/python3",
        "args": ["-I", "-m", "freefall.cli", "mcp", "--no-api"],
    }
    assert cc.server_command()[0] == sys.executable


def test_only_a_custom_brain_port_is_passed_on():
    assert cc.server_entry("/p", env={"FREEFALL_PORT": "9000", "OPENAI_API_KEY": "x"})["env"] == {
        "FREEFALL_PORT": "9000"
    }
    assert "env" not in cc.server_entry("/p", env={"FREEFALL_PORT": "nine", "ANTHROPIC_API_KEY": "x"})


def test_desktop_config_path_per_platform(tmp_path):
    assert (
        cc.desktop_config_path("darwin", tmp_path)
        == tmp_path / "Library/Application Support/Claude/claude_desktop_config.json"
    )
    assert cc.desktop_config_path("win32", tmp_path, {"APPDATA": str(tmp_path / "Roaming")}) == (
        tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json"
    )
    assert cc.desktop_config_path("win32", tmp_path, {}) is None
    assert cc.desktop_config_path("linux", tmp_path) is None


# ------------------------------------------------------------- Claude Desktop
def test_desktop_new_file(tmp_path):
    path = tmp_path / "Claude" / "claude_desktop_config.json"
    assert cc.desktop_state(path, entry()) == cc.MISSING
    assert cc.add_to_desktop(path, entry()) == cc.ADDED
    data = json.loads(path.read_text())
    assert data == {"mcpServers": {"freefall": {"command": "/opt/freefall/python3", "args": entry()["args"]}}}
    assert cc.desktop_state(path, entry()) == cc.PRESENT
    assert cc.add_to_desktop(path, entry()) == cc.PRESENT
    assert not list(path.parent.glob(".freefall-*"))  # no temporary file left


def test_desktop_keeps_everything_else_and_a_backup(tmp_path):
    path = tmp_path / "claude_desktop_config.json"
    before = {"mcpServers": {"other": {"command": "/bin/other"}}, "globalShortcut": "Alt+Space"}
    path.write_text(json.dumps(before))
    assert cc.add_to_desktop(path, entry()) == cc.ADDED
    data = json.loads(path.read_text())
    assert data["globalShortcut"] == "Alt+Space" and data["mcpServers"]["other"] == {"command": "/bin/other"}
    assert "freefall" in data["mcpServers"]
    backup = path.with_name(path.name + ".bak")
    assert json.loads(backup.read_text()) == before
    if os.name == "posix":
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600


def test_desktop_another_freefall_entry_needs_replace(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"mcpServers": {"freefall": {"command": "freefall", "args": ["mcp"]}}}))
    assert cc.desktop_state(path, entry()) == cc.DIFFERENT
    assert cc.add_to_desktop(path, entry()) == cc.DIFFERENT
    assert json.loads(path.read_text())["mcpServers"]["freefall"]["command"] == "freefall"  # untouched
    assert cc.add_to_desktop(path, entry(), replace=True) == cc.REPLACED
    assert json.loads(path.read_text())["mcpServers"]["freefall"]["args"][-1] == "--no-api"


@pytest.mark.parametrize("text", ["{not json", "[1, 2]", '{"mcpServers": []}'])
def test_desktop_invalid_config_is_left_alone(tmp_path, text):
    path = tmp_path / "c.json"
    path.write_text(text)
    assert cc.add_to_desktop(path, entry()) == cc.INVALID
    assert path.read_text() == text
    assert not path.with_name("c.json.bak").exists()


def test_desktop_unsupported():
    assert cc.add_to_desktop(None, entry()) == cc.UNSUPPORTED
    assert cc.desktop_state(None, entry()) == cc.UNSUPPORTED


# ---------------------------------------------------------------- Claude Code
class FakeClaude:
    """Answers `claude ...` commands; records each argv."""

    def __init__(self, registered=False, fail=()):
        self.registered = registered
        self.fail = set(fail)
        self.calls: list[list[str]] = []

    def __call__(self, argv):
        self.calls.append(argv)
        sub = tuple(argv[1:3])
        if sub in self.fail:
            return None if "none" in self.fail else (1, "error")
        if sub == ("mcp", "get"):
            return (0, "freefall: ...") if self.registered else (1, "No MCP server named freefall")
        if sub == ("mcp", "remove"):
            self.registered = False
            return (0, "")
        if sub == ("mcp", "add-json"):
            self.registered = True
            return (0, "Added")
        if sub == ("auth", "status"):
            return (0, '{"loggedIn": true}')
        return (9, "")


def test_code_add_uses_the_cli_own_command_with_user_scope():
    fake = FakeClaude()
    code = cc.ClaudeCode("/usr/local/bin/claude", fake)
    assert code.add(entry()) == cc.ADDED
    assert fake.calls[0] == ["/usr/local/bin/claude", "mcp", "get", "freefall"]
    add = fake.calls[1]
    assert add[:6] == ["/usr/local/bin/claude", "mcp", "add-json", "--scope", "user", "freefall"]
    assert json.loads(add[6]) == entry()


def test_code_existing_entry_is_kept_unless_replace():
    fake = FakeClaude(registered=True)
    code = cc.ClaudeCode("/c", fake)
    assert code.add(entry()) == cc.PRESENT
    assert [c[1:3] for c in fake.calls] == [["mcp", "get"]]
    assert code.add(entry(), replace=True) == cc.REPLACED
    assert [c[1:3] for c in fake.calls[1:]] == [["mcp", "get"], ["mcp", "remove"], ["mcp", "add-json"]]
    assert fake.calls[2][3:5] == ["--scope", "user"]


@pytest.mark.parametrize("fail", [{("mcp", "get"), "none"}, {("mcp", "add-json")}])
def test_code_failures_are_reported(fail):
    assert cc.ClaudeCode("/c", FakeClaude(fail=fail)).add(entry()) == cc.FAILED


def test_code_missing_cli():
    code = cc.ClaudeCode(None, FakeClaude())
    assert code.add(entry()) == cc.NO_CLI
    assert code.signed_in() == accounts.MISSING
    assert code.registered() is None


def test_code_runs_with_a_trimmed_environment(tmp_path):
    """The real runner: the CLI gets no API key or token variable and runs from the home folder."""
    if os.name != "posix":
        pytest.skip("POSIX shell script")
    home = tmp_path / "home"
    (home / ".local/bin").mkdir(parents=True)
    os.chmod(tmp_path, 0o755)
    os.chmod(home, 0o755)
    out = tmp_path / "seen.txt"
    exe = home / ".local/bin/claude"
    exe.write_text(
        "#!/bin/sh\n"
        f'echo "$PWD|${{ANTHROPIC_API_KEY:-}}|${{CLAUDE_CODE_OAUTH_TOKEN:-}}|$*" >> {out}\n'
        "echo '{\"loggedIn\": true}'\n"
    )
    exe.chmod(0o755)
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "ANTHROPIC_API_KEY": "sk-x", "CLAUDE_CODE_OAUTH_TOKEN": "t"}
    code = cc.ClaudeCode.find(env, home)
    assert code.exe == str(exe)
    assert code.signed_in() == accounts.SIGNED_IN
    assert code.registered() is True
    for line in out.read_text().splitlines():
        cwd, key, token, args = line.split("|")
        assert Path(cwd).resolve() == home.resolve() and key == "" and token == ""
    assert out.read_text().splitlines()[-1].endswith("|mcp get freefall")


# ----------------------------------------------------------------------- CLI
def run_main(monkeypatch, capsys, argv, code=None, desktop=None, importable=True):
    monkeypatch.setattr(cc.ClaudeCode, "find", classmethod(lambda cls: code or cc.ClaudeCode(None)))
    monkeypatch.setattr(cc, "desktop_config_path", lambda: desktop)
    monkeypatch.setattr(cc, "importable", lambda python: importable)
    from freefall import cli

    rc = cli.main(["connect-claude", *argv])
    return rc, capsys.readouterr().out


def test_cli_report_changes_nothing(monkeypatch, capsys, tmp_path):
    fake = FakeClaude()
    path = tmp_path / "c.json"
    rc, out = run_main(monkeypatch, capsys, ["--json"], cc.ClaudeCode("/c", fake), path)
    state = json.loads(out)
    assert rc == 0 and state["claude_code"] == {"cli": "found", "signed_in": "signed-in", "freefall": "missing"}
    assert state["claude_desktop"]["freefall"] == "missing"
    assert not path.exists()
    assert all(c[1:3] in (["auth", "status"], ["mcp", "get"]) for c in fake.calls)


def test_cli_sets_up_both(monkeypatch, capsys, tmp_path):
    fake = FakeClaude()
    path = tmp_path / "c.json"
    rc, out = run_main(monkeypatch, capsys, ["--code", "--desktop", "--json"], cc.ClaudeCode("/c", fake), path)
    assert rc == 0 and json.loads(out) == {"claude_code": "added", "claude_desktop": "added"}
    assert json.loads(path.read_text())["mcpServers"]["freefall"]["args"][-1] == "--no-api"


def test_cli_refuses_when_the_python_cannot_start_freefall(monkeypatch, capsys, tmp_path):
    fake = FakeClaude()
    path = tmp_path / "c.json"
    rc, out = run_main(monkeypatch, capsys, ["--code", "--desktop"], cc.ClaudeCode("/c", fake), path, importable=False)
    assert rc == 1 and "cannot import Freefall" in out
    assert not path.exists() and fake.calls == []


def test_cli_failure_exit_code(monkeypatch, capsys):
    rc, out = run_main(monkeypatch, capsys, ["--code"])
    assert rc == 1 and "Claude Code: not found" in out


def test_importable_real_python():
    assert cc.importable(sys.executable)
    assert not cc.importable(sys.executable, run=lambda argv: SimpleNamespace(returncode=1))


def test_claude_desktop_app_is_found_where_it_installs(tmp_path):
    mac = cc.desktop_app_paths("darwin", tmp_path)
    assert mac == [Path("/Applications/Claude.app"), tmp_path / "Applications/Claude.app"]
    assert not cc.desktop_installed([tmp_path / "Applications/Claude.app"])
    (tmp_path / "Applications/Claude.app").mkdir(parents=True)
    assert cc.desktop_installed(mac)
    win = cc.desktop_app_paths("win32", tmp_path, {"LOCALAPPDATA": str(tmp_path)})
    assert win == [tmp_path / "AnthropicClaude" / "claude.exe"]
    assert cc.desktop_app_paths("linux", tmp_path) == []


def test_the_report_says_whether_claude_desktop_is_installed(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cc, "desktop_app_paths", lambda: [tmp_path])
    rc, out = run_main(monkeypatch, capsys, ["--json"], cc.ClaudeCode("/c", FakeClaude()), tmp_path / "c.json")
    assert json.loads(out)["claude_desktop"]["app"] == "found"
    monkeypatch.setattr(cc, "desktop_app_paths", lambda: [tmp_path / "nothing"])
    rc, out = run_main(monkeypatch, capsys, ["--json"], cc.ClaudeCode("/c", FakeClaude()), tmp_path / "c.json")
    assert json.loads(out)["claude_desktop"]["app"] == "missing"
