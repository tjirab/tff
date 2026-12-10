from conftest import _make_finding
import os
import time
from pathlib import Path
from datetime import datetime, timedelta
from unittest.mock import patch

from tff.core.logs import (
    serialize_finding,
    get_lint_json_data,
    get_health_json_data,
    save_log,
    collect_stats,
    render_ascii_chart,
    is_logging_disabled,
    is_debug_enabled,
    setup_cli_logging,
)


def test_serialize_finding():
    finding = _make_finding(
        check="banselectstar",
        severity="error",
        message="Do not use SELECT * in marts.",
        model="model_a",
        path="models/marts/model_a.sql",
    )
    serialized = serialize_finding(finding)
    assert serialized == {
        "check": "banselectstar",
        "severity": "error",
        "message": "Do not use SELECT * in marts.",
        "model": "model_a",
        "path": "models/marts/model_a.sql",
    }

    with_span = _make_finding(
        check="banselectstar",
        severity="error",
        message="Do not use SELECT * in marts.",
        model="model_a",
        path="models/marts/model_a.sql",
        line=4,
        col=3,
        end_line=4,
        end_col=4,
    )
    assert serialize_finding(with_span) == {
        "check": "banselectstar",
        "severity": "error",
        "message": "Do not use SELECT * in marts.",
        "model": "model_a",
        "path": "models/marts/model_a.sql",
        "line": 4,
        "col": 3,
        "end_line": 4,
        "end_col": 4,
    }


def test_get_lint_json_data():
    findings = [
        _make_finding(
            check="banselectstar",
            severity="error",
            message="Error 1",
            model="model_a",
            path="models/marts/model_a.sql",
        ),
        _make_finding(
            check="columnnames",
            severity="warning",
            message="Warning 1",
            model="model_b",
            path="models/marts/model_b.sql",
        ),
    ]

    # Test passing level with fail_level="error" (fails because there's an error)
    data = get_lint_json_data(findings, models_checked=5, fail_level="error")
    assert data["command"] == "lint"
    assert data["models_checked"] == 5
    assert data["errors_count"] == 1
    assert data["warnings_count"] == 1
    assert data["passed"] is False
    assert len(data["findings"]) == 2

    # Test passing level with findings that have no errors
    only_warnings = [findings[1]]
    data_warn = get_lint_json_data(only_warnings, models_checked=3, fail_level="error")
    assert data_warn["passed"] is True

    # Test passing level with fail_level="warning" (fails because there is a warning)
    data_warn_fail = get_lint_json_data(only_warnings, models_checked=3, fail_level="warning")
    assert data_warn_fail["passed"] is False

    # Test with duration
    data_duration = get_lint_json_data(findings, models_checked=5, fail_level="error", duration=0.4567)
    assert data_duration["duration_seconds"] == 0.457


def test_get_health_json_data():
    scores = {
        "overall_score": 85.5,
        "category_scores": {
            "Connascence of Name (CoN)": 90.0,
            "Quality & Metadata (Non-Connascence)": 81.0,
        },
        "check_scores": {
            "banselectstar": 100.0,
            "nomissingowner": 50.0,
        },
        "enabled_checks": {"banselectstar", "nomissingowner"},
        "check_findings": {
            "nomissingowner": [
                _make_finding(
                    check="nomissingowner",
                    severity="warning",
                    message="Missing owner.",
                    model="model_b",
                    path="models/marts/model_b.sql",
                )
            ]
        },
    }

    data = get_health_json_data(scores, models_checked=10)
    assert data["command"] == "health"
    assert data["overall_score"] == 85.5
    assert data["models_checked"] == 10
    assert data["category_scores"] == {
        "Connascence of Name (CoN)": 90.0,
        "Quality & Metadata (Non-Connascence)": 81.0,
    }
    assert data["check_scores"] == {
        "banselectstar": 100.0,
        "nomissingowner": 50.0,
    }
    assert data["enabled_checks"] == ["banselectstar", "nomissingowner"]
    assert len(data["findings"]) == 1
    assert data["findings"][0]["check"] == "nomissingowner"
    assert "duration_seconds" not in data

    # Test with duration
    data_dur = get_health_json_data(scores, models_checked=10, duration=0.8888)
    assert data_dur["duration_seconds"] == 0.889


def test_save_log_and_pruning(tmp_path: Path):
    # Setup folders under tmp_path
    lint_dir = tmp_path / ".tff_logs" / "lint"
    lint_dir.mkdir(parents=True)

    # 1. Create a log file that is 61 days old
    old_file = lint_dir / "old_run.log"
    old_file.touch()
    old_mtime = time.time() - (61 * 24 * 3600)
    os.utime(old_file, (old_mtime, old_mtime))

    # 2. Create a log file that is 10 days old
    recent_file = lint_dir / "recent_run.log"
    recent_file.touch()
    recent_mtime = time.time() - (10 * 24 * 3600)
    os.utime(recent_file, (recent_mtime, recent_mtime))

    # 3. Save a new log
    data = {"test": "data"}
    new_log_path = save_log(tmp_path, "lint", data)

    # Verify new log was written
    assert new_log_path.exists()
    assert new_log_path.parent.name == "lint"

    # Verify old file was deleted during pruning
    assert not old_file.exists()

    # Verify recent file is still kept
    assert recent_file.exists()


