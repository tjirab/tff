"""GitHub Action runner, baseline diff calculator, and PR comment generator for tff."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Sequence
import urllib.error
import urllib.request

from tff.core.adapter import (
    call_adapter_run_checks,
    detect_provider,
    get_adapter,
    normalize_project_roots,
)
from tff.core.config import is_safe_mode, load_fitness_config, safe_mode_env
from tff.core.formatters import emit_github_annotations
from tff.core.health import (
    _get_action_phrase,
    calculate_health_scores,
    render_health_report,
)
from tff.core.registry import registry
from tff.core.report import CONNASCENCE_CATEGORIES, LintFinding, _format_connascence_tag
from tff.core.utils.paths import is_finding_in_files

logger = logging.getLogger(__name__)

PR_COMMENT_MARKER = "<!-- tff-pr-comment -->"


def resolve_comment_tag(
    comment_tag: str | None = None,
    project_root: Path | str | Sequence[Path | str] | None = None,
) -> str | None:
    """Resolve the scoped PR comment tag from explicit input or normalized project directory path."""
    if comment_tag:
        clean = comment_tag.strip().strip(":").strip()
        if clean:
            return clean

    if project_root is not None:
        if not isinstance(project_root, (str, Path)):
            roots = list(project_root)
            if not roots:
                return None
            if len(roots) == 1:
                project_root = roots[0]
            else:
                sub_tags = [resolve_comment_tag(None, p) for p in roots]
                valid_tags = [t for t in sub_tags if t]
                return "-".join(valid_tags) if valid_tags else None

        p = Path(project_root)
        p_str = str(p).strip()
        if p_str in (".", "./", ""):
            return None

        cwd = Path.cwd().resolve()
        p_resolved = p.resolve()
        if p_resolved == cwd:
            return None
        try:
            rel = p_resolved.relative_to(cwd)
            slug = str(rel).replace("/", "-").replace("\\", "-").strip("-")
            if slug and slug != ".":
                return slug
        except ValueError:
            pass

        parts = [part for part in p.parts if part not in (".", "/", "\\", "")]
        if parts:
            return "-".join(parts).replace("/", "-").replace("\\", "-").strip("-")

    return None


def get_comment_marker(tag: str | None = None) -> str:
    """Return the scoped HTML comment marker used to identify tff PR comments."""
    if tag:
        clean = tag.strip().strip(":").strip()
        if clean:
            return f"<!-- tff-pr-comment:{clean} -->"
    return PR_COMMENT_MARKER

AUTOFIXABLE_CHECKS = {
    "filenameequalsmodelname",
    "filename_equals_modelname",
}

REMEDIATION_SNIPPET = (
    "```bash\n# Remediate autofixable violations locally:\ntff lint --fix --staged\n```"
)


def is_autofixable(finding: dict[str, Any] | LintFinding) -> bool:
    """Determine whether a lint finding can be resolved via tff lint --fix."""
    chk = str(
        finding.check
        if isinstance(finding, LintFinding)
        else finding.get("check") or ""
    )
    rule_def = registry.get(chk)
    if rule_def is not None and rule_def.is_fixable:
        return True
    norm = chk.lower().replace("-", "").replace("_", "").replace(" ", "")
    return norm in {
        c.lower().replace("-", "").replace("_", "").replace(" ", "")
        for c in AUTOFIXABLE_CHECKS
    }


def _format_check_cell(check_name: str) -> str:
    """Format check name with documentation hyperlink if available."""
    if not check_name:
        return "`unknown`"
    url = registry.get_docs_url(check_name)
    if url:
        return f"[`{check_name}`]({url})"
    return f"`{check_name}`"


def _make_markdown_progress_bar(score: float, width: int = 10) -> str:
    """Generate a clean Unicode block progress bar for Markdown tables."""
    filled = int(round(score / 100 * width))
    return "█" * filled + "░" * (width - filled)


def _get_coupling_tag(check: str) -> str:
    """Resolve short coupling tag for a check name."""
    cat = CONNASCENCE_CATEGORIES.get(check, "")
    if cat:
        return _format_connascence_tag(cat)
    return "quality"


def _format_finding_row(f: dict[str, Any] | LintFinding) -> str:
    """Format a single finding row for Markdown tables with status tokens and autofix badges."""
    if isinstance(f, LintFinding):
        sev_raw = f.severity
        chk_raw = f.check
        target = f.model or (str(f.path) if f.path else "-")
        msg_raw = f.message
    else:
        sev_raw = f.get("severity")
        chk_raw = f.get("check", "")
        target = f.get("model") or f.get("path") or "-"
        msg_raw = f.get("message", "")

    sev = "`ERR`" if sev_raw == "error" else "`WRN`"
    sig = "!" if sev_raw == "error" else "*"
    chk = _format_check_cell(chk_raw)
    coup = f"`{_get_coupling_tag(chk_raw)}`"
    msg = (
        msg_raw.replace("\r\n", " ")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "\\|")
    )
    autofix_badge = " `[Autofixable]`" if is_autofixable(f) else ""
    return f"| {sev} | `{target}` | {chk} | {coup} | {sig} {msg}{autofix_badge} |"


def parse_bool(val: Any) -> bool:
    """Parse string or boolean value to boolean."""
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1", "yes", "on")
    return bool(val)


def resolve_annotations_settings(
    annotations_arg: Any,
    annotations_level: str | None = None,
) -> tuple[bool, bool]:
    """Resolve (emit_annotations, errors_only) from CLI/action annotation settings."""
    level_norm = (
        annotations_level.strip().lower()
        if isinstance(annotations_level, str)
        else ""
    )
    if isinstance(annotations_arg, str):
        arg_norm = annotations_arg.strip().lower()
        if arg_norm in ("false", "0", "no", "off", "none"):
            return False, False
        if arg_norm in ("errors-only", "errors_only", "error"):
            return True, True
        if level_norm in ("errors-only", "errors_only", "error"):
            return True, True
        return parse_bool(annotations_arg), False

    if not annotations_arg:
        return False, False
    if level_norm in ("errors-only", "errors_only", "error"):
        return True, True
    return True, False


def _extract_finding_fields(
    f: dict[str, Any] | LintFinding,
) -> tuple[str, str, str, str]:
    """Return (severity, check, target, message) for a LintFinding or dict."""
    if isinstance(f, LintFinding):
        sev_raw = str(f.severity or "warning")
        chk_raw = str(f.check or "")
        target = str(f.model or (str(f.path) if f.path else "-"))
        msg_raw = str(f.message or "")
    else:
        sev_raw = str(f.get("severity") or "warning")
        chk_raw = str(f.get("check", "") or "")
        target = str(f.get("model") or f.get("path") or "-")
        msg_raw = str(f.get("message", "") or "")
    return sev_raw, chk_raw, target, msg_raw


def _sanitize_markdown_cell(text: str) -> str:
    """Normalize a string for single-line Markdown table cell rendering."""
    return (
        text.replace("\r\n", " ")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "\\|")
    )


def group_findings_by_model_and_rule(
    findings: Sequence[dict[str, Any] | LintFinding],
) -> list[dict[str, Any]]:
    """Group findings by (model/target, rule) to keep PR ledgers compact."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for f in findings:
        sev_raw, chk_raw, target, msg_raw = _extract_finding_fields(f)
        key = (target, chk_raw)
        clean_msg = _sanitize_markdown_cell(msg_raw)
        if key not in groups:
            groups[key] = {
                "target": target,
                "check": chk_raw,
                "severity": sev_raw,
                "count": 0,
                "autofixable": False,
                "messages": [],
                "findings": [],
            }
        grp = groups[key]
        grp["count"] += 1
        if sev_raw == "error":
            grp["severity"] = "error"
        if is_autofixable(f):
            grp["autofixable"] = True
        if clean_msg and clean_msg not in grp["messages"]:
            grp["messages"].append(clean_msg)
        grp["findings"].append(f)
    return list(groups.values())


