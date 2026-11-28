"""Blast Radius Dry-Run Simulator for destructive shell commands.

Safely inspects commands like rm, find -delete, pkill, git clean, chmod -R,
and reports the exact affected files or processes, system file risks, and total byte size.
"""

from __future__ import annotations

import glob
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Set


@dataclass
class SimulationItem:
    """Individual file or process affected by a command."""

    target: str
    name: str
    item_type: str  # "file", "directory", "process", "symlink"
    size_bytes: int = 0
    is_system: bool = False
    details: str = ""


@dataclass
class SimulationReport:
    """Consolidated Blast Radius simulation report."""

    command: str
    strategy: str  # "rm", "find", "process", "git-clean", "chmod", "generic"
    target_category: str  # "files" or "processes"
    items: List[SimulationItem] = field(default_factory=list)
    total_count: int = 0
    system_count: int = 0
    total_bytes: int = 0
    summary_message: str = ""
    error_message: Optional[str] = None


def format_size(size_bytes: int) -> str:
    """Format bytes into human-readable string (e.g. 14.2 MB, 512 B)."""
    if size_bytes <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    unit_index = 0
    val = float(size_bytes)
    while val >= 1024.0 and unit_index < len(units) - 1:
        val /= 1024.0
        unit_index += 1
    if unit_index == 0:
        return f"{int(val)} B"
    return f"{val:.1f} {units[unit_index]}"


def is_system_path(path_obj: Path) -> bool:
    """Check if path resolves to a critical system directory or file."""
    try:
        resolved = path_obj.resolve()
    except Exception:
        resolved = path_obj.absolute()

    resolved_str = str(resolved)

    if resolved_str in ("/", ""):
        return True

    # User home directory or subpaths are not system files
    try:
        home_str = str(Path.home().resolve())
        if resolved_str == home_str or resolved_str.startswith(home_str + "/"):
            return False
    except Exception:
        pass

    # User temp folders or /tmp are not system files
    if (
        resolved_str.startswith("/tmp")
        or resolved_str.startswith("/private/tmp")
        or resolved_str.startswith("/var/folders")
    ):
        return False

    system_prefixes = (
        "/bin",
        "/sbin",
        "/usr",
        "/etc",
        "/private/etc",
        "/System",
        "/Library",
        "/Applications",
        "/boot",
        "/dev",
        "/proc",
        "/sys",
        "/opt",
        "/root",
    )
    for prefix in system_prefixes:
        if resolved_str == prefix or resolved_str.startswith(prefix + "/"):
            return True

    return False


def is_system_process(pid: int, name: str) -> bool:
    """Check if process is a critical system daemon or kernel process."""
    if pid <= 1:
        return True
    system_names = {"launchd", "kernel_task", "systemd", "kthreadd", "init", "syslogd", "logd"}
    return name.lower() in system_names


def _scan_directory(dir_path: Path, max_depth: int = 10, max_items: int = 5000) -> tuple[List[SimulationItem], int, int, int]:
    """Recursively scan directory with safety boundaries."""
    items: List[SimulationItem] = []
    total_count = 0
    system_count = 0
    total_bytes = 0

    stack = [(dir_path, 0)]
    seen_inodes: Set[int] = set()

    while stack and total_count < max_items:
        current_dir, depth = stack.pop()
        try:
            with os.scandir(current_dir) as entries:
                for entry in entries:
                    if total_count >= max_items:
                        break
                    try:
                        st = entry.stat(follow_symlinks=False)
                        if st.st_ino in seen_inodes:
                            continue
                        seen_inodes.add(st.st_ino)

                        p = Path(entry.path)
                        is_sys = is_system_path(p)
                        if is_sys:
                            system_count += 1

                        if entry.is_dir(follow_symlinks=False):
                            items.append(
                                SimulationItem(
                                    target=entry.path,
                                    name=entry.name,
                                    item_type="directory",
                                    size_bytes=st.st_size,
                                    is_system=is_sys,
                                )
                            )
                            total_count += 1
                            if depth < max_depth:
                                stack.append((p, depth + 1))
                        else:
                            size = st.st_size
                            total_bytes += size
                            total_count += 1
                            items.append(
                                SimulationItem(
                                    target=entry.path,
                                    name=entry.name,
                                    item_type="symlink" if entry.is_symlink() else "file",
                                    size_bytes=size,
                                    is_system=is_sys,
                                )
                            )
                    except (PermissionError, FileNotFoundError, OSError):
                        continue
        except (PermissionError, FileNotFoundError, OSError):
            continue

    return items, total_count, system_count, total_bytes