@patch("pathlib.Path.unlink")
def test_save_log_pruning_handles_exception(mock_unlink, tmp_path: Path):
    mock_unlink.side_effect = OSError("Permission denied")

    lint_dir = tmp_path / ".tff_logs" / "lint"
    lint_dir.mkdir(parents=True)

    old_file = lint_dir / "old_run.log"
    old_file.touch()
    old_mtime = time.time() - (61 * 24 * 3600)
    os.utime(old_file, (old_mtime, old_mtime))

    # This should not raise an exception, because it's caught and passed
    new_log_path = save_log(tmp_path, "lint", {"test": "data"})
    assert new_log_path.exists()
    mock_unlink.assert_called_once()


def test_collect_stats(tmp_path: Path):
    # Test empty log folders
    stats = collect_stats(tmp_path, days=7)
    assert stats == []

    # Setup directories
    health_dir = tmp_path / ".tff_logs" / "health"
    health_dir.mkdir(parents=True)
    lint_dir = tmp_path / ".tff_logs" / "lint"
    lint_dir.mkdir(parents=True)

    # Helper to write log with timestamp
    def write_log(directory, filename, timestamp, payload):
        log_file = directory / filename
        data = {"timestamp": timestamp, **payload}
        import json
        with open(log_file, "w", encoding="utf-8") as f:
            json.dump(data, f)

    # Write some logs
    # 2 days ago:
    two_days_ago_dt = datetime.now() - timedelta(days=2)
    write_log(health_dir, "h1.log", two_days_ago_dt.astimezone().isoformat(), {"overall_score": 90.0})
    write_log(lint_dir, "l1.log", two_days_ago_dt.astimezone().isoformat(), {"errors_count": 1, "warnings_count": 0})

    # Today (first run):
    today_dt_1 = datetime.now() - timedelta(minutes=10)
    write_log(health_dir, "h2.log", today_dt_1.astimezone().isoformat(), {"overall_score": 95.0})
    # Today (second run):
    today_dt_2 = datetime.now()
    write_log(health_dir, "h3.log", today_dt_2.astimezone().isoformat(), {"overall_score": 98.0})
    write_log(lint_dir, "l2.log", today_dt_2.astimezone().isoformat(), {"errors_count": 0, "warnings_count": 1})

    stats = collect_stats(tmp_path, days=3)
    assert len(stats) == 3

    # Check today-2
    assert stats[0]["health_score"] == 90.0
    assert stats[0]["errors_count"] == 1
    assert stats[0]["warnings_count"] == 0

    # Check today-1 (carried forward)
    assert stats[1]["health_score"] == 90.0
    assert stats[1]["errors_count"] == 1
    assert stats[1]["warnings_count"] == 0

    # Check today (final run of today)
    assert stats[2]["health_score"] == 98.0
    assert stats[2]["errors_count"] == 0
    assert stats[2]["warnings_count"] == 1


def test_render_ascii_chart():
    # Test no data
    assert render_ascii_chart([], [], height=5) == "  (No data)"

    # Test single point/flat line
    dates = ["2026-07-01", "2026-07-02"]
    values = [90.0, 90.0]
    chart = render_ascii_chart(values, dates, height=5, is_percentage=True)
    assert "90.0%" in chart
    assert "●" in chart
    assert "─" in chart

    # Test non-percentage rendering (e.g. violation counts)
    chart_non_pct = render_ascii_chart(values, dates, height=5, is_percentage=False)
    assert "   90 " in chart_non_pct
    assert "●" in chart_non_pct

    # Test invalid dates fall back gracefully
    invalid_dates = ["invalid-date-1", "invalid-date-2"]
    chart_invalid_dates = render_ascii_chart(values, invalid_dates, height=5, is_percentage=True)
    assert "invali" in chart_invalid_dates

    # Test values going up
    values_up = [80.0, 100.0]
    chart_up = render_ascii_chart(values_up, dates, height=3, is_percentage=True)
    assert "●" in chart_up
    assert "╭" in chart_up or "╯" in chart_up or "│" in chart_up

    # Test values going down
    values_down = [100.0, 80.0]
    chart_down = render_ascii_chart(values_down, dates, height=3, is_percentage=True)
    assert "●" in chart_down
    assert "╮" in chart_down or "╰" in chart_down or "│" in chart_down

    # Test date labels are spaced cleanly without collisions (col_spacing=8)
    multi_dates = ["2026-07-01", "2026-07-02", "2026-07-03"]
    multi_values = [10.0, 20.0, 30.0]
    chart_multi = render_ascii_chart(multi_values, multi_dates, height=4)
    assert "Jul 01  Jul 02  Jul 03  " in chart_multi


