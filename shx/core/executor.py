"""Command executor, interactive runner, clipboard integration, and history."""

import json
import os
import platform
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from datetime import datetime

from shx.core.config import DEFAULT_CONFIG_DIR

DEFAULT_HISTORY_FILE = DEFAULT_CONFIG_DIR / "history.log"


def get_history_file() -> Path:
    """Return configured history file path, supporting test environment override."""
    env_override = os.environ.get("SHX_HISTORY_FILE")
    if env_override:
        return Path(env_override)
    return DEFAULT_HISTORY_FILE


def copy_to_clipboard(text: str) -> bool:
    """Copy given text to system clipboard across macOS, Linux, and Windows."""
    system = platform.system()
    try:
        if system == "Darwin":
            p = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE, close_fds=True)
            p.communicate(input=text.encode("utf-8"))
            return p.returncode == 0
        elif system == "Linux":
            for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
                try:
                    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, close_fds=True)
                    p.communicate(input=text.encode("utf-8"))
                    if p.returncode == 0:
                        return True
                except FileNotFoundError:
                    continue
        elif system == "Windows":
            p = subprocess.Popen(["clip"], stdin=subprocess.PIPE, close_fds=True)
            p.communicate(input=text.encode("utf-8"))
            return p.returncode == 0
    except Exception:
        pass
    return False


