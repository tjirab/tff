#!/usr/bin/env python3
"""Synchronize or verify editable workspace package versions in uv.lock."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import sys
import tomllib
from typing import Sequence

_VERSION_LINE_RE = re.compile(
    r'^(\s*version\s*=\s*)(?:"[^"]*"|\'[^\']*\')(\s*(?:#.*)?\r?\n?)$'
)


@dataclass(frozen=True)
class WorkspacePackage:
    """Editable workspace member discovered from pyproject.toml."""

    name: str
    version: str
    rel_path: str


@dataclass(frozen=True)
class LockMismatch:
    """Version mismatch between a workspace package and uv.lock."""

    name: str
    rel_path: str
    expected_version: str
    locked_version: str | None


def discover_workspace_packages(repo_root: Path) -> list[WorkspacePackage]:
    """Discover editable uv workspace packages and their declared versions."""
    root_pyproject = repo_root / "pyproject.toml"
    data = tomllib.loads(root_pyproject.read_text(encoding="utf-8"))
    members = data.get("tool", {}).get("uv", {}).get("workspace", {}).get("members")
    if (
        not isinstance(members, list)
        or not members
        or not all(isinstance(m, str) for m in members)
    ):
        raise ValueError(
            "Root pyproject.toml must define a non-empty [tool.uv.workspace].members list."
        )

    resolved_root = repo_root.resolve()
    seen: set[Path] = set()
    packages: list[WorkspacePackage] = []

    for pattern in members:
        for candidate in sorted(repo_root.glob(pattern)):
            if not candidate.is_dir():
                continue
            resolved_dir = candidate.resolve()
            if not resolved_dir.is_relative_to(resolved_root) or resolved_dir in seen:
                continue
            member_pyproject = resolved_dir / "pyproject.toml"
            if not member_pyproject.is_file():
                continue
            seen.add(resolved_dir)
            member_data = tomllib.loads(member_pyproject.read_text(encoding="utf-8"))
            project = member_data.get("project", {})
            name = project.get("name")
            version = project.get("version")
            if not isinstance(name, str) or not name:
                raise ValueError(f"Missing valid [project].name in {member_pyproject}")
            if not isinstance(version, str) or not version:
                raise ValueError(
                    f"Missing valid [project].version in {member_pyproject}"
                )
            rel_path = resolved_dir.relative_to(resolved_root).as_posix()
            packages.append(
                WorkspacePackage(name=name, version=version, rel_path=rel_path)
            )

    if not packages:
        raise ValueError("No uv workspace packages found matching configured members.")

    return sorted(packages, key=lambda pkg: pkg.rel_path)


def find_lock_mismatches(
    lock_text: str, packages: Sequence[WorkspacePackage]
) -> list[LockMismatch]:
    """Return mismatches between workspace packages and editable entries in uv.lock."""
    data = tomllib.loads(lock_text)
    entries = data.get("package", [])
    if not isinstance(entries, list):
        raise ValueError("uv.lock 'package' field must be a list of tables.")

    mismatches: list[LockMismatch] = []
    for pkg in packages:
        matches = [
            entry
            for entry in entries
            if isinstance(entry, dict)
            and entry.get("name") == pkg.name
            and entry.get("source") == {"editable": pkg.rel_path}
        ]
        if not matches:
            mismatches.append(
                LockMismatch(pkg.name, pkg.rel_path, pkg.version, None)
            )
            continue
        if len(matches) > 1:
            raise ValueError(
                f"Multiple editable uv.lock entries found for {pkg.name!r} ({pkg.rel_path})."
            )
        locked_version = matches[0].get("version")
        if locked_version != pkg.version:
            mismatches.append(
                LockMismatch(
                    pkg.name,
                    pkg.rel_path,
                    pkg.version,
                    locked_version if isinstance(locked_version, str) else None,
                )
            )

    return mismatches


def _split_package_segments(lock_text: str) -> list[list[str]]:
    """Split uv.lock into a preamble and per-[[package]] line segments."""
    segments: list[list[str]] = [[]]
    for line in lock_text.splitlines(keepends=True):
        if line.strip() == "[[package]]":
            segments.append([line])
        else:
            segments[-1].append(line)
    return segments


def sync_lock_text(
    lock_text: str, packages: Sequence[WorkspacePackage]
) -> tuple[str, list[LockMismatch]]:
    """Surgically update mismatched editable package version lines in uv.lock text."""
    mismatches = find_lock_mismatches(lock_text, packages)
    if not mismatches:
        return lock_text, []

    missing = [m for m in mismatches if m.locked_version is None]
    if missing:
        details = ", ".join(f"{m.name} ({m.rel_path})" for m in missing)
        raise ValueError(
            f"Missing editable uv.lock version entry for: {details}. Run 'uv lock' to regenerate."
        )

    targets = {(m.name, m.rel_path): m for m in mismatches}
    segments = _split_package_segments(lock_text)
    updated_keys: set[tuple[str, str]] = set()

    for segment in segments[1:]:
        parsed = tomllib.loads("".join(segment))
        entry = parsed["package"][0]
        source = entry.get("source")
        if not isinstance(source, dict):
            continue
        editable_path = source.get("editable")
        if not isinstance(editable_path, str):
            continue
        key = (entry.get("name"), editable_path)
        if key not in targets or source != {"editable": editable_path}:
            continue
        target = targets[key]
        replaced = False
        for idx in range(1, len(segment)):
            line = segment[idx]
            if line.lstrip().startswith("["):
                break
            match = _VERSION_LINE_RE.match(line)
            if match:
                segment[idx] = (
                    f'{match.group(1)}"{target.expected_version}"{match.group(2)}'
                )
                replaced = True
                break
        if not replaced:
            raise ValueError(
                f"Could not locate top-level version field for {target.name!r} ({target.rel_path})."
            )
        updated_keys.add(key)

    updated_text = "".join("".join(segment) for segment in segments)
    remaining = find_lock_mismatches(updated_text, packages)
    if remaining or updated_keys != set(targets):  # pragma: no cover
        raise ValueError("Failed to synchronize all editable package entries in uv.lock.")
    return updated_text, mismatches


def sync_uv_lock(repo_root: Path, *, check: bool = False) -> list[LockMismatch]:
    """Verify or update editable workspace package versions in repo_root/uv.lock."""
    packages = discover_workspace_packages(repo_root)
    lock_path = repo_root / "uv.lock"
    lock_text = lock_path.read_text(encoding="utf-8")
    if check:
        return find_lock_mismatches(lock_text, packages)

    updated_text, mismatches = sync_lock_text(lock_text, packages)
    if mismatches:
        with lock_path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(updated_text)
    return mismatches


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for synchronizing or checking uv.lock versions."""
    parser = argparse.ArgumentParser(
        description="Synchronize or verify editable workspace package versions in uv.lock."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify uv.lock matches workspace pyproject.toml versions without modifying files.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root containing pyproject.toml and uv.lock.",
    )
    args = parser.parse_args(argv)

    try:
        mismatches = sync_uv_lock(args.repo_root, check=args.check)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.check:
        if mismatches:
            print("uv.lock editable package versions are out of sync:", file=sys.stderr)
            for mismatch in mismatches:
                locked = mismatch.locked_version if mismatch.locked_version is not None else "missing"
                print(
                    f"  - {mismatch.name} ({mismatch.rel_path}): "
                    f"uv.lock={locked}, pyproject.toml={mismatch.expected_version}",
                    file=sys.stderr,
                )
            print("Run 'python3 scripts/sync_uv_lock.py' to update.", file=sys.stderr)
            return 1
        print("uv.lock editable package versions are in sync.")
        return 0

    if mismatches:
        for mismatch in mismatches:
            print(
                f"Updated {mismatch.name} ({mismatch.rel_path}): "
                f"{mismatch.locked_version} -> {mismatch.expected_version}"
            )
    else:
        print("uv.lock editable package versions are already in sync.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
