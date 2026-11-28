"""Unit tests for Blast Radius Dry-Run Simulator and UI reporting."""

from pathlib import Path
from unittest.mock import MagicMock
import io

from shx.core.simulator import (
    SimulationItem,
    SimulationReport,
    format_size,
    is_system_path,
    is_system_process,
    simulate_command,
)
from shx.ui.console import render_simulation_report, prompt_action
from shx.core.safety.rules import RiskReport, RiskLevel


def test_format_size():
    assert format_size(0) == "0 B"
    assert format_size(500) == "500 B"
    assert format_size(1024) == "1.0 KB"
    assert format_size(14889779) == "14.2 MB"
    assert format_size(1024 * 1024 * 1024) == "1.0 GB"


def test_is_system_path(tmp_path):
    assert is_system_path(Path("/")) is True
    assert is_system_path(Path("/etc/hosts")) is True
    assert is_system_path(Path("/usr/bin/grep")) is True

    # User temp / home files are not system files
    user_file = tmp_path / "test.txt"
    user_file.write_text("hello")
    assert is_system_path(user_file) is False


def test_is_system_process():
    assert is_system_process(1, "launchd") is True
    assert is_system_process(0, "kernel_task") is True
    assert is_system_process(1234, "launchd") is True
    assert is_system_process(5678, "node") is False
    assert is_system_process(9999, "python3") is False


def test_simulate_rm_local_files(tmp_path):
    f1 = tmp_path / "a.bak"
    f2 = tmp_path / "b.bak"
    f1.write_text("content 1")
    f2.write_text("longer content 2")

    report = simulate_command(f"rm {f1} {f2}")

    assert report.strategy == "rm"
    assert report.target_category == "files"
    assert report.total_count == 2
    assert report.system_count == 0
    assert report.total_bytes == len("content 1") + len("longer content 2")
    assert "Affects: 2 files (0 system files)" in report.summary_message

    # Verify dry-run safety: files were NOT deleted
    assert f1.exists()
    assert f2.exists()


def test_simulate_rm_recursive(tmp_path):
    sub = tmp_path / "build"
    sub.mkdir()
    f1 = sub / "out.js"
    f1.write_text("console.log(1)")
    f2 = sub / "out.css"
    f2.write_text("body {}")

    report = simulate_command(f"rm -rf {sub}")

    assert report.strategy == "rm"
    assert report.total_count >= 3  # folder + 2 files
    assert report.system_count == 0
    assert report.total_bytes >= len("console.log(1)") + len("body {}")

    # Files must still exist
    assert sub.exists()
    assert f1.exists()


def test_simulate_find_delete(tmp_path):
    f1 = tmp_path / "test1.bak"
    f2 = tmp_path / "test2.bak"
    f3 = tmp_path / "test3.txt"
    f1.write_text("bak1")
    f2.write_text("bak2")
    f3.write_text("txt3")

    report = simulate_command(f"find {tmp_path} -name '*.bak' -delete")

    assert report.strategy == "find"
    assert report.target_category == "files"
    assert report.total_count == 2
    assert "Affects: 2 files (0 system files)" in report.summary_message
    assert any("test1.bak" in item.target for item in report.items)
    assert any("test2.bak" in item.target for item in report.items)

    # Dry-run check: files must not be deleted
    assert f1.exists()
    assert f2.exists()


def test_simulate_pkill(monkeypatch):
    mock_run = MagicMock()
    mock_run.return_value = MagicMock(
        stdout="48219 node\n48220 node\n",
        stderr="",
        returncode=0,
    )
    monkeypatch.setattr("subprocess.run", mock_run)

    report = simulate_command("pkill -f node")

    assert report.strategy == "process"
    assert report.target_category == "processes"
    assert report.total_count == 2
    assert report.system_count == 0
    assert report.items[0].target == "PID 48219"
    assert report.items[0].name == "node"
    assert report.summary_message == "Affects: 2 processes (0 system processes)"


def test_simulate_git_clean(monkeypatch):
    mock_run = MagicMock()
    mock_run.return_value = MagicMock(
        stdout="Would remove nonexistent_dir/\nWould remove nonexistent_temp.log\n",
        stderr="",
        returncode=0,
    )
    monkeypatch.setattr("subprocess.run", mock_run)

    report = simulate_command("git clean -fd")

    assert report.strategy == "git-clean"
    assert report.total_count == 2
    assert "Affects: 2 files (0 system files)" in report.summary_message


def test_simulate_generic_command(tmp_path):
    f1 = tmp_path / "data.log"
    f1.write_text("sample log")

    report = simulate_command(f"truncate -s 0 {f1}")

    assert report.strategy == "generic"
    assert report.total_count == 1
    assert report.total_bytes == len("sample log")


def test_render_simulation_report(monkeypatch):
    buf = io.StringIO()
    import shx.ui

    monkeypatch.setattr(shx.ui.console, "file", buf)

    rep = SimulationReport(
        command="rm -rf ./dist",
        strategy="rm",
        target_category="files",
        items=[
            SimulationItem(
                target="./dist/app.js",
                name="app.js",
                item_type="file",
                size_bytes=1024,
                is_system=False,
            ),
            SimulationItem(
                target="/etc/sample",
                name="sample",
                item_type="file",
                size_bytes=512,
                is_system=True,
            ),
        ],
        total_count=2,
        system_count=1,
        total_bytes=1536,
        summary_message="Affects: 2 files (1 system files) • Total size: 1.5 KB",
    )

    render_simulation_report(rep)
    output = buf.getvalue()

    assert "Blast Radius Dry-Run Simulation" in output
    assert "app.js" in output
    assert "SYSTEM FILE" in output
    assert "CAUTION" in output


def test_prompt_action_simulate_option(monkeypatch):
    import shx.ui

    # Test that 's' and 'simulate' are valid inputs for prompt_action
    monkeypatch.setattr(shx.ui.console, "input", lambda prompt: "s")
    rep_safe = RiskReport(command="ls", level=RiskLevel.SAFE)
    assert prompt_action(rep_safe) == "s"

    monkeypatch.setattr(shx.ui.console, "input", lambda prompt: "simulate")
    rep_dang = RiskReport(command="rm -rf /tmp/foo", level=RiskLevel.DANGEROUS)
    assert prompt_action(rep_dang) == "simulate"

    monkeypatch.setattr(shx.ui.console, "input", lambda prompt: "sim")
    rep_blocked = RiskReport(command="rm -rf /", level=RiskLevel.CRITICAL, is_blocked=True)
    assert prompt_action(rep_blocked) == "sim"

    monkeypatch.setattr(shx.ui.console, "input", lambda prompt: "al")
    assert prompt_action(rep_safe) == "al"

    monkeypatch.setattr(shx.ui.console, "input", lambda prompt: "alias")
    assert prompt_action(rep_dang) == "alias"
