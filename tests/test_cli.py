"""Unit tests for shx CLI, Typer commands, and rich UI interactions."""

import io
from typer.testing import CliRunner
from rich.console import Console

import shx
from shx.cli import app
from shx.core.safety.rules import RiskReport, RiskLevel
from shx.ui.console import prompt_action, render_safety_report
from shx.llm.client import LLMClient

runner = CliRunner()


def test_cli_version():
    res1 = runner.invoke(app, ["--version"])
    assert res1.exit_code == 0
    assert f"shx version {shx.__version__}" in res1.stdout

    res2 = runner.invoke(app, ["-V"])
    assert res2.exit_code == 0
    assert f"shx version {shx.__version__}" in res2.stdout


def test_cli_help_flags():
    res1 = runner.invoke(app, ["-h"])
    assert res1.exit_code == 0
    assert "Usage:" in res1.stdout

    res2 = runner.invoke(app, ["--help"])
    assert res2.exit_code == 0
    assert "Usage:" in res2.stdout


def test_unquoted_check_and_explain():
    res_check = runner.invoke(app, ["check", "rm", "-rf", "/"])
    assert res_check.exit_code == 0
    assert "CRITICAL" in res_check.stdout

    res_explain = runner.invoke(app, ["explain", "tar", "-xzvf", "a.tgz"])
    # Offline table should be rendered even without active LLM call
    assert "Extract" in res_explain.stdout or res_explain.exit_code == 0


def test_config_invalid_provider_no_wizard():
    res = runner.invoke(app, ["config", "--provider", "invalid_provider"])
    assert res.exit_code != 0
    assert "Unsupported provider" in res.stdout
    assert "shx Interactive Setup" not in res.stdout


def test_config_reject_anthropic():
    res = runner.invoke(app, ["config", "--provider", "anthropic"])
    assert res.exit_code != 0
    assert "Unsupported provider" in res.stdout


def test_config_invalid_key_format():
    res = runner.invoke(app, ["config", "--set-key", "invalid_key_format"])
    assert res.exit_code != 0
    assert "Invalid format" in res.stdout
    assert "shx Interactive Setup" not in res.stdout


def test_config_flags_roundtrip(tmp_path, monkeypatch):
    test_cfg = tmp_path / "cfg.json"
    monkeypatch.setenv("SHX_CONFIG_PATH", str(test_cfg))

    r1 = runner.invoke(app, ["config", "--no-confirm", "--no-strict-safety", "--auto-copy"])
    assert r1.exit_code == 0

    r2 = runner.invoke(app, ["config", "--show"])
    assert r2.exit_code == 0
    assert "Require Confirmation" in r2.stdout
    assert "False" in r2.stdout
    assert "Strict Safety" in r2.stdout
    assert "Auto-copy Clipboard" in r2.stdout


def test_prompt_action_defaults(monkeypatch):
    import importlib
    console_module = importlib.import_module("shx.ui.console")

    # Empty input on SAFE report returns 'e' (Execute)
    safe_rep = RiskReport(command="ls", level=RiskLevel.SAFE)
    monkeypatch.setattr(console_module.console, "input", lambda prompt: "")
    assert prompt_action(safe_rep) == "e"

    # Empty input on DANGEROUS report returns 'a' (Abort)
    dang_rep = RiskReport(command="rm -r ./build", level=RiskLevel.DANGEROUS)
    assert prompt_action(dang_rep) == "a"

    # Empty input on CRITICAL/BLOCKED report returns 'a' (Abort)
    crit_rep = RiskReport(command="rm -rf /", level=RiskLevel.CRITICAL, is_blocked=True)
    assert prompt_action(crit_rep) == "a"


def test_markup_injection_escaping(monkeypatch):
    buf = io.StringIO()
    test_console = Console(file=buf, record=True)
    import importlib
    console_module = importlib.import_module("shx.ui.console")
    monkeypatch.setattr(console_module, "console", test_console)

    rep = RiskReport(command="ls [a-z]*.txt [/tmp]", level=RiskLevel.SAFE)
    render_safety_report(rep)
    out = buf.getvalue()
    assert "[a-z]*.txt" in out
    assert "[/tmp]" in out


