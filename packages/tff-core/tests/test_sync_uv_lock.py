"""Tests for scripts/sync_uv_lock.py and release/CI lockfile guardrails."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:  # pragma: no cover
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.sync_uv_lock import (  # noqa: E402
    LockMismatch,
    WorkspacePackage,
    discover_workspace_packages,
    find_lock_mismatches,
    main,
    sync_lock_text,
    sync_uv_lock,
)


def _write_workspace(
    root: Path,
    root_toml: str,
    members: dict[str, str],
) -> None:
    (root / "pyproject.toml").write_text(root_toml, encoding="utf-8")
    for rel_path, content in members.items():
        pkg_dir = root / rel_path
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "pyproject.toml").write_text(content, encoding="utf-8")


def _pkg(
    name: str = "tff-core",
    version: str = "1.2.1",
    rel_path: str = "packages/tff-core",
) -> WorkspacePackage:
    return WorkspacePackage(name=name, version=version, rel_path=rel_path)


def test_repo_uv_lock_is_in_sync() -> None:
    assert sync_uv_lock(_REPO_ROOT, check=True) == []
    manifest = json.loads(
        (_REPO_ROOT / ".release-please-manifest.json").read_text(encoding="utf-8")
    )
    pyproject = tomllib.loads(
        (_REPO_ROOT / "packages/tff-core/pyproject.toml").read_text(encoding="utf-8")
    )
    assert manifest["packages/tff-core"] == pyproject["project"]["version"]


@pytest.mark.parametrize(
    ("root_toml", "members", "expected", "error_match"),
    [
        (
            '[tool.uv.workspace]\nmembers = ["packages/*"]\n',
            {
                "packages/b": '[project]\nname = "pkg-b"\nversion = "2.0.0"\n',
                "packages/a": '[project]\nname = "pkg-a"\nversion = "1.0.0"\n',
            },
            [
                WorkspacePackage("pkg-a", "1.0.0", "packages/a"),
                WorkspacePackage("pkg-b", "2.0.0", "packages/b"),
            ],
            None,
        ),
        (
            '[tool.uv.workspace]\nmembers = ["packages/*", "packages/a"]\n',
            {
                "packages/a": '[project]\nname = "pkg-a"\nversion = "1.0.0"\n',
            },
            [WorkspacePackage("pkg-a", "1.0.0", "packages/a")],
            None,
        ),
        (
            "[project]\nname = 'root'\n",
            {},
            None,
            "members list",
        ),
        (
            '[tool.uv.workspace]\nmembers = []\n',
            {},
            None,
            "members list",
        ),
        (
            '[tool.uv.workspace]\nmembers = [123]\n',
            {},
            None,
            "members list",
        ),
        (
            '[tool.uv.workspace]\nmembers = ["packages/*"]\n',
            {"packages/a": '[project]\nname = ""\nversion = "1.0.0"\n'},
            None,
            r"\[project\]\.name",
        ),
        (
            '[tool.uv.workspace]\nmembers = ["packages/*"]\n',
            {"packages/a": '[project]\nname = "pkg-a"\n'},
            None,
            r"\[project\]\.version",
        ),
        (
            '[tool.uv.workspace]\nmembers = ["packages/*"]\n',
            {},
            None,
            "No uv workspace packages",
        ),
    ],
)
def test_discover_workspace_packages(
    tmp_path: Path,
    root_toml: str,
    members: dict[str, str],
    expected: list[WorkspacePackage] | None,
    error_match: str | None,
) -> None:
    _write_workspace(tmp_path, root_toml, members)
    if error_match is not None:
        with pytest.raises(ValueError, match=error_match):
            discover_workspace_packages(tmp_path)
    else:
        assert discover_workspace_packages(tmp_path) == expected


def test_discover_workspace_packages_skips_non_members_and_escapes(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    (outside / "pyproject.toml").write_text(
        '[project]\nname = "evil"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    _write_workspace(
        repo,
        '[tool.uv.workspace]\nmembers = ["packages/*"]\n',
        {"packages/real": '[project]\nname = "real"\nversion = "1.0.0"\n'},
    )
    (repo / "packages" / "README.md").write_text("file", encoding="utf-8")
    (repo / "packages" / "empty-dir").mkdir()
    (repo / "packages" / "escape").symlink_to(outside)

    assert discover_workspace_packages(repo) == [
        WorkspacePackage("real", "1.0.0", "packages/real")
    ]


@pytest.mark.parametrize(
    ("lock_text", "expected", "error_match"),
    [
        (
            '[[package]]\nname = "tff-core"\nversion = "1.2.1"\nsource = { editable = "packages/tff-core" }\n',
            [],
            None,
        ),
        (
            '[[package]]\nname = "tff-core"\nversion = "0.30.0"\nsource = { editable = "packages/tff-core" }\n',
            [LockMismatch("tff-core", "packages/tff-core", "1.2.1", "0.30.0")],
            None,
        ),
        (
            '[[package]]\nname = "tff-core"\nversion = "0.30.0"\nsource = { registry = "https://pypi.org/simple" }\n',
            [LockMismatch("tff-core", "packages/tff-core", "1.2.1", None)],
            None,
        ),
        (
            (
                '[[package]]\nname = "tff-core"\nversion = "1.2.1"\nsource = { editable = "packages/tff-core" }\n'
                '[[package]]\nname = "tff-core"\nversion = "1.2.0"\nsource = { editable = "packages/tff-core" }\n'
            ),
            None,
            "Multiple editable",
        ),
        (
            'package = "not-a-list"\n',
            None,
            "list of tables",
        ),
    ],
)
def test_find_lock_mismatches(
    lock_text: str,
    expected: list[LockMismatch] | None,
    error_match: str | None,
) -> None:
    packages = [_pkg()]
    if error_match is not None:
        with pytest.raises(ValueError, match=error_match):
            find_lock_mismatches(lock_text, packages)
    else:
        assert find_lock_mismatches(lock_text, packages) == expected


@pytest.mark.parametrize(
    ("lock_text", "expected_text", "expected_count", "error_match"),
    [
        (
            'version = 1\n\n[[package]]\nname = "tff-core"\nversion = "1.2.1"\nsource = { editable = "packages/tff-core" }\n',
            'version = 1\n\n[[package]]\nname = "tff-core"\nversion = "1.2.1"\nsource = { editable = "packages/tff-core" }\n',
            0,
            None,
        ),
        (
            (
                "version = 1\r\n"
                "\r\n"
                "[[package]]\r\n"
                'name = "other"\r\n'
                'version = "0.1.0"\r\n'
                'source = { registry = "https://pypi.org/simple" }\r\n'
                "\r\n"
                "[[package]]\r\n"
                'name = "local-no-source"\r\n'
                'version = "0.2.0"\r\n'
                "\r\n"
                "[[package]]\r\n"
                'name = "extra-key"\r\n'
                'version = "0.3.0"\r\n'
                'source = { editable = "packages/tff-core", extra = true }\r\n'
                "\r\n"
                "[[package]]\r\n"
                'name = "tff-core"\r\n'
                'version = "0.30.0" # keep comment\r\n'
                'source = { editable = "packages/tff-core" }\r\n'
                "[package.metadata]\r\n"
                'version = "0.0.1"\r\n'
            ),
            (
                "version = 1\r\n"
                "\r\n"
                "[[package]]\r\n"
                'name = "other"\r\n'
                'version = "0.1.0"\r\n'
                'source = { registry = "https://pypi.org/simple" }\r\n'
                "\r\n"
                "[[package]]\r\n"
                'name = "local-no-source"\r\n'
                'version = "0.2.0"\r\n'
                "\r\n"
                "[[package]]\r\n"
                'name = "extra-key"\r\n'
                'version = "0.3.0"\r\n'
                'source = { editable = "packages/tff-core", extra = true }\r\n'
                "\r\n"
                "[[package]]\r\n"
                'name = "tff-core"\r\n'
                'version = "1.2.1" # keep comment\r\n'
                'source = { editable = "packages/tff-core" }\r\n'
                "[package.metadata]\r\n"
                'version = "0.0.1"\r\n'
            ),
            1,
            None,
        ),
        (
            '[[package]]\nname = "other"\nversion = "1.0.0"\nsource = { registry = "https://pypi.org/simple" }\n',
            None,
            0,
            "Missing editable uv.lock version entry",
        ),
        (
            '[[package]]\nname = "tff-core"\nsource = { editable = "packages/tff-core" }\n[package.metadata]\nversion = "0.1.0"\n',
            None,
            0,
            "Missing editable uv.lock version entry",
        ),
        (
            '[[package]]\nname = "tff-core"\nversion = 123\nsource = { editable = "packages/tff-core" }\n',
            None,
            0,
            "Missing editable uv.lock version entry",
        ),
    ],
)
def test_sync_lock_text(
    lock_text: str,
    expected_text: str | None,
    expected_count: int,
    error_match: str | None,
) -> None:
    packages = [_pkg()]
    if error_match is not None:
        with pytest.raises(ValueError, match=error_match):
            sync_lock_text(lock_text, packages)
    else:
        updated, mismatches = sync_lock_text(lock_text, packages)
        assert updated == expected_text
        assert len(mismatches) == expected_count


def test_sync_lock_text_raises_when_version_line_unmatched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.sync_uv_lock as mod

    lock_text = (
        '[[package]]\nname = "tff-core"\nversion = "0.30.0"\n'
        'source = { editable = "packages/tff-core" }\n'
    )
    monkeypatch.setattr(mod, "_VERSION_LINE_RE", re.compile(r"(?!x)x"))
    with pytest.raises(ValueError, match="Could not locate top-level version field"):
        sync_lock_text(lock_text, [_pkg()])


def test_sync_lock_text_stops_before_subtable_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.sync_uv_lock as mod

    lock_text = (
        '[[package]]\nname = "tff-core"\n'
        'source = { editable = "packages/tff-core" }\n'
        "[package.metadata]\n"
        'version = "0.30.0"\n'
    )
    # Force mismatch detection to bypass missing top-level version and exercise the
    # subtable guard inside sync_lock_text directly.
    monkeypatch.setattr(
        mod,
        "find_lock_mismatches",
        lambda _text, _pkgs: [LockMismatch("tff-core", "packages/tff-core", "1.2.1", "0.30.0")],
    )
    with pytest.raises(ValueError, match="Could not locate top-level version field"):
        sync_lock_text(lock_text, [_pkg()])


@pytest.mark.parametrize(
    ("locked_version", "argv", "expected_rc", "expected_locked_after", "stream", "needle"),
    [
        ("1.2.1", ["--check"], 0, "1.2.1", "out", "in sync"),
        ("0.30.0", ["--check"], 1, "0.30.0", "err", "out of sync"),
        ("0.30.0", [], 0, "1.2.1", "out", "0.30.0 -> 1.2.1"),
        ("1.2.1", [], 0, "1.2.1", "out", "already in sync"),
        (None, ["--check"], 1, None, "err", "uv.lock=missing"),
    ],
)
def test_sync_uv_lock_cli(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    locked_version: str | None,
    argv: list[str],
    expected_rc: int,
    expected_locked_after: str | None,
    stream: str,
    needle: str,
) -> None:
    _write_workspace(
        tmp_path,
        '[tool.uv.workspace]\nmembers = ["packages/*"]\n',
        {"packages/tff-core": '[project]\nname = "tff-core"\nversion = "1.2.1"\n'},
    )
    lock_path = tmp_path / "uv.lock"
    if locked_version is None:
        lock_text = 'version = 1\n'
    else:
        lock_text = (
            'version = 1\n\n[[package]]\nname = "tff-core"\n'
            f'version = "{locked_version}"\n'
            'source = { editable = "packages/tff-core" }\n'
        )
    lock_path.write_text(lock_text, encoding="utf-8")

    rc = main([*argv, "--repo-root", str(tmp_path)])
    captured = capsys.readouterr()

    assert rc == expected_rc
    assert needle in (captured.out if stream == "out" else captured.err)
    if expected_locked_after is not None:
        assert f'version = "{expected_locked_after}"' in lock_path.read_text(encoding="utf-8")


def test_sync_uv_lock_cli_missing_lockfile(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_workspace(
        tmp_path,
        '[tool.uv.workspace]\nmembers = ["packages/*"]\n',
        {"packages/tff-core": '[project]\nname = "tff-core"\nversion = "1.2.1"\n'},
    )
    assert main(["--check", "--repo-root", str(tmp_path)]) == 1
    assert "Error:" in capsys.readouterr().err


def test_sync_uv_lock_satisfies_real_uv_lock_check(tmp_path: Path) -> None:
    uv_bin = shutil.which("uv")
    assert uv_bin is not None, "uv executable is required for lock check test"

    shutil.copy(_REPO_ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    shutil.copy(_REPO_ROOT / "uv.lock", tmp_path / "uv.lock")
    pkg_dir = tmp_path / "packages/tff-core"
    pkg_dir.mkdir(parents=True)
    member_toml = (_REPO_ROOT / "packages/tff-core/pyproject.toml").read_text(
        encoding="utf-8"
    )
    current_version = tomllib.loads(member_toml)["project"]["version"]
    bumped_version = "9.9.9"
    (pkg_dir / "pyproject.toml").write_text(
        member_toml.replace(f'version = "{current_version}"', f'version = "{bumped_version}"', 1),
        encoding="utf-8",
    )

    original_lock = (tmp_path / "uv.lock").read_text(encoding="utf-8")
    before = subprocess.run(
        [uv_bin, "lock", "--check", "--offline", "--no-cache"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert before.returncode != 0

    mismatches = sync_uv_lock(tmp_path)
    assert mismatches == [
        LockMismatch("tff-core", "packages/tff-core", bumped_version, current_version)
    ]

    updated_lock = (tmp_path / "uv.lock").read_text(encoding="utf-8")
    diff_lines = [
        (old, new)
        for old, new in zip(original_lock.splitlines(), updated_lock.splitlines(), strict=True)
        if old != new
    ]
    assert diff_lines == [(f'version = "{current_version}"', f'version = "{bumped_version}"')]

    after = subprocess.run(
        [uv_bin, "lock", "--check", "--offline", "--no-cache"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert after.returncode == 0, after.stderr


def test_release_and_ci_guardrail_wiring() -> None:
    rp_wf = yaml.safe_load(
        (_REPO_ROOT / ".github/workflows/release-please.yml").read_text(encoding="utf-8")
    )
    rp_outputs = rp_wf["jobs"]["release-please"]["outputs"]
    assert rp_outputs["prs_created"] == "${{ steps.release.outputs.prs_created }}"
    assert "headBranchName" in rp_outputs["pr_head_branch"]

    sync_job = rp_wf["jobs"]["sync-uv-lock"]
    assert sync_job["needs"] == "release-please"
    assert sync_job["if"] == (
        "${{ needs.release-please.outputs.prs_created == 'true' && "
        "needs.release-please.outputs.pr_head_branch != '' }}"
    )
    checkout_step = sync_job["steps"][0]
    assert re.fullmatch(
        r"actions/checkout@[0-9a-f]{40}",
        checkout_step["uses"],
    )
    sync_run = sync_job["steps"][1]["run"]
    assert "^release-please--" in sync_run
    assert "python3 scripts/sync_uv_lock.py\n" in sync_run
    assert "python3 scripts/sync_uv_lock.py --check" in sync_run

    ci_wf = yaml.safe_load(
        (_REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    )
    ci_runs = [step.get("run", "") for step in ci_wf["jobs"]["test"]["steps"]]
    sync_idx = next(i for i, cmd in enumerate(ci_runs) if "uv sync --all-extras --frozen" in cmd)
    check_idx = next(
        i for i, cmd in enumerate(ci_runs) if "uv run --frozen python scripts/sync_uv_lock.py --check" in cmd
    )
    assert check_idx == sync_idx + 1

    pre_push = (_REPO_ROOT / ".githooks/pre-push").read_text(encoding="utf-8")
    assert pre_push.index("uv run --frozen python scripts/sync_uv_lock.py --check") < pre_push.index(
        "uv run ruff check ."
    )

    makefile = (_REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    lint_block = makefile.split("\nlint:\n", 1)[1].split("\n\n", 1)[0]
    lint_lines = [line.strip() for line in lint_block.splitlines() if line.strip()]
    assert lint_lines[0] == "uv run --frozen python scripts/sync_uv_lock.py --check"