def _format_grouped_finding_row(group: dict[str, Any]) -> str:
    """Format a grouped (model, rule) entry as a single Markdown table row."""
    if group["count"] == 1:
        return _format_finding_row(group["findings"][0])

    sev_raw = group["severity"]
    sev = "`ERR`" if sev_raw == "error" else "`WRN`"
    sig = "!" if sev_raw == "error" else "*"
    chk = _format_check_cell(group["check"])
    coup = f"`{_get_coupling_tag(group['check'])}`"
    shown = group["messages"][:2]
    preview = "; ".join(shown)
    if len(preview) > 180:
        preview = preview[:177] + "..."
    omitted = group["count"] - len(shown)
    more_suffix = f" (+{omitted} more)" if omitted > 0 else ""
    autofix_badge = " `[Autofixable]`" if group["autofixable"] else ""
    return (
        f"| {sev} | `{group['target']}` | {chk} | {coup} | "
        f"{sig} **({group['count']}×)** {preview}{more_suffix}{autofix_badge} |"
    )


def _render_markdown_findings_table(
    findings: Sequence[dict[str, Any] | LintFinding],
    *,
    max_rows: int = 50,
    compact_ledger: bool = True,
    line_prefix: str = "",
    truncation_label: str = "violations",
    sort_by_target: bool = False,
) -> tuple[list[str], int]:
    """Render Markdown table lines for findings, optionally grouped by model and rule."""
    lines = [
        f"{line_prefix}| STATUS | LOCATION | RULE | COUPLING | DETAILS |",
        f"{line_prefix}| :---: | :--- | :--- | :--- | :--- |",
    ]
    if compact_ledger:
        groups = group_findings_by_model_and_rule(findings)
        if sort_by_target:
            groups.sort(
                key=lambda g: (
                    g["target"].lower(),
                    0 if g["severity"] == "error" else 1,
                    g["check"].lower(),
                )
            )
        row_count = len(groups)
        for grp in groups[:max_rows]:
            lines.append(f"{line_prefix}{_format_grouped_finding_row(grp)}")
        truncated_rows = max(0, row_count - max_rows)
        truncated_violations = sum(grp["count"] for grp in groups[max_rows:])
    else:
        items = list(findings)
        if sort_by_target:
            items.sort(
                key=lambda item: (
                    _extract_finding_fields(item)[2].lower(),
                    0 if _extract_finding_fields(item)[0] == "error" else 1,
                    _extract_finding_fields(item)[1].lower(),
                )
            )
        row_count = len(items)
        for item in items[:max_rows]:
            lines.append(f"{line_prefix}{_format_finding_row(item)}")
        truncated_rows = max(0, row_count - max_rows)
        truncated_violations = truncated_rows

    if row_count > max_rows:
        sep = f"{line_prefix}\n{line_prefix}" if line_prefix else "\n"
        group_suffix = (
            f" ({truncated_rows} grouped rows)"
            if compact_ledger and truncated_violations != truncated_rows
            else ""
        )
        lines.append(
            f"{sep}*... and {truncated_violations} more {truncation_label} truncated{group_suffix}.*"
        )
    return lines, row_count


def _subtract_base_findings(
    findings: Sequence[dict[str, Any] | LintFinding],
    base_counts: Counter[tuple[str, str, str]],
) -> list[Any]:
    """Filter out findings matched by base_counts using multiset subtraction."""
    remaining = Counter(base_counts)
    kept: list[Any] = []
    for f in findings:
        fp = get_finding_fingerprint(f)
        if remaining[fp] > 0:
            remaining[fp] -= 1
        else:
            kept.append(f)
    return kept


def filter_delta_findings(
    current_data: dict[str, Any],
    base_data: dict[str, Any],
) -> tuple[dict[str, Any], int]:
    """Filter current_data to only violations newly introduced relative to base_data."""
    base_counts = Counter(
        get_finding_fingerprint(f) for f in base_data.get("findings", [])
    )
    curr_findings = list(current_data.get("findings", []))
    curr_raw = list(current_data.get("raw_findings", []))

    delta_findings = _subtract_base_findings(curr_findings, base_counts)
    delta_raw = _subtract_base_findings(curr_raw, base_counts)
    suppressed_count = len(curr_findings) - len(delta_findings)

    errors_count = 0
    warnings_count = 0
    for f in delta_findings:
        sev = _extract_finding_fields(f)[0].lower()
        if sev == "error":
            errors_count += 1
        elif sev == "warning":
            warnings_count += 1

    updated = dict(current_data)
    updated["findings"] = delta_findings
    updated["raw_findings"] = delta_raw
    updated["errors_count"] = errors_count
    updated["warnings_count"] = warnings_count
    return updated, suppressed_count


