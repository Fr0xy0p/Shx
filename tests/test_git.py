"""Unit tests for git inspection, staging, committing, and conflict resolution."""

import subprocess
from pathlib import Path
from shx.core.git import (
    is_git_repository,
    get_git_root,
    get_current_branch,
    get_staged_diff,
    get_staged_stat,
    stage_all_changes,
    create_git_commit,
    get_conflicted_files,
    parse_conflicts_in_file,
    apply_conflict_resolution,
)


def _init_test_git_repo(repo_dir: Path):
    """Helper to initialize a real git repo in tmp_path."""
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)


def test_git_repo_detection_and_branch(tmp_path):
    assert is_git_repository(tmp_path) is False
    assert get_git_root(tmp_path) is None

    _init_test_git_repo(tmp_path)
    assert is_git_repository(tmp_path) is True
    assert get_git_root(tmp_path) == tmp_path.resolve()

    # Initial commit to create branch
    f = tmp_path / "file.txt"
    f.write_text("hello")
    stage_all_changes(tmp_path)
    ok, _ = create_git_commit("feat: initial commit", tmp_path)
    assert ok is True

    branch = get_current_branch(tmp_path)
    assert branch in ("main", "master")


def test_staged_diff_and_stat(tmp_path):
    _init_test_git_repo(tmp_path)
    f = tmp_path / "code.py"
    f.write_text("print('version 1')\n")
    stage_all_changes(tmp_path)
    create_git_commit("initial", tmp_path)

    f.write_text("print('version 2')\nprint('new line')\n")
    # Before staging, staged diff is empty
    assert get_staged_diff(tmp_path) == ""

    # After staging
    stage_all_changes(tmp_path)
    diff = get_staged_diff(tmp_path)
    stat = get_staged_stat(tmp_path)
    assert "+print('version 2')" in diff
    assert "code.py" in stat


def test_parse_conflicts_in_file_2way(tmp_path):
    conflict_file = tmp_path / "app.py"
    conflict_text = (
        "def start():\n"
        "<<<<<<< HEAD\n"
        "    return 'running on port 8080'\n"
        "=======\n"
        "    return 'running on port 9090'\n"
        ">>>>>>> feature-port\n"
        "start()\n"
    )
    conflict_file.write_text(conflict_text)

    conflicts = parse_conflicts_in_file(conflict_file)
    assert len(conflicts) == 1

    c = conflicts[0]
    assert c.file_path == conflict_file
    assert c.ours_label == "HEAD"
    assert "port 8080" in c.ours_code
    assert c.theirs_label == "feature-port"
    assert "port 9090" in c.theirs_code
    assert c.base_code is None
    assert "def start():" in c.context_before
    assert "start()" in c.context_after


def test_parse_conflicts_in_file_3way_diff3(tmp_path):
    conflict_file = tmp_path / "config.py"
    conflict_text = (
        "<<<<<<< HEAD\n"
        "CACHE_TTL = 3600\n"
        "||||||| base\n"
        "CACHE_TTL = 60\n"
        "=======\n"
        "CACHE_TTL = 7200\n"
        ">>>>>>> update-ttl\n"
    )
    conflict_file.write_text(conflict_text)

    conflicts = parse_conflicts_in_file(conflict_file)
    assert len(conflicts) == 1

    c = conflicts[0]
    assert "3600" in c.ours_code
    assert c.base_code is not None
    assert "60" in c.base_code
    assert "7200" in c.theirs_code


def test_apply_conflict_resolution(tmp_path):
    conflict_file = tmp_path / "service.py"
    conflict_text = (
        "# Service\n"
        "<<<<<<< HEAD\n"
        "TIMEOUT = 10\n"
        "=======\n"
        "TIMEOUT = 30\n"
        ">>>>>>> upstream/main\n"
        "# End\n"
    )
    conflict_file.write_text(conflict_text)

    conflicts = parse_conflicts_in_file(conflict_file)
    assert len(conflicts) == 1

    ok = apply_conflict_resolution(conflict_file, conflicts[0], "TIMEOUT = 20\n")
    assert ok is True

    resolved_content = conflict_file.read_text()
    assert "<<<<<<<" not in resolved_content
    assert "TIMEOUT = 20" in resolved_content
    assert "# Service" in resolved_content
    assert "# End" in resolved_content


def test_get_conflicted_files_scan(tmp_path):
    _init_test_git_repo(tmp_path)
    clean_file = tmp_path / "clean.txt"
    clean_file.write_text("all good")

    bad_file = tmp_path / "conflict.txt"
    bad_file.write_text("<<<<<<< HEAD\na\n=======\nb\n>>>>>>> incoming\n")

    conflicted = get_conflicted_files(tmp_path)
    assert bad_file in conflicted
    assert clean_file not in conflicted
