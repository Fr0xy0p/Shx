"""Unit tests for executor, history logging, and Ctrl+C interrupt handling."""

import os
import stat
import subprocess
from shx.core.executor import (
    log_command_history,
    get_last_history_command,
    get_last_history_entry,
    get_last_error_context,
    execute_command_interactive,
    is_shell_state_command,
    get_shell_init_script,
    install_shell_integration,
)


def test_multiline_history_jsonl(tmp_path, monkeypatch):
    hfile = tmp_path / "test_history.log"
    monkeypatch.setenv("SHX_HISTORY_FILE", str(hfile))

    multiline_cmd = "cat << 'EOF' > test.txt\nline 1\nline 2\nEOF"
    log_command_history(multiline_cmd, exit_code=0)

    last = get_last_history_command()
    assert last == multiline_cmd

    entry = get_last_history_entry()
    assert entry is not None
    assert entry["cmd"] == multiline_cmd
    assert entry["exit"] == 0

    if os.name == "posix":
        mode = stat.S_IMODE(os.stat(hfile).st_mode)
        assert mode == 0o600


def test_legacy_history_format(tmp_path, monkeypatch):
    hfile = tmp_path / "test_legacy.log"
    monkeypatch.setenv("SHX_HISTORY_FILE", str(hfile))

    hfile.write_text("[2026-10-31T00:00:00] CMD: echo hello legacy\n[2026-10-31T00:00:00] EXIT: 0\n---\n")
    assert get_last_history_command() == "echo hello legacy"


def test_execute_keyboard_interrupt(monkeypatch, tmp_path):
    hfile = tmp_path / "interrupt_history.log"
    monkeypatch.setenv("SHX_HISTORY_FILE", str(hfile))

    def fake_run(*args, **kwargs):
        raise KeyboardInterrupt()

    monkeypatch.setattr(subprocess, "run", fake_run)
    code = execute_command_interactive("sleep 100")
    assert code == 130
    assert get_last_history_command() == "sleep 100"


def test_is_shell_state_command():
    assert is_shell_state_command("cd ~/CodeForces") is True
    assert is_shell_state_command("cd ..") is True
    assert is_shell_state_command("cd") is True
    assert is_shell_state_command("mkdir foo && cd foo") is True
    assert is_shell_state_command("FOO=1 cd /tmp") is True
    assert is_shell_state_command("pushd /tmp") is True
    assert is_shell_state_command("popd") is True
    assert is_shell_state_command("source .venv/bin/activate") is True
    assert is_shell_state_command(". ~/.bashrc") is True
    assert is_shell_state_command("export MY_VAR=1") is True
    assert is_shell_state_command("unset MY_VAR") is True
    assert is_shell_state_command("alias ll='ls -la'") is True
    assert is_shell_state_command("unalias ll") is True

    assert is_shell_state_command("ls -la") is False
    assert is_shell_state_command("git status") is False
    assert is_shell_state_command("echo 'cd is cool'") is False
    assert is_shell_state_command("cat README.md | grep cd") is False


def test_get_shell_init_script():
    zsh_script = get_shell_init_script("zsh")
    assert "shx()" in zsh_script
    assert "SHX_CMD_FILE" in zsh_script
    assert "SHX_LAST_COMMAND" in zsh_script
    assert 'eval "$cmd"' in zsh_script

    bash_script = get_shell_init_script("bash")
    assert "shx()" in bash_script
    assert "history -s" in bash_script
    assert "SHX_LAST_COMMAND" in bash_script

    fish_script = get_shell_init_script("fish")
    assert "function shx" in fish_script
    assert 'eval "$cmd"' in fish_script
    assert "SHX_LAST_COMMAND" in fish_script


def test_get_last_error_context(tmp_path, monkeypatch):
    # 1. Test environment variable precedence
    monkeypatch.setenv("SHX_LAST_COMMAND", "npm run build")
    monkeypatch.setenv("SHX_LAST_EXIT", "2")
    monkeypatch.setenv("SHX_LAST_ERROR", "Module build failed")

    cmd, out, code = get_last_error_context()
    assert cmd == "npm run build"
    assert out == "Module build failed"
    assert code == 2

    # 2. Test fallback to history log when env is cleared
    monkeypatch.delenv("SHX_LAST_COMMAND", raising=False)
    monkeypatch.delenv("SHX_LAST_EXIT", raising=False)
    monkeypatch.delenv("SHX_LAST_ERROR", raising=False)

    hfile = tmp_path / "test_err_hist.log"
    monkeypatch.setenv("SHX_HISTORY_FILE", str(hfile))
    log_command_history("docker run -p 8080:8080 app", exit_code=125, output_snippet="port is already allocated")

    cmd2, out2, code2 = get_last_error_context()
    assert cmd2 == "docker run -p 8080:8080 app"
    assert "port is already allocated" in out2
    assert code2 == 125

    # 3. Test that SHX_LAST_COMMAND="shx fix" or "shx !" is ignored and falls back to history
    monkeypatch.setenv("SHX_LAST_COMMAND", "shx fix")
    cmd3, out3, code3 = get_last_error_context()
    assert cmd3 == "docker run -p 8080:8080 app"

    monkeypatch.setenv("SHX_LAST_COMMAND", "shx !")
    cmd4, out4, code4 = get_last_error_context()
    assert cmd4 == "docker run -p 8080:8080 app"