def test_collect_stats_corrupt_files(tmp_path: Path):
    health_dir = tmp_path / ".tff_logs" / "health"
    health_dir.mkdir(parents=True)
    lint_dir = tmp_path / ".tff_logs" / "lint"
    lint_dir.mkdir(parents=True)

    # Write corrupt JSON files
    with open(health_dir / "corrupt.log", "w", encoding="utf-8") as f:
        f.write("invalid json content")
    with open(lint_dir / "corrupt.log", "w", encoding="utf-8") as f:
        f.write("invalid json content")

    # Collect stats (should pass without raising exceptions, and return empty list since no valid logs exist)
    stats = collect_stats(tmp_path, days=7)
    assert stats == []


def test_collect_stats_multiple_project_roots(tmp_path: Path):
    r1 = tmp_path / "repo1"
    r2 = tmp_path / "repo2"
    r1.mkdir()
    r2.mkdir()

    # Empty roots return empty list
    assert collect_stats([r1, r2], days=7) == []

    import json
    # Setup directories
    (r1 / ".tff_logs" / "health").mkdir(parents=True)
    (r1 / ".tff_logs" / "lint").mkdir(parents=True)
    (r2 / ".tff_logs" / "health").mkdir(parents=True)
    (r2 / ".tff_logs" / "lint").mkdir(parents=True)

    today = datetime.now()
    # repo1 log: score 80.0, models_checked 10, errors 1, warnings 2
    with open(r1 / ".tff_logs" / "health" / "h1.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": today.astimezone().isoformat(), "overall_score": 80.0, "models_checked": 10}, f)
    with open(r1 / ".tff_logs" / "lint" / "l1.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": today.astimezone().isoformat(), "errors_count": 1, "warnings_count": 2}, f)

    # repo2 log: score 100.0, models_checked 10, errors 2, warnings 1
    with open(r2 / ".tff_logs" / "health" / "h2.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": today.astimezone().isoformat(), "overall_score": 100.0, "models_checked": 10}, f)
    with open(r2 / ".tff_logs" / "lint" / "l2.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": today.astimezone().isoformat(), "errors_count": 2, "warnings_count": 1}, f)

    stats = collect_stats([r1, r2], days=1)
    assert len(stats) == 1
    # Aggregated health score: (80*10 + 100*10) / 20 = 90.0
    assert stats[0]["health_score"] == 90.0
    # Aggregated errors: 1 + 2 = 3
    assert stats[0]["errors_count"] == 3
    # Aggregated warnings: 2 + 1 = 3
    assert stats[0]["warnings_count"] == 3

    # Test when models_checked is not present
    r3 = tmp_path / "repo3"
    r4 = tmp_path / "repo4"
    r3.mkdir()
    r4.mkdir()
    (r3 / ".tff_logs" / "health").mkdir(parents=True)
    (r4 / ".tff_logs" / "health").mkdir(parents=True)
    with open(r3 / ".tff_logs" / "health" / "h.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": today.astimezone().isoformat(), "overall_score": 70.0}, f)
    with open(r4 / ".tff_logs" / "health" / "h.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": today.astimezone().isoformat(), "overall_score": 90.0}, f)
    stats2 = collect_stats([r3, r4], days=1)
    assert stats2[0]["health_score"] == 80.0


def test_is_logging_disabled(monkeypatch):
    monkeypatch.delenv("TFF_NO_LOG", raising=False)
    assert not is_logging_disabled()

    monkeypatch.setenv("TFF_NO_LOG", "1")
    assert is_logging_disabled()

    monkeypatch.setenv("TFF_NO_LOG", "true")
    assert is_logging_disabled()

    monkeypatch.setenv("TFF_NO_LOG", "yes")
    assert is_logging_disabled()

    monkeypatch.setenv("TFF_NO_LOG", "0")
    assert not is_logging_disabled()


def test_save_log_no_log_flag(tmp_path: Path):
    res = save_log(tmp_path, "lint", {"test": "data"}, no_log=True)
    assert res is None
    assert not (tmp_path / ".tff_logs").exists()


