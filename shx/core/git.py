"""Git helpers for repository inspection, staging, committing, and conflict resolution."""

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple


@dataclass
class ConflictBlock:
    """Represents an unresolved merge conflict block within a file."""

    file_path: Path
    ours_label: str
    ours_code: str
    base_code: Optional[str]
    theirs_label: str
    theirs_code: str
    context_before: str
    context_after: str
    raw_block: str
    start_line: int
    end_line: int


def run_git_command(args: List[str], cwd: Optional[Path] = None) -> Tuple[int, str, str]:
    """Execute a git command safely and return (exit_code, stdout, stderr)."""
    target_cwd = cwd or Path.cwd()
    try:
        proc = subprocess.run(
            ["git"] + args,
            cwd=target_cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except Exception as e:
        return 1, "", str(e)


def is_git_repository(cwd: Optional[Path] = None) -> bool:
    """Check if the directory is inside a git working tree."""
    code, out, _ = run_git_command(["rev-parse", "--is-inside-work-tree"], cwd)
    return code == 0 and out.strip() == "true"


def get_git_root(cwd: Optional[Path] = None) -> Optional[Path]:
    """Return the absolute path to the root of the git repository."""
    code, out, _ = run_git_command(["rev-parse", "--show-toplevel"], cwd)
    if code == 0 and out:
        return Path(out)
    return None


def get_current_branch(cwd: Optional[Path] = None) -> str:
    """Return the name of the current active branch or 'HEAD'."""
    code, out, _ = run_git_command(["branch", "--show-current"], cwd)
    if code == 0 and out:
        return out
    code, out, _ = run_git_command(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
    if code == 0 and out:
        return out
    return "HEAD"


def get_recent_commits(limit: int = 5, cwd: Optional[Path] = None) -> List[str]:
    """Get the last N commit messages in oneline format."""
    code, out, _ = run_git_command(["log", f"-n{limit}", "--oneline"], cwd)
    if code == 0 and out:
        return out.splitlines()
    return []


def get_staged_diff(cwd: Optional[Path] = None) -> str:
    """Return the unified diff of currently staged files."""
    code, out, _ = run_git_command(["diff", "--staged"], cwd)
    if code == 0:
        return out
    return ""


def get_staged_stat(cwd: Optional[Path] = None) -> str:
    """Return the diffstat of currently staged files."""
    code, out, _ = run_git_command(["diff", "--staged", "--stat"], cwd)
    if code == 0:
        return out
    return ""


def get_working_tree_status(cwd: Optional[Path] = None) -> List[str]:
    """Return porcelain status lines for uncommitted changes."""
    code, out, _ = run_git_command(["status", "--porcelain"], cwd)
    if code == 0 and out:
        return out.splitlines()
    return []


def stage_all_changes(cwd: Optional[Path] = None) -> Tuple[bool, str]:
    """Stage all tracked and untracked changes (`git add -A`)."""
    code, out, err = run_git_command(["add", "-A"], cwd)
    if code == 0:
        return True, "Successfully staged all changes."
    return False, err or out or "Failed to stage changes."


def stage_files(files: List[str], cwd: Optional[Path] = None) -> Tuple[bool, str]:
    """Stage specific files (`git add <file> ...`)."""
    if not files:
        return True, "No files specified to stage."
    code, out, err = run_git_command(["add", "--"] + files, cwd)
    if code == 0:
        return True, f"Staged {len(files)} file(s)."
    return False, err or out or "Failed to stage files."


def create_git_commit(message: str, cwd: Optional[Path] = None) -> Tuple[bool, str]:
    """Create a git commit with the given commit message."""
    if not message.strip():
        return False, "Commit message cannot be empty."

    lines = message.strip().splitlines()
    args = ["commit"]
    if len(lines) > 1:
        # Title is the first line
        title = lines[0].strip()
        # Body is everything after
        body = "\n".join(lines[1:]).strip()
        args.extend(["-m", title, "-m", body])
    else:
        args.extend(["-m", lines[0].strip()])

    code, out, err = run_git_command(args, cwd)
    if code == 0:
        return True, out or "Committed successfully."
    return False, err or out or "Failed to commit."


def push_current_branch(cwd: Optional[Path] = None) -> Tuple[bool, str]:
    """Push the current branch to its configured remote."""
    branch = get_current_branch(cwd)
    code, out, err = run_git_command(["push", "origin", branch], cwd)
    if code == 0:
        return True, out or "Pushed successfully."
    # If standard push origin branch fails, attempt plain `git push`
    code2, out2, err2 = run_git_command(["push"], cwd)
    if code2 == 0:
        return True, out2 or "Pushed successfully."
    return False, err or err2 or "Failed to push."


def get_conflicted_files(cwd: Optional[Path] = None) -> List[Path]:
    """Return all files in repository that currently contain merge conflicts."""
    root = get_git_root(cwd) or (cwd or Path.cwd())
    conflicted: List[Path] = []

    # 1. Ask git directly for unmerged files
    code, out, _ = run_git_command(["diff", "--name-only", "--diff-filter=U"], cwd)
    if code == 0 and out:
        for line in out.splitlines():
            p = root / line.strip()
            if p.exists() and p not in conflicted:
                conflicted.append(p)

    # 2. Also check porcelain status for unmerged codes (UU, AA, DD, etc.)
    code, status_out, _ = run_git_command(["status", "--porcelain"], cwd)
    if code == 0 and status_out:
        for line in status_out.splitlines():
            if len(line) >= 3 and line[:2] in ("UU", "AA", "UD", "DU", "AU", "UA", "DD"):
                file_rel = line[3:].strip().strip('"')
                p = root / file_rel
                if p.exists() and p not in conflicted:
                    conflicted.append(p)

    # 3. Fallback: scan working tree for conflict markers in tracked files
    if not conflicted:
        try:
            for p in root.rglob("*"):
                if p.is_file() and not any(part.startswith(".") for part in p.parts):
                    # Avoid binary files or massive files > 2MB
                    if p.stat().st_size < 2 * 1024 * 1024:
                        try:
                            content = p.read_text(encoding="utf-8", errors="ignore")
                            if "<<<<<<< " in content and ">>>>>>> " in content and "=======" in content:
                                if p not in conflicted:
                                    conflicted.append(p)
                        except Exception:
                            pass
        except Exception:
            pass

    return conflicted


# Regex for 2-way and 3-way (diff3) merge conflicts:
# <<<<<<< <ours_label>
# <ours_code>
# [||||||| <base_label>
# <base_code>]
# =======
# <theirs_code>
# >>>>>>> <theirs_label>
CONFLICT_PATTERN = re.compile(
    r"^<{7}[ \t]+([^\r\n]*)\r?\n"  # <<<<<<< ours
    r"([\s\S]*?)"  # ours code (may include ||||||| base)
    r"^={7}\r?\n"  # =======
    r"([\s\S]*?)"  # theirs code
    r"^>{7}[ \t]+([^\r\n]*)(?:\r?\n|$)",  # >>>>>>> theirs
    re.MULTILINE,
)

BASE_PATTERN = re.compile(r"^\|{7}[ \t]+([^\r\n]*)\r?\n([\s\S]*)$", re.MULTILINE)


def parse_conflicts_in_file(file_path: Path) -> List[ConflictBlock]:
    """Parse all merge conflict blocks within a file."""
    if not file_path.exists():
        return []

    try:
        content = file_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []

    conflicts: List[ConflictBlock] = []

    for match in CONFLICT_PATTERN.finditer(content):
        raw_block = match.group(0)
        ours_label = match.group(1).strip()
        ours_raw = match.group(2)
        theirs_code = match.group(3)
        theirs_label = match.group(4).strip()

        base_code: Optional[str] = None
        ours_code = ours_raw

        # Check for 3-way conflict (diff3 / zdiff3)
        base_match = BASE_PATTERN.search(ours_raw)
        if base_match:
            ours_code = ours_raw[: base_match.start()]
            base_code = base_match.group(2)

        start_char = match.start()
        end_char = match.end()

        # Calculate line numbers
        start_line = content[:start_char].count("\n") + 1
        end_line = content[:end_char].count("\n") + 1

        # Extract up to 4 lines of context before and after
        prefix_lines = content[:start_char].splitlines()
        context_before = "\n".join(prefix_lines[-4:]) if prefix_lines else ""

        suffix_lines = content[end_char:].splitlines()
        context_after = "\n".join(suffix_lines[:4]) if suffix_lines else ""

        conflicts.append(
            ConflictBlock(
                file_path=file_path,
                ours_label=ours_label or "Current (ours)",
                ours_code=ours_code,
                base_code=base_code,
                theirs_label=theirs_label or "Incoming (theirs)",
                theirs_code=theirs_code,
                context_before=context_before,
                context_after=context_after,
                raw_block=raw_block,
                start_line=start_line,
                end_line=end_line,
            )
        )

    return conflicts


def apply_conflict_resolution(
    file_path: Path,
    conflict: ConflictBlock,
    resolution_code: str,
) -> bool:
    """Replace the raw conflict block in the file with the resolved code."""
    if not file_path.exists():
        return False

    try:
        content = file_path.read_text(encoding="utf-8", errors="replace")
        if conflict.raw_block not in content:
            # Fallback if line endings differ
            norm_content = content.replace("\r\n", "\n")
            norm_raw = conflict.raw_block.replace("\r\n", "\n")
            if norm_raw in norm_content:
                new_norm = norm_content.replace(norm_raw, resolution_code, 1)
                file_path.write_text(new_norm, encoding="utf-8")
                return True
            return False

        # Ensure clean trailing newline if resolution does not specify
        clean_res = resolution_code
        if conflict.raw_block.endswith("\n") and not clean_res.endswith("\n"):
            clean_res += "\n"

        new_content = content.replace(conflict.raw_block, clean_res, 1)
        file_path.write_text(new_content, encoding="utf-8")
        return True
    except Exception:
        return False