def test_is_shx_command():
    from shx.core.executor import is_shx_command

    assert is_shx_command("shx") is True
    assert is_shx_command("shx fix") is True
    assert is_shx_command("shx !") is True
    assert is_shx_command("shx! ") is True
    assert is_shx_command("/usr/local/bin/shx run") is True
    assert is_shx_command("agn fix") is True
    assert is_shx_command("") is True
    assert is_shx_command(None) is True

    assert is_shx_command("git status") is False
    assert is_shx_command("git push") is False
    assert is_shx_command("python script.py") is False
    assert is_shx_command("npm start") is False


def test_install_shell_integration(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    success, msg = install_shell_integration("zsh")
    assert success is True
    zshrc = tmp_path / ".zshrc"
    assert zshrc.exists()
    content = zshrc.read_text(encoding="utf-8")
    assert 'eval "$(shx init zsh)"' in content

    # Second install should detect already installed
    success2, msg2 = install_shell_integration("zsh")
    assert success2 is True
    assert "already installed" in msg2


def test_add_shell_alias(tmp_path, monkeypatch):
    from shx.core.executor import add_shell_alias

    mock_rc = tmp_path / "mock_zshrc"
    monkeypatch.setenv("SHX_SHELL_RC_PATH", str(mock_rc))

    success, msg, path = add_shell_alias("dclean", "docker system prune -af --volumes", "zsh")
    assert success is True
    assert "dclean" in msg
    assert mock_rc.exists()

    content = mock_rc.read_text(encoding="utf-8")
    assert "alias dclean='docker system prune -af --volumes'" in content
    assert "# Added by shx on" in content


def test_add_shell_alias_escaping_and_validation(tmp_path, monkeypatch):
    from shx.core.executor import add_shell_alias

    mock_rc = tmp_path / "mock_zshrc"
    monkeypatch.setenv("SHX_SHELL_RC_PATH", str(mock_rc))

    # Single quote escaping
    success, _, _ = add_shell_alias("say-hi", "echo 'hello world'", "zsh")
    assert success is True
    content = mock_rc.read_text(encoding="utf-8")
    assert r"alias say-hi='echo '\''hello world'\'''" in content

    # Spaces are automatically normalized into hyphens
    success_spaces, msg_spaces, _ = add_shell_alias("my docker clean", "ls", "zsh")
    assert success_spaces is True
    assert "my-docker-clean" in msg_spaces

    # Invalid alias names (special characters)
    fail1, err1, _ = add_shell_alias("invalid!name", "ls", "zsh")
    assert fail1 is False
    assert "alphanumeric" in err1

    fail2, err2, _ = add_shell_alias("foo;bar", "ls", "zsh")
    assert fail2 is False
    assert "alphanumeric" in err2


def test_add_shell_alias_fish(tmp_path, monkeypatch):
    from shx.core.executor import add_shell_alias

    mock_fish = tmp_path / "config.fish"
    monkeypatch.setenv("SHX_SHELL_RC_PATH", str(mock_fish))

    success, _, _ = add_shell_alias("dclean", "docker system prune", "fish")
    assert success is True
    content = mock_fish.read_text(encoding="utf-8")
    assert "alias dclean 'docker system prune'" in content


def test_list_and_remove_shell_aliases(tmp_path, monkeypatch):
    from shx.core.executor import add_shell_alias, list_shell_aliases, remove_shell_alias

    mock_rc = tmp_path / "mock_zshrc"
    mock_bin = tmp_path / "bin"
    mock_cache = tmp_path / "cache.sqlite"
    mock_bin.mkdir()
    monkeypatch.setenv("SHX_SHELL_RC_PATH", str(mock_rc))
    monkeypatch.setenv("SHX_LOCAL_BIN_DIR", str(mock_bin))
    monkeypatch.setenv("SHX_CACHE_PATH", str(mock_cache))

    # Initially empty
    assert len(list_shell_aliases("zsh")) == 0

    # Add alias
    success, _, _ = add_shell_alias("my-clean", "docker system prune -af", "zsh")
    assert success is True

    aliases = list_shell_aliases("zsh")
    assert len(aliases) == 1
    assert aliases[0].name == "my-clean"
    assert aliases[0].command == "docker system prune -af"
    assert (mock_bin / "my-clean").exists()

    # Remove alias
    rem_success, rem_msg = remove_shell_alias("my-clean", "zsh")
    assert rem_success is True
    assert "Successfully removed" in rem_msg
    assert not (mock_bin / "my-clean").exists()
    assert len(list_shell_aliases("zsh")) == 0

    # Removing non-existent alias
    rem_fail, fail_msg = remove_shell_alias("nonexistent", "zsh")
    assert rem_fail is False
    assert "not found" in fail_msg