def test_explain_llm_failure(monkeypatch):
    def fake_explain(*args, **kwargs):
        raise ValueError("Network timeout")

    monkeypatch.setattr(LLMClient, "explain", fake_explain)

    # When explaining error text, skip flags and fail on LLM error
    res_err = runner.invoke(app, ["explain", "--error", "segmentation fault (core dumped)"])
    assert res_err.exit_code != 0
    assert "Error explaining target" in res_err.stdout

    # When explaining command with local flags, show local table and warning
    res_local = runner.invoke(app, ["explain", "tar -xzvf a.tgz"])
    assert "Warning: AI explanation unavailable" in res_local.stdout


def test_cli_init_command():
    res_zsh = runner.invoke(app, ["init", "zsh"])
    assert res_zsh.exit_code == 0
    assert "shx()" in res_zsh.stdout
    assert 'eval "$cmd"' in res_zsh.stdout

    res_bash = runner.invoke(app, ["init", "bash"])
    assert res_bash.exit_code == 0
    assert "history -s" in res_bash.stdout


def test_cli_setup_command(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    res = runner.invoke(app, ["setup"])
    assert res.exit_code == 0
    assert "Successfully installed shell integration" in res.stdout or "already installed" in res.stdout


def test_cli_run_handoff_with_shx_cmd_file(tmp_path, monkeypatch):
    from shx.llm.client import CommandSuggestion

    cmd_file = tmp_path / "cmd_handoff.txt"
    monkeypatch.setenv("SHX_CMD_FILE", str(cmd_file))

    def fake_translate(*args, **kwargs):
        return CommandSuggestion(
            command="cd ~/CodeForces",
            summary="Navigate to CodeForces",
            flags_breakdown=[],
        )

    monkeypatch.setattr(LLMClient, "translate", fake_translate)
    res = runner.invoke(app, ["run", "navigate into CodeForces folder"], input="e\n")
    assert res.exit_code == 0
    assert cmd_file.exists()
    assert cmd_file.read_text(encoding="utf-8") == "cd ~/CodeForces"


def test_cli_run_standalone_cd_warning(monkeypatch):
    from shx.llm.client import CommandSuggestion

    monkeypatch.delenv("SHX_CMD_FILE", raising=False)

    def fake_translate(*args, **kwargs):
        return CommandSuggestion(
            command="cd ~/CodeForces",
            summary="Navigate to CodeForces",
            flags_breakdown=[],
        )

    monkeypatch.setattr(LLMClient, "translate", fake_translate)
    res = runner.invoke(app, ["run", "navigate into CodeForces folder"], input="e\n")
    assert res.exit_code == 0
    assert "Shell Navigation Notice" in res.stdout
    assert "shx init --install" in res.stdout


def test_cli_fix_command_explicit(monkeypatch):
    from shx.llm.client import CommandSuggestion

    def fake_fix(*args, **kwargs):
        assert kwargs.get("failed_command") == "git push origin main"
        return CommandSuggestion(
            command="git pull --rebase && git push origin main",
            summary="Rebase and retry push",
            flags_breakdown=[],
        )

    monkeypatch.setattr(LLMClient, "fix", fake_fix)
    res = runner.invoke(app, ["fix", "git push origin main"], input="a\n")
    assert res.exit_code == 0
    assert "Diagnosing failed command:" in res.stdout
    assert "git push origin main" in res.stdout
    assert "Fix: Rebase and retry push" in res.stdout


def test_cli_fix_command_auto_detect(monkeypatch):
    from shx.llm.client import CommandSuggestion

    monkeypatch.setenv("SHX_LAST_COMMAND", "python -m http.server 8080")
    monkeypatch.setenv("SHX_LAST_EXIT", "1")
    monkeypatch.setenv("SHX_LAST_ERROR", "OSError: [Errno 48] Address already in use")

    def fake_fix(*args, **kwargs):
        assert "http.server" in kwargs.get("failed_command")
        return CommandSuggestion(
            command="python -m http.server 8081",
            summary="Use port 8081 instead",
            flags_breakdown=[],
        )

    monkeypatch.setattr(LLMClient, "fix", fake_fix)
    res = runner.invoke(app, ["fix"], input="a\n")
    assert res.exit_code == 0
    assert "python -m http.server 8080" in res.stdout
    assert "Exit code: 1" in res.stdout
    assert "Fix: Use port 8081 instead" in res.stdout


def test_cli_fix_no_error_detected(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.delenv("SHX_LAST_COMMAND", raising=False)
    monkeypatch.delenv("SHX_LAST_EXIT", raising=False)
    monkeypatch.delenv("SHX_LAST_ERROR", raising=False)
    monkeypatch.setenv("SHX_HISTORY_FILE", str(tmp_path / "history.log"))

    res = runner.invoke(app, ["fix"])
    assert res.exit_code != 0
    assert "No failed command or error detected" in res.stdout


def test_cli_main_bang_shortcut(monkeypatch):
    import sys
    import pytest
    from shx.cli import main

    monkeypatch.setattr(sys, "argv", ["shx", "!"])
    monkeypatch.setenv("SHX_LAST_COMMAND", "cargo build")

    called = False

    def fake_handle_fix(*args, **kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr("shx.cli._handle_fix", fake_handle_fix)
    with pytest.raises(SystemExit):
        main()
    assert called is True


def test_cli_run_simulate_action(tmp_path, monkeypatch):
    from shx.llm.client import CommandSuggestion

    cache_db = tmp_path / "cache.sqlite"
    monkeypatch.setenv("SHX_CACHE_PATH", str(cache_db))

    f1 = tmp_path / "cache1.tmp"
    f2 = tmp_path / "cache2.tmp"
    f1.write_text("test1")
    f2.write_text("test2")

    def fake_translate(*args, **kwargs):
        return CommandSuggestion(
            command=f"rm {f1} {f2}",
            summary="Delete temporary cache files",
            flags_breakdown=[],
        )

    monkeypatch.setattr(LLMClient, "translate", fake_translate)

    # Input 's' (simulate) followed by 'a' (abort)
    res = runner.invoke(app, ["run", "delete cache"], input="s\na\n")
    assert res.exit_code == 0
    assert "Blast Radius Dry-Run Simulation" in res.stdout
    assert "cache1.tmp" in res.stdout
    assert "cache2.tmp" in res.stdout
    assert "Affects: 2 files" in res.stdout

    # Verify dry-run safety
    assert f1.exists()
    assert f2.exists()


def test_cli_alias_command(tmp_path, monkeypatch):
    mock_rc = tmp_path / ".zshrc"
    monkeypatch.setenv("SHX_SHELL_RC_PATH", str(mock_rc))

    res = runner.invoke(app, ["alias", "my-clean", "docker system prune -af"])
    assert res.exit_code == 0
    assert "Permanently added alias 'my-clean'" in res.stdout
    assert "alias my-clean='docker system prune -af'" in mock_rc.read_text(encoding="utf-8")


def test_cli_run_alias_prompt_action(tmp_path, monkeypatch):
    from shx.llm.client import CommandSuggestion

    mock_rc = tmp_path / ".zshrc"
    monkeypatch.setenv("SHX_SHELL_RC_PATH", str(mock_rc))
    monkeypatch.setenv("SHX_CACHE_PATH", str(tmp_path / "cache.sqlite"))

    def fake_translate(*args, **kwargs):
        return CommandSuggestion(
            command="docker system prune -af --volumes",
            summary="Clean docker",
            flags_breakdown=[],
        )

    monkeypatch.setattr(LLMClient, "translate", fake_translate)

    # User types 'al' (alias), enters alias name 'dclean', then 'a' (abort)
    res = runner.invoke(app, ["run", "clean docker"], input="al\ndclean\na\n")
    assert res.exit_code == 0
    assert "Permanently added alias 'dclean'" in res.stdout
    assert "alias dclean='docker system prune -af --volumes'" in mock_rc.read_text(encoding="utf-8")


def test_cli_aliases_and_unalias_commands(tmp_path, monkeypatch):
    mock_rc = tmp_path / ".zshrc"
    mock_bin = tmp_path / "bin"
    mock_cache = tmp_path / "cache.sqlite"
    mock_bin.mkdir()
    monkeypatch.setenv("SHX_SHELL_RC_PATH", str(mock_rc))
    monkeypatch.setenv("SHX_LOCAL_BIN_DIR", str(mock_bin))
    monkeypatch.setenv("SHX_CACHE_PATH", str(mock_cache))

    # Empty list
    res_empty = runner.invoke(app, ["aliases"])
    assert res_empty.exit_code == 0
    assert "No shx aliases found" in res_empty.stdout

    # Create alias
    res_create = runner.invoke(app, ["alias", "my-dclean", "docker system prune"])
    assert res_create.exit_code == 0
    assert "Permanently added alias 'my-dclean'" in res_create.stdout

    # View via `shx aliases`
    res_list = runner.invoke(app, ["aliases"])
    assert res_list.exit_code == 0
    assert "Shell Alias Library" in res_list.stdout
    assert "my-dclean" in res_list.stdout
    assert "docker system prune" in res_list.stdout

    # View via `shx alias` (no arguments)
    res_alias_noarg = runner.invoke(app, ["alias"])
    assert res_alias_noarg.exit_code == 0
    assert "Shell Alias Library" in res_alias_noarg.stdout
    assert "my-dclean" in res_alias_noarg.stdout

    # Delete alias via `shx unalias`
    res_unalias = runner.invoke(app, ["unalias", "my-dclean"])
    assert res_unalias.exit_code == 0
    assert "Successfully removed alias 'my-dclean'" in res_unalias.stdout

    # View again - should be empty
    res_after = runner.invoke(app, ["aliases"])
    assert "No shx aliases found" in res_after.stdout


def test_cli_commit_command(tmp_path, monkeypatch):
    import subprocess
    from shx.llm.client import CommitMessage

    subprocess.run(["git", "init"], cwd=tmp_path, check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)

    monkeypatch.chdir(tmp_path)

    # 1. Clean working tree
    res_clean = runner.invoke(app, ["commit"])
    assert res_clean.exit_code == 0
    assert "Working tree clean" in res_clean.stdout

    # Create and stage a file
    f = tmp_path / "cache.py"
    f.write_text("class Cache:\n    pass\n")

    def fake_commit_message(*args, **kwargs):
        return CommitMessage(
            title="feat(cache): implement sqlite cache engine",
            body=["Add Cache class", "Initialize sqlite connection"],
        )

    monkeypatch.setattr(LLMClient, "generate_commit_message", fake_commit_message)

    # 2. Dry run with --all
    res_dry = runner.invoke(app, ["commit", "-a", "--dry-run"])
    assert res_dry.exit_code == 0
    assert "feat(cache): implement sqlite cache engine" in res_dry.stdout
    assert "Add Cache class" in res_dry.stdout
    assert "Dry run complete" in res_dry.stdout

    # 3. Real commit with confirmation (default 'c' / enter)
    res_commit = runner.invoke(app, ["commit", "-a"], input="c\n")
    assert res_commit.exit_code == 0
    assert "Committed successfully" in res_commit.stdout

    # Verify git log
    log_out = subprocess.run(["git", "log", "-n1", "--oneline"], cwd=tmp_path, capture_output=True, text=True).stdout
    assert "feat(cache): implement sqlite cache engine" in log_out


def test_cli_conflict_command(tmp_path, monkeypatch):
    import subprocess
    from shx.llm.client import ConflictResolution

    subprocess.run(["git", "init"], cwd=tmp_path, check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)

    monkeypatch.chdir(tmp_path)

    # 1. When no conflicts exist
    res_none = runner.invoke(app, ["conflict"])
    assert res_none.exit_code == 0
    assert "No merge conflicts detected" in res_none.stdout

    # 2. Create a conflicted file
    cf = tmp_path / "app.py"
    cf.write_text(
        "def main():\n"
        "<<<<<<< HEAD\n"
        "    port = 8000\n"
        "=======\n"
        "    port = 9000\n"
        ">>>>>>> feature/port\n"
        "    return port\n"
    )

    def fake_resolve(*args, **kwargs):
        return ConflictResolution(
            explanation_ours="Set port to 8000",
            explanation_theirs="Changed port to 9000",
            resolution_code="    port = int(os.getenv('PORT', 9000))\n",
            reasoning="Configurable port using environment variable default",
        )

    monkeypatch.setattr(LLMClient, "resolve_conflict", fake_resolve)

    # Invoke conflict command and select 'a' (apply), and 'y' to stage
    res_resolve = runner.invoke(app, ["conflict"], input="a\ny\n")
    assert res_resolve.exit_code == 0
    assert "Applied resolution to conflict" in res_resolve.stdout
    assert "All conflicts in 'app.py' successfully resolved" in res_resolve.stdout

    content = cf.read_text()
    assert "<<<<<<<" not in content
    assert "os.getenv('PORT', 9000)" in content