def get_finding_fingerprint(
    finding: dict[str, Any] | LintFinding,
) -> tuple[str, str, str]:
    """Return a unique tuple identifying a finding for diff comparison."""
    if isinstance(finding, LintFinding):
        check = str(finding.check)
        model = str(finding.model or "")
        msg = str(finding.message)
    else:
        check = str(finding.get("check", ""))
        model = str(finding.get("model", "") or "")
        msg = str(finding.get("message", ""))
    return (check, model, msg)


def compare_findings(
    current_findings: list[dict[str, Any] | LintFinding],
    base_findings: list[dict[str, Any] | LintFinding],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Compare current and base findings to determine new and resolved violations."""
    base_fps = {get_finding_fingerprint(f) for f in base_findings}
    curr_fps = {get_finding_fingerprint(f) for f in current_findings}

    def _to_dict(f: dict[str, Any] | LintFinding) -> dict[str, Any]:
        if isinstance(f, LintFinding):
            return {
                "check": f.check,
                "severity": f.severity,
                "message": f.message,
                "model": f.model,
                "path": str(f.path) if f.path else None,
                "line": f.line,
                "col": f.col,
                "end_line": f.end_line,
                "end_col": f.end_col,
            }
        return dict(f)

    new_findings = [
        _to_dict(f)
        for f in current_findings
        if get_finding_fingerprint(f) not in base_fps
    ]
    resolved_findings = [
        _to_dict(f) for f in base_findings if get_finding_fingerprint(f) not in curr_fps
    ]
    return new_findings, resolved_findings


_SANITIZED_GIT_ENV_VARS = frozenset(
    {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_PREFIX",
        "GIT_OBJECT_DIRECTORY",
    }
)


def _git_clean_env() -> dict[str, str]:
    """Return a copy of os.environ with git override variables removed."""
    return {k: v for k, v in os.environ.items() if k not in _SANITIZED_GIT_ENV_VARS}


def get_modified_files(
    repo_root: Path,
    base_ref: str = "main",
) -> set[str]:
    """Get list of modified/added files compared to base_ref."""
    clean_env = _git_clean_env()
    try:
        cmd = ["git", "diff", "--name-only", f"origin/{base_ref}...HEAD"]
        res = subprocess.run(
            cmd, cwd=str(repo_root), capture_output=True, text=True, env=clean_env
        )
        if res.returncode != 0:
            cmd = ["git", "diff", "--name-only", f"{base_ref}...HEAD"]
            res = subprocess.run(
                cmd, cwd=str(repo_root), capture_output=True, text=True, env=clean_env
            )
        if res.returncode != 0:
            cmd = ["git", "diff", "--name-only", "HEAD~1"]
            res = subprocess.run(
                cmd, cwd=str(repo_root), capture_output=True, text=True, env=clean_env
            )

        if res.returncode == 0:
            return {
                line.strip().replace("\\", "/")
                for line in res.stdout.splitlines()
                if line.strip()
            }
    except Exception as e:
        logger.debug("Failed to get modified files: %s", e)
    return set()


def evaluate_project(
    project_root: Path | Sequence[Path],
    provider: str = "auto",
    config_path: str = "fitness_functions.yaml",
    checks: list[str] | None = None,
    dialect: str | None = None,
    manifest: Path | None = None,
    workers: int | None = None,
    chunk_size: int | None = None,
    scoped_models: set[str] | None = None,
) -> dict[str, Any]:
    """Run tff health evaluation on the specified project directory (or directories)."""
    roots = normalize_project_roots(project_root)
    primary_root = roots[0]
    target_root: Path | list[Path] = roots if len(roots) > 1 else primary_root

    if provider == "auto":
        cfg_path = config_path if config_path != "fitness_functions.yaml" else None
        provider = detect_provider(roots, config_path=cfg_path)

    adapter = get_adapter(provider)
    config = load_fitness_config(roots, config_path=config_path)
    if workers is not None:
        config.workers = workers
    if chunk_size is not None:
        config.chunk_size = chunk_size

    kwargs: dict[str, Any] = {
        "project_root": target_root,
        "config": config,
        "checks": checks,
        "dialect": dialect,
        "manifest_path": manifest,
    }
    if scoped_models is not None:
        kwargs["scoped_models"] = scoped_models
    if chunk_size is not None:
        kwargs["chunk_size"] = chunk_size

    findings, models_checked, executed_checks = call_adapter_run_checks(
        adapter, **kwargs
    )

    scores = calculate_health_scores(findings, models_checked, config, provider)

    finding_dicts: list[dict[str, Any]] = [
        {
            "check": f.check,
            "severity": f.severity,
            "message": f.message,
            "model": f.model,
            "path": str(f.path) if f.path else None,
            "line": f.line,
        }
        for f in findings
    ]

    errors_count = sum(1 for f in findings if f.severity == "error")
    warnings_count = sum(1 for f in findings if f.severity == "warning")

    res: dict[str, Any] = {
        "overall_score": float(scores.get("overall_score", 100.0)),
        "models_checked": models_checked,
        "category_scores": scores.get("category_scores", {}),
        "check_scores": scores.get("check_scores", {}),
        "findings": finding_dicts,
        "raw_findings": findings,
        "errors_count": errors_count,
        "warnings_count": warnings_count,
        "provider": provider,
        "scores": scores,
        "config": config,
    }
    if len(roots) > 1:
        res["project_roots"] = [str(r) for r in roots]
    return res


def evaluate_pass_fail(
    data: dict[str, Any],
    fail_under: float = 0.0,
    fail_level: str = "error",
) -> bool:
    """Determine whether the project meets quality and health thresholds."""
    overall_score = float(data.get("overall_score", 100.0))
    if fail_under > 0.0 and overall_score < fail_under:
        return False

    errors_count = int(data.get("errors_count", 0))
    warnings_count = int(data.get("warnings_count", 0))

    if fail_level.lower() == "warning":
        if errors_count > 0 or warnings_count > 0:
            return False
    else:  # default "error"
        if errors_count > 0:
            return False

    return True


def fetch_base_scores(
    project_dir: Path | Sequence[Path],
    base_ref: str,
    provider: str = "auto",
    config_path: str = "fitness_functions.yaml",
    checks: list[str] | None = None,
    dialect: str | None = None,
    manifest: Path | None = None,
    workers: int | None = None,
) -> dict[str, Any] | None:
    """Attempt to checkout base_ref in a temp git worktree and calculate baseline health score."""
    roots = normalize_project_roots(project_dir)
    primary_root = roots[0]
    clean_env = _git_clean_env()
    resolved_manifest = Path(manifest).resolve() if manifest is not None else None

    def _evaluate_manifest_fallback() -> dict[str, Any] | None:
        if resolved_manifest is None or not resolved_manifest.is_file():
            return None
        target_root: Path | list[Path] = roots if len(roots) > 1 else primary_root
        try:
            return evaluate_project(
                project_root=target_root,
                provider=provider,
                config_path=config_path,
                checks=checks,
                dialect=dialect,
                manifest=resolved_manifest,
                workers=workers,
            )
        except Exception as exc:
            logger.debug("Manifest fallback evaluation failed: %s", exc)
            return None

    try:
        res = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(primary_root),
            capture_output=True,
            text=True,
            check=True,
            env=clean_env,
        )
        repo_root = Path(res.stdout.strip()).resolve()
    except Exception as e:
        logger.debug("Failed to find git repo root: %s", e)
        return _evaluate_manifest_fallback()

    temp_dir = tempfile.mkdtemp(prefix="tff-base-")
    try:
        subprocess.run(
            ["git", "fetch", "origin", base_ref, "--depth=1"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            env=clean_env,
        )

        target_ref = f"origin/{base_ref}"
        worktree_cmd = [
            "git",
            "worktree",
            "add",
            "--detach",
            temp_dir,
            target_ref,
        ]
        res = subprocess.run(
            worktree_cmd,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            env=clean_env,
        )
        if res.returncode != 0:
            worktree_cmd[-1] = base_ref
            res = subprocess.run(
                worktree_cmd,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                env=clean_env,
            )
            if res.returncode != 0:
                logger.debug("git worktree add failed: %s", res.stderr)
                return _evaluate_manifest_fallback()

        base_project_dirs: list[Path] = []
        for r in roots:
            try:
                rel = r.relative_to(repo_root)
                base_p = Path(temp_dir) / rel
                if base_p.exists():
                    base_project_dirs.append(base_p)
            except ValueError:
                pass

        if not base_project_dirs:
            logger.debug(
                "Base project path(s) do not exist in base ref: %s",
                roots,
            )
            return _evaluate_manifest_fallback()

        target_base_root: Path | list[Path] = (
            base_project_dirs if len(roots) > 1 else base_project_dirs[0]
        )

        return evaluate_project(
            project_root=target_base_root,
            provider=provider,
            config_path=config_path,
            checks=checks,
            dialect=dialect,
            manifest=resolved_manifest,
            workers=workers,
        )
    except Exception as e:
        logger.debug("Error calculating base scores: %s", e)
        return None
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", temp_dir],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            env=clean_env,
        )
        if Path(temp_dir).exists():
            shutil.rmtree(temp_dir, ignore_errors=True)


def generate_pr_comment_markdown(
    current_data: dict[str, Any],
    base_data: dict[str, Any] | None = None,
    fail_under: float = 0.0,
    fail_level: str = "error",
    base_ref: str = "main",
    only_changed: bool = False,
    modified_files_count: int = 0,
    ignored_violations_count: int = 0,
    modified_files: set[str] | None = None,
    comment_tag: str | None = None,
    comment_marker: str | None = None,
    delta_only: bool = False,
    pre_existing_debt_count: int = 0,
    compact_ledger: bool = True,
    resolved_violations_count: int | None = None,
) -> str:
    """Generate the GitHub PR markdown comment summarizing health score and violations."""
    marker = comment_marker or get_comment_marker(comment_tag)
    tag_suffix = f" (`{comment_tag}`)" if comment_tag else ""
    score = float(current_data.get("overall_score", 100.0))
    passed = evaluate_pass_fail(
        current_data, fail_under=fail_under, fail_level=fail_level
    )
    status_badge = "**PASSED**" if passed else "**FAILED**"

    all_findings = current_data.get("findings", [])
    total_violations = len(all_findings)
    errors_count = int(current_data.get("errors_count", 0))
    warnings_count = int(current_data.get("warnings_count", 0))

    new_violations: list[dict[str, Any]] = []
    resolved_violations: list[dict[str, Any]] = []
    delta_str: str | None = None
    delta_compact_str: str = ""

    if base_data is not None:
        base_score = float(base_data.get("overall_score", 100.0))
        delta = score - base_score
        if abs(delta) < 0.05:
            delta_str = f"0.0% vs {base_ref}"
            delta_compact_str = " (0.0%)"
        elif delta > 0:
            delta_str = f"+{delta:.1f}% vs {base_ref}"
            delta_compact_str = f" (+{delta:.1f}%)"
        else:
            delta_str = f"{delta:.1f}% vs {base_ref}"
            delta_compact_str = f" ({delta:.1f}%)"

        new_violations, resolved_violations = compare_findings(
            all_findings, base_data.get("findings", [])
        )

    # Classify touched vs untouched models
    touched_files: set[str] = set()
    touched_stems: set[str] = set()
    if modified_files:
        for mf in modified_files:
            p = Path(mf)
            touched_files.add(p.as_posix())
            touched_stems.add(p.stem)
    for nv in new_violations:
        if nv.get("model"):
            touched_stems.add(str(nv["model"]))
        if nv.get("path"):
            p = Path(nv["path"])
            touched_files.add(p.as_posix())
            touched_stems.add(p.stem)

    new_fps = {get_finding_fingerprint(nv) for nv in new_violations}
    pre_existing = [
        f for f in all_findings if get_finding_fingerprint(f) not in new_fps
    ]

    def _is_untouched(f: dict[str, Any] | LintFinding) -> bool:
        if not touched_files and not touched_stems:
            return base_data is not None
        m = f.model if isinstance(f, LintFinding) else f.get("model")
        if m and m in touched_stems:
            return False
        p = f.path if isinstance(f, LintFinding) else f.get("path")
        if p and Path(p).stem in touched_stems:
            return False
        return True

    untouched_pre_existing: list[dict[str, Any]] = []
    touched_findings: list[dict[str, Any]] = []

    if base_data is not None or modified_files:
        for f in pre_existing:
            if _is_untouched(f):
                untouched_pre_existing.append(f)
        touched_findings = [f for f in all_findings if f not in untouched_pre_existing]
    else:
        touched_findings = list(all_findings)

    # 4. Compact Green Pass Card: when all checks pass, no new violations are introduced,
    # and no touched models have violations (or if base_data is unavailable, when there are zero violations).
    if (
        passed
        and not new_violations
        and not touched_findings
        and (base_data is not None or not all_findings)
    ):
        score_val = f"{score:.1f}%"
        card_line = f"**tff Quality Gate Passed**{tag_suffix} — Health Score: {score_val}{delta_compact_str}"
        lines = [
            marker,
            card_line,
        ]
        if pre_existing_debt_count > 0:
            lines.append("")
            lines.append(
                f"*{pre_existing_debt_count} pre-existing violation(s) matching `{base_ref}` baseline excluded in delta mode.*"
            )

        if untouched_pre_existing:
            table_lines, row_count = _render_markdown_findings_table(
                untouched_pre_existing,
                max_rows=50,
                compact_ledger=compact_ledger,
                truncation_label="pre-existing violations",
            )
            group_note = (
                f" ({row_count} grouped)"
                if compact_ledger and row_count < len(untouched_pre_existing)
                else ""
            )
            lines.append("")
            lines.append("<details>")
            lines.append(
                f"<summary>View {len(untouched_pre_existing)} pre-existing violations across untouched models{group_note}</summary>\n"
            )
            lines.extend(table_lines)
            lines.append("\n</details>")

            if any(is_autofixable(f) for f in untouched_pre_existing):
                lines.append("")
                lines.append(REMEDIATION_SNIPPET)

        lines.append("")
        lines.append("---")
        lines.append(
            "■ ▲ ● *Generated by [tff (Transformation Fitness Functions)](https://github.com/tjirab/tff)*"
        )
        return "\n".join(lines)

    score_display = (
        f"**{score:.1f}%** ({delta_str})" if delta_str else f"**{score:.1f}%**"
    )

    resolved_count = (
        resolved_violations_count
        if resolved_violations_count is not None
        else len(resolved_violations)
    )
    diff_summary_lines: list[str] = []
    if base_data is not None and delta_str is not None:
        diff_summary_lines.append(f"### Changes vs `{base_ref}`")
        diff_summary_lines.append(f"- **Score Delta**: `{delta_str}`")
        diff_summary_lines.append(
            f"- **Resolved Violations**: {resolved_count}"
        )
        diff_summary_lines.append(f"- **New Violations**: {len(new_violations)}")

    if delta_only and only_changed:
        threshold_line = (
            f"> **Mode**: Delta mode vs `{base_ref}` on `{modified_files_count}` modified file(s) · "
            f"Minimum score: `{fail_under:.1f}%` · Severity threshold: `{fail_level}`\n"
        )
    elif delta_only:
        threshold_line = (
            f"> **Mode**: Delta mode vs `{base_ref}` (newly introduced violations only) · "
            f"Minimum score: `{fail_under:.1f}%` · Severity threshold: `{fail_level}`\n"
        )
    elif only_changed:
        threshold_line = (
            f"> **Mode**: Gating `{modified_files_count}` modified file(s) in PR · "
            f"Minimum score: `{fail_under:.1f}%` · Severity threshold: `{fail_level}`\n"
        )
    else:
        threshold_line = f"> **Threshold**: Minimum score: `{fail_under:.1f}%` · Severity threshold: `{fail_level}`\n"

    if only_changed and ignored_violations_count > 0:
        threshold_line += (
            f"> *{ignored_violations_count} pre-existing violation(s) "
            f"in unmodified files were excluded due to `only-changed: true`.*\n"
        )
    if delta_only and pre_existing_debt_count > 0:
        threshold_line += (
            f"> *{pre_existing_debt_count} pre-existing violation(s) "
            f"matching baseline were excluded due to `delta-only: true`.*\n"
        )

    lines = [
        marker,
        f"## ■ ▲ ● TFF ARCHITECTURE AUDIT{tag_suffix}\n",
    ]

    has_autofix = any(is_autofixable(f) for f in all_findings)

    # 1. Diff-First Triage View: place new violations at the very top under > [!CAUTION]
    if new_violations:
        lines.append("> [!CAUTION]")
        lines.append("> ### New Violations Introduced in This PR\n>")
        new_table_lines, _ = _render_markdown_findings_table(
            new_violations,
            max_rows=25,
            compact_ledger=compact_ledger,
            line_prefix="> ",
            truncation_label="new violations",
            sort_by_target=True,
        )
        lines.extend(new_table_lines)
        lines.append("")

        if any(is_autofixable(nv) for nv in new_violations):
            lines.append(REMEDIATION_SNIPPET)
            lines.append("")

    lines.extend(
        [
            "| OVERALL HEALTH | STATUS | DEFECTS | ERRORS | WARNINGS |",
            "| :---: | :---: | :---: | :---: | :---: |",
            f"| {score_display} | {status_badge} | {total_violations} | {errors_count} | {warnings_count} |\n",
            threshold_line,
        ]
    )

    if diff_summary_lines:
        lines.extend(diff_summary_lines)
        lines.append("")

    category_scores = current_data.get("category_scores", {})
    if category_scores:
        cat_lines = [
            "### DIMENSION DISTRIBUTION",
            "| DIMENSION | SCORE | DISTRIBUTION (0-100) |",
            "| :--- | :---: | :--- |",
        ]
        has_categories = False
        for cat, cat_score in category_scores.items():
            if cat_score is not None:
                has_categories = True
                bar_str = _make_markdown_progress_bar(cat_score, width=10)
                cat_lines.append(f"| {cat} | {cat_score:.1f}% | `{bar_str}` |")
        if has_categories:
            lines.extend(cat_lines)
            lines.append("")

    # Violations detail (touched findings or all findings if not diff-mode)
    detail_findings = (
        touched_findings if (base_data is not None or modified_files) else all_findings
    )
    if not detail_findings and not untouched_pre_existing:
        lines.append("### AUDIT LEDGER")
        lines.append(
            "All architectural fitness functions and linter checks passed without any violations!\n"
        )
    elif detail_findings:
        detail_table_lines, detail_row_count = _render_markdown_findings_table(
            detail_findings,
            max_rows=50,
            compact_ledger=compact_ledger,
            truncation_label="violations",
        )
        open_tag = " open" if detail_row_count <= 15 else ""
        group_note = (
            f" ({detail_row_count} model/rule groups)"
            if compact_ledger and detail_row_count < len(detail_findings)
            else ""
        )
        lines.append(f"### Violations Detail ({len(detail_findings)})")
        lines.append(f"<details{open_tag}>")
        lines.append(
            f"<summary><b>Click to expand {len(detail_findings)} violation(s){group_note}</b></summary>\n"
        )
        lines.extend(detail_table_lines)
        lines.append("\n</details>\n")

    # 2. Collapsible Baseline Debt: pre-existing violations on untouched models
    if untouched_pre_existing:
        untouched_table_lines, untouched_row_count = _render_markdown_findings_table(
            untouched_pre_existing,
            max_rows=50,
            compact_ledger=compact_ledger,
            truncation_label="pre-existing violations",
        )
        group_note = (
            f" ({untouched_row_count} grouped)"
            if compact_ledger and untouched_row_count < len(untouched_pre_existing)
            else ""
        )
        lines.append("<details>")
        lines.append(
            f"<summary>View {len(untouched_pre_existing)} pre-existing violations across untouched models{group_note}</summary>\n"
        )
        lines.extend(untouched_table_lines)
        lines.append("\n</details>\n")

    if has_autofix and not (
        new_violations and any(is_autofixable(nv) for nv in new_violations)
    ):
        lines.append(REMEDIATION_SNIPPET)
        lines.append("")

    # Action footer
    if all_findings:
        check_counts: dict[str, int] = defaultdict(int)
        for f in all_findings:
            chk = f.check if isinstance(f, LintFinding) else f.get("check", "")
            check_counts[chk] += 1
        top_check, top_count = sorted(
            check_counts.items(), key=lambda x: x[1], reverse=True
        )[0]
        action_verb = _get_action_phrase(top_check, top_count)
        target = fail_under if fail_under > 0 else 80.0
        if score < target:
            lines.append(
                f"> **ACTION**: {action_verb} to raise score above {target:.1f}%.\n"
            )
        else:
            lines.append(f"> **ACTION**: {action_verb} to improve project fitness.\n")
    else:
        lines.append(
            "> **ACTION**: All fitness functions satisfied. Fitness score is optimal.\n"
        )

    lines.append("---")
    lines.append(
        "■ ▲ ● *Generated by [tff (Transformation Fitness Functions)](https://github.com/tjirab/tff)*"
    )

    return "\n".join(lines)


def post_or_update_pr_comment(
    token: str,
    repo: str,
    pr_number: int,
    body: str,
    comment_marker: str = PR_COMMENT_MARKER,
) -> int | None:
    """Create or update a GitHub Pull Request comment using the GitHub REST API."""
    if not token:
        print(
            "Warning: GITHUB_TOKEN not provided. Skipping PR comment.",
            file=sys.stderr,
        )
        return None

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tff-action",
        "Content-Type": "application/json",
    }

    base_url = f"https://api.github.com/repos/{repo}/issues"
    list_url = f"{base_url}/{pr_number}/comments?per_page=100"

    if comment_marker == PR_COMMENT_MARKER:
        import re

        match = re.search(r"<!--\s*tff-pr-comment:[a-zA-Z0-9_\-\.]+\s*-->", body)
        if match:
            comment_marker = match.group(0)

    existing_comment_id: int | None = None
    try:
        req = urllib.request.Request(list_url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            comments = json.loads(resp.read().decode("utf-8"))
            for c in comments:
                if comment_marker in c.get("body", ""):
                    existing_comment_id = c.get("id")
                    break
    except urllib.error.HTTPError as e:
        print(
            f"::warning::Failed to query PR comments (HTTP {e.code}: {e.reason}). "
            "Ensure the workflow has 'permissions: pull-requests: write'.",
            file=sys.stderr,
        )
        return None
    except Exception as e:
        print(
            f"::warning::Error checking existing PR comments: {e}",
            file=sys.stderr,
        )
        return None

    payload = json.dumps({"body": body}).encode("utf-8")

    try:
        if existing_comment_id is not None:
            patch_url = f"{base_url}/comments/{existing_comment_id}"
            req = urllib.request.Request(
                patch_url, data=payload, headers=headers, method="PATCH"
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                comment_id = result.get("id", existing_comment_id)
                print(f"Updated existing PR comment #{comment_id}")
                return comment_id
        else:
            post_url = f"{base_url}/{pr_number}/comments"
            req = urllib.request.Request(
                post_url, data=payload, headers=headers, method="POST"
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                comment_id = result.get("id")
                print(f"Created new PR comment #{comment_id}")
                return comment_id
    except urllib.error.HTTPError as e:
        print(
            f"::warning::Failed to post PR comment (HTTP {e.code}: {e.reason}). "
            "Ensure the workflow has 'permissions: pull-requests: write'.",
            file=sys.stderr,
        )
        return None
    except Exception as e:
        print(f"::warning::Error posting PR comment: {e}", file=sys.stderr)
        return None


def detect_pr_context() -> tuple[str | None, int | None]:
    """Detect GitHub repository name and PR number from GitHub Actions environment."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    pr_number: int | None = None

    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if event_path and Path(event_path).is_file():
        try:
            with open(event_path, "r", encoding="utf-8") as f:
                event = json.load(f)
            if "pull_request" in event and "number" in event["pull_request"]:
                pr_number = int(event["pull_request"]["number"])
            if (
                not repo
                and "repository" in event
                and "full_name" in event["repository"]
            ):
                repo = str(event["repository"]["full_name"])
        except Exception as e:
            logger.debug("Failed to read GITHUB_EVENT_PATH: %s", e)

    if pr_number is None:
        ref = os.environ.get("GITHUB_REF", "")
        if ref.startswith("refs/pull/") and "/merge" in ref:
            try:
                pr_number = int(ref.split("/")[2])
            except (IndexError, ValueError):
                pass

    return repo, pr_number


def write_github_output(key: str, val: Any) -> None:
    """Write an output key-value pair to GITHUB_OUTPUT if present."""
    output_file = os.environ.get("GITHUB_OUTPUT")
    if output_file:
        try:
            with open(output_file, "a", encoding="utf-8") as f:
                f.write(f"{key}={val}\n")
        except Exception as e:
            logger.debug("Failed to write to GITHUB_OUTPUT: %s", e)


def write_github_step_summary(content: str) -> None:
    """Append markdown content to GITHUB_STEP_SUMMARY if present."""
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        try:
            with open(summary_file, "a", encoding="utf-8") as f:
                f.write(content + "\n")
        except Exception as e:
            logger.debug("Failed to write to GITHUB_STEP_SUMMARY: %s", e)


def execute_action(args: argparse.Namespace) -> int:
    """Execute tff GitHub Action pipeline."""
    with safe_mode_env(is_safe_mode(getattr(args, "safe_mode", None))):
        return _execute_action_impl(args)


def _execute_action_impl(args: argparse.Namespace) -> int:
    projects_val = getattr(args, "projects", None)
    project_val = getattr(args, "project", None)
    if isinstance(projects_val, (list, tuple)) and projects_val:
        project_roots = [Path(p).resolve() for p in projects_val]
    elif isinstance(project_val, (list, tuple)) and project_val:
        project_roots = [Path(p).resolve() for p in project_val]
    elif isinstance(project_val, (str, Path)):
        project_roots = [Path(project_val).resolve()]
    else:
        project_roots = [Path.cwd()]
    primary_root = project_roots[0]
    target_project_root: Path | list[Path] = (
        project_roots if len(project_roots) > 1 else primary_root
    )

    checks = None
    if getattr(args, "checks", None):
        checks = [c.strip() for c in args.checks.split(",") if c.strip()]

    only_changed = parse_bool(getattr(args, "only_changed", False))
    diff_base = (
        getattr(args, "base_ref", None) or os.environ.get("GITHUB_BASE_REF") or "main"
    )
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(primary_root),
            capture_output=True,
            text=True,
            check=True,
            env=_git_clean_env(),
        )
        repo_root = Path(res.stdout.strip()).resolve()
    except Exception:
        repo_root = primary_root

    modified_files = get_modified_files(repo_root, base_ref=diff_base)
    modified_files_count = len(modified_files)
    scoped_models: set[str] | None = None

    if only_changed and modified_files:
        from tff.core.git import map_files_to_model_names
        from tff.core.adapter import get_adapter

        try:
            adapter = get_adapter(
                args.provider
                if args.provider != "auto"
                else detect_provider(target_project_root)
            )
            loaded_models = adapter.load_models(
                target_project_root,
                dialect=getattr(args, "dialect", None),
                manifest_path=getattr(args, "manifest", None),
            )
            scoped_models = map_files_to_model_names(
                models=loaded_models,
                files=modified_files,
                project_root=target_project_root,
                repo_root=repo_root,
            )
        except Exception as e:
            logger.debug("Failed to pre-scope models for only-changed: %s", e)

    # 1. Evaluate current project
    try:
        current_data = evaluate_project(
            project_root=target_project_root,
            provider=args.provider,
            config_path=args.config,
            checks=checks,
            dialect=getattr(args, "dialect", None),
            manifest=getattr(args, "manifest", None),
            workers=getattr(args, "workers", None),
            chunk_size=getattr(args, "chunk_size", None),
            scoped_models=scoped_models,
        )
    except Exception as e:
        print(
            f"Error evaluating project fitness functions: {e}",
            file=sys.stderr,
        )
        return 1

    # 2. Filter findings for only-changed files if requested
    ignored_violations_count = 0

    if only_changed:
        all_findings = current_data.get("findings", [])
        all_raw_findings = current_data.get("raw_findings", [])

        filtered_findings = [
            f
            for f in all_findings
            if is_finding_in_files(f, modified_files, target_project_root, repo_root)
        ]
        filtered_raw_findings = [
            f
            for f in all_raw_findings
            if is_finding_in_files(f, modified_files, target_project_root, repo_root)
        ]

        ignored_violations_count = len(all_findings) - len(filtered_findings)
        current_data["findings"] = filtered_findings
        current_data["raw_findings"] = filtered_raw_findings
        current_data["errors_count"] = sum(
            1 for f in filtered_findings if f.get("severity") == "error"
        )
        current_data["warnings_count"] = sum(
            1 for f in filtered_findings if f.get("severity") == "warning"
        )

    pre_delta_findings = list(current_data.get("findings", []))

    # 3. Base branch / baseline manifest evaluation (must run before delta filtering & annotations)
    delta_only = parse_bool(getattr(args, "delta_only", False))
    base_data: dict[str, Any] | None = None
    base_ref = getattr(args, "base_ref", None) or os.environ.get("GITHUB_BASE_REF")
    base_manifest = getattr(args, "base_manifest", None)
    should_diff_base = getattr(args, "diff_against_base", True) or delta_only
    if should_diff_base and base_ref:
        base_data = fetch_base_scores(
            project_dir=target_project_root,
            base_ref=base_ref,
            provider=args.provider,
            config_path=args.config,
            checks=checks,
            dialect=getattr(args, "dialect", None),
            manifest=base_manifest,
            workers=getattr(args, "workers", None),
        )
    elif should_diff_base and base_manifest is not None:
        base_manifest_path = Path(base_manifest).resolve()
        if base_manifest_path.is_file():
            try:
                base_data = evaluate_project(
                    project_root=target_project_root,
                    provider=args.provider,
                    config_path=args.config,
                    checks=checks,
                    dialect=getattr(args, "dialect", None),
                    manifest=base_manifest_path,
                    workers=getattr(args, "workers", None),
                )
            except Exception as e:
                logger.debug("Failed to evaluate base manifest directly: %s", e)

    # 4. Compute resolved count before delta suppression and apply delta mode if requested
    resolved_violations_count: int | None = None
    if base_data is not None and (only_changed or delta_only):
        base_findings = base_data.get("findings", [])
        if only_changed:
            base_in_scope = [
                f
                for f in base_findings
                if is_finding_in_files(f, modified_files, target_project_root, repo_root)
            ]
            _, resolved_in_scope = compare_findings(pre_delta_findings, base_in_scope)
            resolved_violations_count = len(resolved_in_scope)
        else:
            _, resolved_all = compare_findings(pre_delta_findings, base_findings)
            resolved_violations_count = len(resolved_all)

    pre_existing_debt_count = 0
    if delta_only:
        if base_data is not None:
            current_data, pre_existing_debt_count = filter_delta_findings(
                current_data, base_data
            )
        else:
            print(
                "Notice: delta-only mode is enabled, but baseline data was unavailable. Reporting all violations in scope.",
                file=sys.stderr,
            )

    # 5. Emit GitHub Actions annotations
    emit_annots, annots_errors_only = resolve_annotations_settings(
        getattr(args, "annotations", True),
        getattr(args, "annotations_level", None),
    )
    if emit_annots:
        raw_findings = current_data.get("raw_findings", [])
        if raw_findings:
            emit_github_annotations(
                raw_findings,
                project_root=target_project_root,
                stream=sys.stdout,
                modified_files=modified_files,
                max_annotations=getattr(args, "max_annotations", 50),
                max_annotations_per_file=getattr(
                    args, "max_annotations_per_file", None
                ),
                errors_only=annots_errors_only,
            )

    # 6. Generate PR Comment Markdown
    resolved_tag = resolve_comment_tag(
        getattr(args, "comment_tag", None) or os.environ.get("INPUT_COMMENT_TAG"),
        target_project_root,
    )
    resolved_marker = get_comment_marker(resolved_tag)
    compact_ledger = parse_bool(getattr(args, "compact_ledger", True))

    md_report = generate_pr_comment_markdown(
        current_data=current_data,
        base_data=base_data,
        fail_under=args.fail_under,
        fail_level=args.fail_level,
        base_ref=base_ref or "main",
        only_changed=only_changed,
        modified_files_count=modified_files_count,
        ignored_violations_count=ignored_violations_count,
        modified_files=modified_files,
        comment_tag=resolved_tag,
        comment_marker=resolved_marker,
        delta_only=delta_only,
        pre_existing_debt_count=pre_existing_debt_count,
        compact_ledger=compact_ledger,
        resolved_violations_count=resolved_violations_count,
    )

    # 5. Output to terminal / console
    if getattr(args, "json", False):
        out_json = {
            "current": {
                k: v
                for k, v in current_data.items()
                if k not in ("raw_findings", "scores", "config")
            },
            "base": (
                {
                    k: v
                    for k, v in base_data.items()
                    if k not in ("raw_findings", "scores", "config")
                }
                if base_data
                else None
            ),
            "passed": evaluate_pass_fail(
                current_data,
                fail_under=args.fail_under,
                fail_level=args.fail_level,
            ),
        }
        if len(project_roots) > 1:
            out_json["project_roots"] = [str(p) for p in project_roots]
        print(json.dumps(out_json, indent=2))
    else:
        render_health_report(
            current_data["scores"],
            current_data["config"],
            current_data["provider"],
        )

    # 6. Write GitHub Step Summary
    write_github_step_summary(md_report)

    # 7. Post or update PR Comment if requested
    comment_id: int | None = None
    should_comment = parse_bool(getattr(args, "comment_pr", False))
    if should_comment:
        repo = getattr(args, "repo", None)
        pr_number = getattr(args, "pr_number", None)
        if not repo or not pr_number:
            detected_repo, detected_pr = detect_pr_context()
            repo = repo or detected_repo
            pr_number = pr_number or detected_pr

        token = getattr(args, "github_token", None) or os.environ.get("GITHUB_TOKEN")
        if repo and pr_number:
            comment_id = post_or_update_pr_comment(
                token=token or "",
                repo=repo,
                pr_number=pr_number,
                body=md_report,
                comment_marker=resolved_marker,
            )
        else:
            print(
                "Notice: comment-pr is enabled, but could not detect pull request context (repository and PR number). Skipping PR comment.",
                file=sys.stderr,
            )

    # 8. Set GitHub Outputs
    passed = evaluate_pass_fail(
        current_data,
        fail_under=args.fail_under,
        fail_level=args.fail_level,
    )
    overall_score = float(current_data.get("overall_score", 100.0))
    total_violations = len(current_data.get("findings", []))
    errors_count = int(current_data.get("errors_count", 0))
    warnings_count = int(current_data.get("warnings_count", 0))

    write_github_output("health-score", f"{overall_score:.1f}")
    write_github_output("violations-count", total_violations)
    write_github_output("errors-count", errors_count)
    write_github_output("warnings-count", warnings_count)
    write_github_output("passed", "true" if passed else "false")
    write_github_output("comment-id", str(comment_id) if comment_id is not None else "")

    if not passed:
        if args.fail_under > 0.0 and overall_score < args.fail_under:
            print(
                f"Error: Project health score {overall_score:.1f}% is below threshold {args.fail_under:.1f}%",
                file=sys.stderr,
            )
        if (
            args.fail_level.lower() == "warning"
            and (errors_count > 0 or warnings_count > 0)
        ) or (args.fail_level.lower() == "error" and errors_count > 0):
            print(
                f"Error: Fitness check violations exist ({errors_count} errors, {warnings_count} warnings) matching fail-level '{args.fail_level}'",
                file=sys.stderr,
            )
        return 1

    return 0


if __name__ == "__main__":  # pragma: no cover
    from tff.core.cli import main

    sys.exit(main(["action"] + sys.argv[1:]))