def test_save_log_env_disabled(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TFF_NO_LOG", "1")
    res = save_log(tmp_path, "lint", {"test": "data"})
    assert res is None
    assert not (tmp_path / ".tff_logs").exists()


def test_is_debug_enabled(monkeypatch):
    import argparse

    monkeypatch.delenv("TFF_DEBUG", raising=False)
    assert not is_debug_enabled()

    monkeypatch.setenv("TFF_DEBUG", "1")
    assert is_debug_enabled()

    monkeypatch.setenv("TFF_DEBUG", "true")
    assert is_debug_enabled()

    monkeypatch.setenv("TFF_DEBUG", "yes")
    assert is_debug_enabled()

    monkeypatch.setenv("TFF_DEBUG", "0")
    assert not is_debug_enabled()

    monkeypatch.delenv("TFF_DEBUG")
    # With args
    ns = argparse.Namespace(debug=True)
    assert is_debug_enabled(ns)

    ns_false = argparse.Namespace(debug=False)
    assert not is_debug_enabled(ns_false)


def test_setup_cli_logging():
    import logging

    setup_cli_logging(debug=True)
    assert logging.getLogger().level == logging.DEBUG

    setup_cli_logging(debug=False)
    assert logging.getLogger().level == logging.ERROR


def test_collect_stats_chronological_traversal_edge_cases(tmp_path: Path):
    health_dir = tmp_path / ".tff_logs" / "health"
    health_dir.mkdir(parents=True)
    lint_dir = tmp_path / ".tff_logs" / "lint"
    lint_dir.mkdir(parents=True)

    import json
    base = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)

    # 4 days ago: run 1
    t_4d = (base - timedelta(days=4)).astimezone()
    with open(health_dir / "h_4d.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_4d.isoformat(), "overall_score": 60.0, "models_checked": 5}, f)
    with open(lint_dir / "l_4d.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_4d.isoformat(), "errors_count": 5, "warnings_count": 10}, f)

    # 2 days ago: run 1 (morning) and run 2 (evening)
    t_2d_am = (base - timedelta(days=2)).replace(hour=9).astimezone()
    t_2d_pm = (base - timedelta(days=2)).replace(hour=18).astimezone()
    with open(health_dir / "h_2d_am.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_2d_am.isoformat(), "overall_score": 75.0, "models_checked": 5}, f)
    with open(health_dir / "h_2d_pm.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_2d_pm.isoformat(), "overall_score": 85.0, "models_checked": 5}, f)
    with open(lint_dir / "l_2d_am.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_2d_am.isoformat(), "errors_count": 3, "warnings_count": 6}, f)
    with open(lint_dir / "l_2d_pm.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_2d_pm.isoformat(), "errors_count": 1, "warnings_count": 2}, f)

    # Today: run 1, run 2, run 3
    t_today_1 = base.replace(hour=10).astimezone()
    t_today_2 = base.replace(hour=11).astimezone()
    t_today_3 = base.replace(hour=12).astimezone()
    with open(health_dir / "h_today_1.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_today_1.isoformat(), "overall_score": 90.0, "models_checked": 5}, f)
    with open(health_dir / "h_today_2.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_today_2.isoformat(), "overall_score": 92.0, "models_checked": 5}, f)
    with open(health_dir / "h_today_3.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_today_3.isoformat(), "overall_score": 99.0, "models_checked": 5}, f)

    with open(lint_dir / "l_today_1.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_today_1.isoformat(), "errors_count": 1, "warnings_count": 1}, f)
    with open(lint_dir / "l_today_2.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_today_2.isoformat(), "errors_count": 0, "warnings_count": 1}, f)
    with open(lint_dir / "l_today_3.log", "w", encoding="utf-8") as f:
        json.dump({"timestamp": t_today_3.isoformat(), "errors_count": 0, "warnings_count": 0}, f)

    # Request 6 days of history: days -5, -4, -3, -2, -1, 0
    stats = collect_stats(tmp_path, days=6)
    assert len(stats) == 6

    # Day -5 (before any logs exist)
    assert stats[0]["health_score"] is None
    assert stats[0]["errors_count"] is None
    assert stats[0]["warnings_count"] is None

    # Day -4 (4d ago log)
    assert stats[1]["health_score"] == 60.0
    assert stats[1]["errors_count"] == 5
    assert stats[1]["warnings_count"] == 10

    # Day -3 (carried forward from 4d ago)
    assert stats[2]["health_score"] == 60.0
    assert stats[2]["errors_count"] == 5
    assert stats[2]["warnings_count"] == 10

    # Day -2 (latest from 2d ago: evening run)
    assert stats[3]["health_score"] == 85.0
    assert stats[3]["errors_count"] == 1
    assert stats[3]["warnings_count"] == 2

    # Day -1 (carried forward from 2d ago evening)
    assert stats[4]["health_score"] == 85.0
    assert stats[4]["errors_count"] == 1
    assert stats[4]["warnings_count"] == 2

    # Day 0 / today (latest of today: run 3)
    assert stats[5]["health_score"] == 99.0
    assert stats[5]["errors_count"] == 0
    assert stats[5]["warnings_count"] == 0