def log_command_history(command: str, exit_code: Optional[int] = None, output_snippet: str = "") -> None:
    """Append command and result to shx history log using JSONL format with 0600 permissions."""
    try:
        hfile = get_history_file()
        hfile.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(hfile.parent, 0o700)
            except OSError:
                pass

        entry = {
            "ts": datetime.now().isoformat(),
            "cmd": command,
            "exit": exit_code,
            "out": output_snippet.strip().replace("\n", " ")[:300] if output_snippet else "",
        }
        line = json.dumps(entry) + "\n"

        fd = os.open(hfile, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with open(fd, "a", encoding="utf-8") as f:
            f.write(line)

        if os.name == "posix":
            try:
                os.chmod(hfile, 0o600)
            except OSError:
                pass
    except Exception:
        pass


def get_last_history_command() -> Optional[str]:
    """Retrieve the most recent command recorded in shx history, supporting JSONL and legacy formats."""
    entry = get_last_history_entry()
    return entry.get("cmd") if entry else None


def get_last_history_entry() -> Optional[dict]:
    """Retrieve the most recent full entry recorded in shx history (cmd, exit, out)."""
    hfile = get_history_file()
    if not hfile.exists():
        return None
    try:
        lines = hfile.read_text(encoding="utf-8").splitlines()
        for line in reversed(lines):
            line_str = line.strip()
            if not line_str:
                continue
            if line_str.startswith("{") and line_str.endswith("}"):
                try:
                    data = json.loads(line_str)
                    if "cmd" in data:
                        return data
                except Exception:
                    pass
            if "] CMD: " in line_str:
                cmd = line_str.split("] CMD: ", 1)[1].strip()
                return {"cmd": cmd, "exit": None, "out": ""}
    except Exception:
        pass
    return None


def is_shx_command(cmd: Optional[str]) -> bool:
    """Check if command is an invocation of shx or agn itself."""
    if not cmd:
        return True
    cleaned = cmd.strip()
    if not cleaned:
        return True
    first = cleaned.split()[0]
    base = Path(first).name
    return (
        base in ("shx", "agn")
        or base.startswith("shx")
        or base.startswith("agn")
        or cleaned.startswith("shx ")
        or cleaned.startswith("agn ")
        or cleaned.startswith("shx!")
    )


def get_last_shell_history_command() -> Optional[str]:
    """Read the user's active shell history file to retrieve the last terminal command."""
    home = Path.home()
    history_files = [
        home / ".zsh_history",
        home / ".bash_history",
        home / ".local" / "share" / "fish" / "fish_history",
    ]
    for hpath in history_files:
        if not hpath.exists():
            continue
        try:
            lines = hpath.read_text(encoding="latin-1", errors="ignore").splitlines()
            for line in reversed(lines[-50:]):
                raw = line.strip()
                if not raw:
                    continue
                cmd = raw
                # Zsh extended format: ': 1711234567:0;command'
                if raw.startswith(":") and ";" in raw:
                    cmd = raw.split(";", 1)[1].strip()
                elif raw.startswith("- cmd:"):
                    cmd = raw.split("- cmd:", 1)[1].strip()

                # Filter out empty or shx invocations
                if cmd and not is_shx_command(cmd):
                    return cmd
        except Exception:
            continue
    return None


def get_last_error_context() -> Tuple[Optional[str], Optional[str], Optional[int]]:
    """Determine the last failed command, error output snippet, and exit code from env, history, or shell logs."""
    # 1. Environment variables set by shell integration hooks
    env_cmd = os.environ.get("SHX_LAST_COMMAND")
    env_exit = os.environ.get("SHX_LAST_EXIT")
    env_out = os.environ.get("SHX_LAST_ERROR", "")
    exit_code = int(env_exit) if env_exit and env_exit.isdigit() else None

    # Ignore shx self-invocations stored in environment
    if env_cmd and not is_shx_command(env_cmd):
        return env_cmd, env_out, exit_code

    # 2. Check shx's own history log for a recorded failure
    last_entry = get_last_history_entry()
    if last_entry:
        entry_cmd = last_entry.get("cmd")
        entry_exit = last_entry.get("exit")
        entry_out = last_entry.get("out", "")
        if entry_exit is not None and entry_exit != 0 and not is_shx_command(entry_cmd):
            return entry_cmd, entry_out, entry_exit

    # 3. Read last command from native shell history
    shell_cmd = get_last_shell_history_command()
    if shell_cmd and not is_shx_command(shell_cmd):
        return shell_cmd, "", exit_code

    # 4. Fallback to whatever last command was recorded in shx history
    if last_entry and last_entry.get("cmd") and not is_shx_command(last_entry.get("cmd")):
        return last_entry.get("cmd"), last_entry.get("out", ""), last_entry.get("exit")

    return None, None, None


def execute_command_interactive(
    command: str,
    extra_env: Optional[Dict[str, str]] = None,
    log_cmd_override: Optional[str] = None,
) -> int:
    """Execute shell command with full interactive terminal passthrough, handling Ctrl+C cleanly."""
    shell = os.environ.get("SHELL", "/bin/zsh" if platform.system() == "Darwin" else "/bin/bash")
    run_env = os.environ.copy()
    if extra_env:
        run_env.update(extra_env)
    cmd_to_log = log_cmd_override or command
    try:
        proc = subprocess.run([shell, "-c", command], env=run_env)
        exit_code = proc.returncode
        log_command_history(cmd_to_log, exit_code=exit_code)
        return exit_code
    except KeyboardInterrupt:
        log_command_history(cmd_to_log, exit_code=130, output_snippet="KeyboardInterrupt (SIGINT)")
        return 130
    except Exception as e:
        print(f"\nExecution error: {e}", file=sys.stderr)
        log_command_history(cmd_to_log, exit_code=1, output_snippet=str(e))
        return 1


SHELL_STATE_COMMANDS = {
    "cd",
    "pushd",
    "popd",
    "source",
    ".",
    "export",
    "unset",
    "alias",
    "unalias",
}


def is_shell_state_command(command: str) -> bool:
    """Check if a shell command alters the parent shell's working directory or environment."""
    import shlex

    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        tokens = list(lexer)
    except Exception:
        tokens = command.split()

    delimiters = {";", "&&", "||", "|", "&", "\n"}
    expect_command = True

    for token in tokens:
        if expect_command:
            # Skip environment assignments before the command name (e.g. VAR=1 cd ...)
            if "=" in token and not token.startswith("="):
                continue
            # Strip path and leading backslash (e.g. /usr/bin/cd or \cd)
            raw_token = token.lstrip("\\")
            cmd_name = Path(raw_token).name or raw_token
            if cmd_name in SHELL_STATE_COMMANDS:
                return True
            expect_command = False
        elif token in delimiters:
            expect_command = True

    return False


def get_shell_init_script(shell_name: str) -> str:
    """Return the shell function wrapper that enables directory navigation and environment changes."""
    s = shell_name.strip().lower()
    if s == "zsh":
        return r"""# shx shell integration for zsh
_shx_preexec() {
    case "$1" in
        shx*|"shx "*|"shx\ *"|*"/bin/shx"*) ;;
        *) export SHX_LAST_COMMAND="$1" ;;
    esac
}
_shx_precmd() {
    local last_exit="$?"
    case "$SHX_LAST_COMMAND" in
        shx*|"shx "*|*"/bin/shx"*) ;;
        *) export SHX_LAST_EXIT="$last_exit" ;;
    esac
}
autoload -Uz add-zsh-hook 2>/dev/null
add-zsh-hook preexec _shx_preexec 2>/dev/null
add-zsh-hook precmd _shx_precmd 2>/dev/null

shx() {
    local tmp
    tmp="$(mktemp -t shx_cmd.XXXXXX)"
    SHX_CMD_FILE="$tmp" command shx "$@"
    local ret=$?
    if [[ -f "$tmp" ]]; then
        local cmd
        cmd="$(cat "$tmp")"
        rm -f "$tmp"
        if [[ -n "$cmd" ]]; then
            print -s "$cmd" 2>/dev/null || true
            eval "$cmd"
            ret=$?
        fi
    fi
    return $ret
}
"""
    elif s == "bash":
        return r"""# shx shell integration for bash
_shx_prompt_command() {
    local last_exit="$?"
    case "$SHX_LAST_COMMAND" in
        shx*|"shx "*|*"/bin/shx"*) ;;
        *) export SHX_LAST_EXIT="$last_exit" ;;
    esac
}
trap 'case "$BASH_COMMAND" in shx*|*"/bin/shx"*) ;; *) export SHX_LAST_COMMAND="$BASH_COMMAND" ;; esac' DEBUG 2>/dev/null
PROMPT_COMMAND="_shx_prompt_command; ${PROMPT_COMMAND:-}"

shx() {
    local tmp
    tmp="$(mktemp -t shx_cmd.XXXXXX)"
    SHX_CMD_FILE="$tmp" command shx "$@"
    local ret=$?
    if [ -f "$tmp" ]; then
        local cmd
        cmd="$(cat "$tmp")"
        rm -f "$tmp"
        if [ -n "$cmd" ]; then
            history -s "$cmd" 2>/dev/null || true
            eval "$cmd"
            ret=$?
        fi
    fi
    return $ret
}
"""
    elif s == "fish":
        return r"""# shx shell integration for fish
function _shx_postexec --on-event fish_postexec
    set -l last_cmd $argv[1]
    set -l last_status $status
    if not string match -r '^shx(\s|$)' $last_cmd
        set -gx SHX_LAST_COMMAND $last_cmd
        set -gx SHX_LAST_EXIT $last_status
    end
end

function shx
    set -l tmp (mktemp -t shx_cmd.XXXXXX)
    env SHX_CMD_FILE="$tmp" command shx $argv
    set -l ret $status
    if test -f "$tmp"
        set -l cmd (cat "$tmp")
        rm -f "$tmp"
        if test -n "$cmd"
            history add "$cmd"
            eval "$cmd"
            set ret $status
        end
    end
    return $ret
end
"""
    else:
        return """# shx shell integration
shx() {
    local tmp
    tmp="$(mktemp -t shx_cmd.XXXXXX)"
    SHX_CMD_FILE="$tmp" command shx "$@"
    local ret=$?
    if [ -f "$tmp" ]; then
        local cmd
        cmd="$(cat "$tmp")"
        rm -f "$tmp"
        if [ -n "$cmd" ]; then
            eval "$cmd"
            ret=$?
        fi
    fi
    return $ret
}
"""


def get_shell_rc_path(shell_name: Optional[str] = None) -> Path:
    """Resolve shell configuration file path, supporting test override via SHX_SHELL_RC_PATH."""
    env_override = os.environ.get("SHX_SHELL_RC_PATH")
    if env_override:
        return Path(env_override)

    if not shell_name:
        shell_env = os.environ.get("SHELL", "")
        shell_name = Path(shell_env).name if shell_env else ("zsh" if platform.system() == "Darwin" else "bash")
    shell_clean = shell_name.strip().lower()

    home = Path.home()
    if shell_clean == "zsh":
        return home / ".zshrc"
    elif shell_clean == "bash":
        if platform.system() == "Darwin":
            return home / ".bash_profile" if (home / ".bash_profile").exists() else home / ".bashrc"
        else:
            return home / ".bashrc"
    elif shell_clean == "fish":
        return home / ".config" / "fish" / "config.fish"
    return home / ".profile"


def add_shell_alias(alias_name: str, command: str, shell_name: Optional[str] = None) -> Tuple[bool, str, Path]:
    """Append a permanent shell alias to user's shell rc file AND create an instant binary wrapper in ~/.local/bin."""
    import re

    raw_name = alias_name.strip()
    # Normalize spaces into hyphens (e.g. "my-docker clean" -> "my-docker-clean")
    clean_name = re.sub(r"\s+", "-", raw_name).lower()
    if not clean_name or not re.match(r"^[a-zA-Z0-9_-]+$", clean_name):
        return False, "Alias name must only contain alphanumeric characters, underscores, or hyphens.", Path()

    rc_path = get_shell_rc_path(shell_name)
    shell_env = shell_name or os.environ.get("SHELL", "zsh" if platform.system() == "Darwin" else "bash")
    shell_clean = Path(shell_env).name.lower()

    escaped_cmd = command.replace("'", r"'\''")
    if "fish" in shell_clean:
        alias_line = f"alias {clean_name} '{escaped_cmd}'"
    else:
        alias_line = f"alias {clean_name}='{escaped_cmd}'"

    date_str = datetime.now().strftime("%Y-%m-%d")
    block = f"\n# Added by shx on {date_str}\n{alias_line}\n"

    try:
        # 1. Write alias to ~/.zshrc or ~/.bashrc
        rc_path.parent.mkdir(parents=True, exist_ok=True)
        with open(rc_path, "a", encoding="utf-8") as f:
            f.write(block)

        # 2. Write executable script wrapper into ~/.local/bin so it works INSTANTLY in the current terminal tab without sourcing!
        local_bin_override = os.environ.get("SHX_LOCAL_BIN_DIR")
        local_bin = Path(local_bin_override) if local_bin_override else Path.home() / ".local" / "bin"
        try:
            local_bin.mkdir(parents=True, exist_ok=True)
            bin_script = local_bin / clean_name
            script_content = f"""#!/bin/sh\nexec {command} "$@"\n"""
            bin_script.write_text(script_content, encoding="utf-8")
            bin_script.chmod(0o755)
        except Exception:
            pass

        # 3. Save as bookmark in shx SQLite database as well
        try:
            from shx.core.cache import cache

            cache.save_bookmark(clean_name, command)
        except Exception:
            pass

        # 4. If shell handoff file is active, execute alias in current session too
        cmd_file = os.environ.get("SHX_CMD_FILE")
        if cmd_file:
            try:
                Path(cmd_file).write_text(alias_line, encoding="utf-8")
            except Exception:
                pass

        msg = f"Permanently added alias '{clean_name}'"
        if raw_name != clean_name:
            msg += f" (spaces converted to hyphens: '{clean_name}')"
        return True, msg, rc_path
    except Exception as e:
        return False, f"Could not write alias to {rc_path}: {e}", rc_path


@dataclass
class ShellAliasItem:
    """Represents a discovered shell alias."""

    name: str
    command: str
    date_added: str = ""
    source: str = "shell_rc"


def list_shell_aliases(shell_name: Optional[str] = None) -> List[ShellAliasItem]:
    """Scan shell rc file, ~/.local/bin, and shx cache to discover all assigned aliases."""
    import re

    aliases: Dict[str, ShellAliasItem] = {}

    # 1. Parse ~/.zshrc or ~/.bashrc or config.fish
    rc_path = get_shell_rc_path(shell_name)
    if rc_path.exists():
        try:
            content = rc_path.read_text(encoding="utf-8")
            pattern = re.compile(
                r"(?:#\s*Added by shx on\s*([0-9-]+)\s*\n)?\s*alias\s+([a-zA-Z0-9_-]+)(?:=|\s+)['\"]?(.*?)['\"]?\s*(?:\n|$)"
            )
            for match in pattern.finditer(content):
                date_str = match.group(1) or ""
                name = match.group(2)
                cmd = match.group(3)
                cmd = cmd.replace(r"'\''", "'")
                aliases[name] = ShellAliasItem(
                    name=name,
                    command=cmd,
                    date_added=date_str,
                    source="shell_rc",
                )
        except Exception:
            pass

    # 2. Check ~/.local/bin for executable wrappers
    local_bin_override = os.environ.get("SHX_LOCAL_BIN_DIR")
    local_bin = Path(local_bin_override) if local_bin_override else Path.home() / ".local" / "bin"
    if local_bin.exists():
        try:
            for item in local_bin.iterdir():
                if item.is_file() and os.access(item, os.X_OK):
                    name = item.name
                    if name in ("shx", "pip", "python", "python3"):
                        continue
                    try:
                        first_lines = item.read_text(encoding="utf-8").splitlines()
                        if first_lines and first_lines[0].startswith("#!/bin/sh"):
                            for line in first_lines[1:]:
                                if line.startswith("exec "):
                                    cmd_part = line[5:].rstrip(' "$@"').strip()
                                    if name not in aliases:
                                        aliases[name] = ShellAliasItem(
                                            name=name,
                                            command=cmd_part,
                                            date_added="",
                                            source="local_bin",
                                        )
                    except Exception:
                        pass
        except Exception:
            pass

    # 3. Check shx SQLite bookmarks to enrich commands
    try:
        from shx.core.cache import cache

        bms = cache.list_bookmarks()
        for b in bms:
            if b.alias not in aliases:
                aliases[b.alias] = ShellAliasItem(
                    name=b.alias,
                    command=b.command,
                    date_added=(b.created_at or "")[:10],
                    source="bookmark",
                )
            elif not aliases[b.alias].date_added and b.created_at:
                aliases[b.alias].date_added = b.created_at[:10]
    except Exception:
        pass

    return sorted(aliases.values(), key=lambda a: a.name)


def remove_shell_alias(alias_name: str, shell_name: Optional[str] = None) -> Tuple[bool, str]:
    """Remove a shell alias from user's shell rc file, ~/.local/bin, and shx bookmarks."""
    import re

    clean_name = alias_name.strip().lower()
    rc_path = get_shell_rc_path(shell_name)
    removed_any = False

    # 1. Remove from rc file
    if rc_path.exists():
        try:
            content = rc_path.read_text(encoding="utf-8")
            block_pattern = re.compile(
                rf"\n?# Added by shx on [0-9-]+\n\s*alias\s+{re.escape(clean_name)}(?:=|\s)[^\n]+\n?",
                re.MULTILINE,
            )
            new_content = block_pattern.sub("\n", content)

            line_pattern = re.compile(
                rf"^\s*alias\s+{re.escape(clean_name)}(?:=|\s)[^\n]+\n?",
                re.MULTILINE,
            )
            new_content = line_pattern.sub("", new_content)

            if new_content != content:
                rc_path.write_text(new_content, encoding="utf-8")
                removed_any = True
        except Exception:
            pass

    # 2. Remove executable from ~/.local/bin
    local_bin_override = os.environ.get("SHX_LOCAL_BIN_DIR")
    local_bin = Path(local_bin_override) if local_bin_override else Path.home() / ".local" / "bin"
    bin_file = local_bin / clean_name
    if bin_file.exists():
        try:
            bin_file.unlink()
            removed_any = True
        except Exception:
            pass

    # 3. Remove from shx SQLite bookmarks
    try:
        from shx.core.cache import cache

        if cache.delete_bookmark(clean_name):
            removed_any = True
    except Exception:
        pass

    # 4. If shell handoff file is active, unalias in current session too
    cmd_file = os.environ.get("SHX_CMD_FILE")
    if cmd_file:
        try:
            Path(cmd_file).write_text(f"unalias {clean_name} 2>/dev/null || true", encoding="utf-8")
        except Exception:
            pass

    if removed_any:
        return True, f"Successfully removed alias '{clean_name}'"
    return False, f"Alias '{clean_name}' was not found in shell configuration or ~/.local/bin"


def install_shell_integration(shell_name: Optional[str] = None) -> Tuple[bool, str]:
    """Append shell integration line to the appropriate user shell rc file."""
    if not shell_name:
        shell_env = os.environ.get("SHELL", "")
        shell_name = Path(shell_env).name if shell_env else ("zsh" if platform.system() == "Darwin" else "bash")
    shell_clean = shell_name.strip().lower()

    rc_path = get_shell_rc_path(shell_clean)

    init_cmd = f'eval "$(shx init {shell_clean})"'
    if shell_clean == "fish":
        init_cmd = "shx init fish | source"

    try:
        content = ""
        if rc_path.exists():
            content = rc_path.read_text(encoding="utf-8")

        if "shx init" in content:
            return True, f"Shell integration is already installed in {rc_path}"

        rc_path.parent.mkdir(parents=True, exist_ok=True)
        with open(rc_path, "a", encoding="utf-8") as f:
            f.write(f"\n# shx shell integration (enables directory navigation & environment persistence)\n{init_cmd}\n")

        return True, f"Successfully installed shell integration into {rc_path}. Run 'source {rc_path}' to activate."
    except Exception as e:
        return False, f"Could not write to {rc_path}: {e}"