def _simulate_find(command: str, tokens: List[str]) -> SimulationReport:
    """Simulate find command with -delete or -exec rm."""
    # Convert find command to non-destructive query
    sim_tokens: List[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "-delete":
            i += 1
            continue
        if tok in ("-exec", "-execdir"):
            # Skip until ';' or '+'
            i += 1
            while i < len(tokens) and tokens[i] not in (";", "\\;", "+"):
                i += 1
            if i < len(tokens):
                i += 1
            continue
        sim_tokens.append(tok)
        i += 1

    # Execute non-destructive find
    try:
        res = subprocess.run(sim_tokens, capture_output=True, text=True, timeout=5, check=False)
        lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except Exception as e:
        return SimulationReport(
            command=command,
            strategy="find",
            target_category="files",
            error_message=f"Find simulation failed: {e}",
        )

    items: List[SimulationItem] = []
    total_bytes = 0
    system_count = 0

    for line in lines:
        p = Path(line)
        is_sys = is_system_path(p)
        if is_sys:
            system_count += 1

        size = 0
        item_type = "file"
        try:
            st = p.stat()
            size = st.st_size
            total_bytes += size
            if p.is_dir():
                item_type = "directory"
            elif p.is_symlink():
                item_type = "symlink"
        except (PermissionError, FileNotFoundError, OSError):
            pass

        items.append(
            SimulationItem(
                target=line,
                name=p.name or line,
                item_type=item_type,
                size_bytes=size,
                is_system=is_sys,
            )
        )

    return SimulationReport(
        command=command,
        strategy="find",
        target_category="files",
        items=items,
        total_count=len(items),
        system_count=system_count,
        total_bytes=total_bytes,
        summary_message=f"Affects: {len(items)} files ({system_count} system files) • Total size: {format_size(total_bytes)}",
    )


def _simulate_processes(command: str, tokens: List[str]) -> SimulationReport:
    """Simulate pkill, killall, or kill commands via pgrep or ps."""
    base_cmd = tokens[0]
    items: List[SimulationItem] = []
    system_count = 0

    if base_cmd in ("pkill", "killall"):
        # Build pgrep command
        pgrep_args = ["pgrep", "-l"]
        skip_next = False
        for tok in tokens[1:]:
            if skip_next:
                skip_next = False
                continue
            if tok in ("-signal", "-s"):
                skip_next = True
                continue
            if re.match(r"^-\d+$", tok) or tok.startswith("-SIG"):
                continue  # skip signal numbers like -9, -SIGTERM
            pgrep_args.append(tok)

        try:
            res = subprocess.run(pgrep_args, capture_output=True, text=True, timeout=5, check=False)
            lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
            for line in lines:
                parts = line.split(None, 1)
                pid_str = parts[0]
                pname = parts[1] if len(parts) > 1 else "unknown"
                try:
                    pid = int(pid_str)
                except ValueError:
                    continue
                is_sys = is_system_process(pid, pname)
                if is_sys:
                    system_count += 1
                items.append(
                    SimulationItem(
                        target=f"PID {pid}",
                        name=pname,
                        item_type="process",
                        size_bytes=0,
                        is_system=is_sys,
                    )
                )
        except Exception as e:
            return SimulationReport(
                command=command,
                strategy="process",
                target_category="processes",
                error_message=f"Process simulation failed: {e}",
            )

    elif base_cmd == "kill":
        # Extract PIDs
        for tok in tokens[1:]:
            if re.match(r"^\d+$", tok):
                try:
                    pid = int(tok)
                    # Check if PID is alive via ps
                    res = subprocess.run(
                        ["ps", "-p", str(pid), "-o", "comm="],
                        capture_output=True,
                        text=True,
                        timeout=3,
                        check=False,
                    )
                    pname = res.stdout.strip() or "process"
                    is_sys = is_system_process(pid, pname)
                    if is_sys:
                        system_count += 1
                    items.append(
                        SimulationItem(
                            target=f"PID {pid}",
                            name=pname,
                            item_type="process",
                            size_bytes=0,
                            is_system=is_sys,
                        )
                    )
                except Exception:
                    pass

    return SimulationReport(
        command=command,
        strategy="process",
        target_category="processes",
        items=items,
        total_count=len(items),
        system_count=system_count,
        total_bytes=0,
        summary_message=f"Affects: {len(items)} processes ({system_count} system processes)",
    )


def _simulate_rm(command: str, tokens: List[str]) -> SimulationReport:
    """Simulate rm command by expanding globs and traversing paths."""
    is_recursive = False
    targets: List[str] = []

    parsing_options = True
    for tok in tokens[1:]:
        if parsing_options:
            if tok == "--":
                parsing_options = False
                continue
            if tok.startswith("-") and len(tok) > 1:
                if any(c in tok for c in ("r", "R")) or tok == "--recursive":
                    is_recursive = True
                continue
        targets.append(tok)

    items: List[SimulationItem] = []
    seen_paths: Set[str] = set()
    total_count = 0
    system_count = 0
    total_bytes = 0

    for target in targets:
        # Check glob characters
        has_glob = any(c in target for c in ("*", "?", "["))
        matched_paths: List[str] = []

        if has_glob:
            try:
                matched_paths = glob.glob(target, recursive=True)
            except Exception:
                matched_paths = []
        else:
            matched_paths = [target]

        for p_str in matched_paths:
            p = Path(p_str)
            canonical = str(p.absolute())
            if canonical in seen_paths:
                continue
            seen_paths.add(canonical)

            is_sys = is_system_path(p)
            if not p.exists():
                items.append(
                    SimulationItem(
                        target=p_str,
                        name=p.name or p_str,
                        item_type="missing",
                        size_bytes=0,
                        is_system=is_sys,
                        details="Does not exist",
                    )
                )
                continue

            try:
                st = p.stat(follow_symlinks=False)
                if p.is_dir() and is_recursive:
                    # Scan directory contents
                    dir_items, d_count, d_sys, d_bytes = _scan_directory(p)
                    # Add directory itself
                    items.append(
                        SimulationItem(
                            target=str(p),
                            name=p.name or str(p),
                            item_type="directory",
                            size_bytes=st.st_size,
                            is_system=is_sys,
                            details=f"Contains {d_count} nested items",
                        )
                    )
                    total_count += 1
                    if is_sys:
                        system_count += 1

                    items.extend(dir_items)
                    total_count += d_count
                    system_count += d_sys
                    total_bytes += d_bytes
                else:
                    size = st.st_size
                    total_bytes += size
                    total_count += 1
                    if is_sys:
                        system_count += 1
                    items.append(
                        SimulationItem(
                            target=str(p),
                            name=p.name or str(p),
                            item_type="directory" if p.is_dir() else ("symlink" if p.is_symlink() else "file"),
                            size_bytes=size,
                            is_system=is_sys,
                        )
                    )
            except (PermissionError, FileNotFoundError, OSError):
                continue

    return SimulationReport(
        command=command,
        strategy="rm",
        target_category="files",
        items=items,
        total_count=total_count,
        system_count=system_count,
        total_bytes=total_bytes,
        summary_message=f"Affects: {total_count} files ({system_count} system files) • Total size: {format_size(total_bytes)}",
    )


def _simulate_git_clean(command: str, tokens: List[str]) -> SimulationReport:
    """Simulate git clean using git clean -n -d."""
    git_cmd = ["git", "clean", "-n", "-d"]
    # Preserve force / ignored flags like -x
    if "-x" in tokens or "-X" in tokens:
        git_cmd.append("-x")

    try:
        res = subprocess.run(git_cmd, capture_output=True, text=True, timeout=5, check=False)
        lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except Exception as e:
        return SimulationReport(
            command=command,
            strategy="git-clean",
            target_category="files",
            error_message=f"Git clean dry-run failed: {e}",
        )

    items: List[SimulationItem] = []
    total_bytes = 0
    total_count = 0

    for line in lines:
        match = re.match(r"^Would remove (.*)$", line)
        rel_path = match.group(1).strip() if match else line
        p = Path(rel_path)
        size = 0
        item_type = "file"
        if p.exists():
            try:
                st = p.stat(follow_symlinks=False)
                size = st.st_size
                if p.is_dir():
                    item_type = "directory"
                    _, d_count, _, d_bytes = _scan_directory(p)
                    size += d_bytes
                    total_count += d_count
            except OSError:
                pass

        total_bytes += size
        total_count += 1
        items.append(
            SimulationItem(
                target=rel_path,
                name=p.name or rel_path,
                item_type=item_type,
                size_bytes=size,
                is_system=False,
            )
        )

    return SimulationReport(
        command=command,
        strategy="git-clean",
        target_category="files",
        items=items,
        total_count=total_count,
        system_count=0,
        total_bytes=total_bytes,
        summary_message=f"Affects: {total_count} files (0 system files) • Total size: {format_size(total_bytes)}",
    )


def _simulate_generic(command: str, tokens: List[str]) -> SimulationReport:
    """Inspect arguments of generic commands for existing files or directories."""
    items: List[SimulationItem] = []
    total_bytes = 0
    total_count = 0
    system_count = 0

    for tok in tokens[1:]:
        if tok.startswith("-"):
            continue
        p = Path(tok)
        if p.exists():
            is_sys = is_system_path(p)
            if is_sys:
                system_count += 1
            try:
                st = p.stat(follow_symlinks=False)
                size = st.st_size
                total_bytes += size
                total_count += 1
                items.append(
                    SimulationItem(
                        target=tok,
                        name=p.name or tok,
                        item_type="directory" if p.is_dir() else "file",
                        size_bytes=size,
                        is_system=is_sys,
                    )
                )
            except OSError:
                continue

    summary = (
        f"Affects: {total_count} files ({system_count} system files) • Total size: {format_size(total_bytes)}"
        if items
        else "Affects: 0 files (0 system files) • Total size: 0 B"
    )
    return SimulationReport(
        command=command,
        strategy="generic",
        target_category="files",
        items=items,
        total_count=total_count,
        system_count=system_count,
        total_bytes=total_bytes,
        summary_message=summary,
    )


def simulate_command(command: str) -> SimulationReport:
    """Main entrypoint: parse command and run non-destructive blast radius simulation."""
    clean_cmd = command.strip()
    try:
        tokens = shlex.split(clean_cmd)
    except Exception:
        tokens = clean_cmd.split()

    if not tokens:
        return SimulationReport(
            command=clean_cmd,
            strategy="none",
            target_category="files",
            summary_message="Affects: 0 files (0 system files) • Total size: 0 B",
        )

    base_cmd = tokens[0]

    # 1. find ... -delete or find ... -exec rm ...
    if base_cmd == "find" and any(
        "-delete" in tokens or "-exec" in tokens or "-execdir" in tokens for _ in [1]
    ):
        return _simulate_find(clean_cmd, tokens)

    # 2. Process termination: pkill, killall, kill
    if base_cmd in ("pkill", "killall", "kill"):
        return _simulate_processes(clean_cmd, tokens)

    # 3. rm
    if base_cmd == "rm":
        return _simulate_rm(clean_cmd, tokens)

    # 4. git clean
    if base_cmd == "git" and len(tokens) > 1 and tokens[1] == "clean":
        return _simulate_git_clean(clean_cmd, tokens)

    # 5. Generic file inspection (chmod, chown, mv, truncate, etc.)
    return _simulate_generic(clean_cmd, tokens)
