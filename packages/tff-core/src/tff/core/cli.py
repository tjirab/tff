"""Unified command-line interface for tff."""

from __future__ import annotations

import argparse
import difflib
import importlib
import importlib.metadata
import logging
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, Sequence

from pydantic import ValidationError
from rich.console import Console
from rich.markup import escape

from tff.core.adapter import (
    PipelineAdapter,
    call_adapter_run_checks,
    detect_provider,
    get_adapter,
    normalize_project_roots,
)
from tff.core.config import (
    LAYER_PRESETS,
    MISSING_CONFIG_NOTICE,
    apply_safe_mode,
    detect_layer_preset,
    init_fitness_config,
    is_safe_mode,
    load_fitness_config,
    resolve_project_path,
    restore_safe_mode,
)
from tff.core.exceptions import (
    TffDependencyError,
    TffError,
    TffProviderError,
    normalize_validation_error,
)
from tff.core.logs import is_debug_enabled, setup_cli_logging
from tff.core.registry import CheckDefinition, normalize_check_name, registry
from tff.core.report import normalize_model_name, render_lint_report

if TYPE_CHECKING:
    from tff.core.model import ModelRepresentation
    from tff.core.report import LintFinding

logger = logging.getLogger("tff.core.cli")

try:
    __version__ = importlib.metadata.version("tff-core")
except Exception:
    __version__ = "0.25.0"


def render_cli_error(
    error: TffError | Exception,
    console: Console | None = None,
    debug: bool = False,
) -> None:
    """Render a structured error diagnostic block to stderr using rich.

    Formats user-facing errors cleanly into three parts:
      1. What happened: "FAIL Error: <message>"
      2. Context metadata: "● Model:", "● Path:", "● Rule:", etc.
      3. Remediation hint: "● Hint: <hint>"

    Args:
        error: The domain exception or error to render.
        console: Optional Rich Console (defaults to Console(stderr=True)).
    """
    if console is None:
        console = Console(stderr=True)

    message = getattr(error, "message", None) or str(error)
    if not message:
        message = "An unknown error occurred."
    console.print(f"[bold red]FAIL Error:[/bold red] {escape(message)}")

    details = getattr(error, "details", {})
    if not isinstance(details, dict):
        details = {}

    bullets: list[tuple[str, Any]] = []

    model = (
        getattr(error, "model_name", None)
        or details.get("model")
        or details.get("model_name")
    )
    if model:
        bullets.append(("Model", model))

    path = getattr(error, "path", None) or details.get("path")
    if path:
        bullets.append(("Path", path))

    project_root = getattr(error, "project_root", None) or details.get("project_root")
    if project_root:
        if isinstance(project_root, (list, tuple)):
            bullets.append(("Project Root", ", ".join(str(p) for p in project_root)))
        else:
            bullets.append(("Project Root", str(project_root)))

    rule = (
        details.get("rule")
        or details.get("rule_name")
        or details.get("check")
    )
    if rule:
        bullets.append(("Rule", rule))

    provider = getattr(error, "provider", None) or details.get("provider")
    if provider:
        bullets.append(("Provider", provider))

    operation = getattr(error, "operation", None) or details.get("operation")
    if operation:
        bullets.append(("Operation", operation))

    ignored_keys = {
        "model",
        "model_name",
        "path",
        "project_root",
        "package_hint",
        "rule",
        "rule_name",
        "check",
        "provider",
        "operation",
        "errno",
        "original_error",
        "expected_type",
    }
    for k, v in details.items():
        if k not in ignored_keys and v is not None:
            label = k.replace("_", " ").title()
            bullets.append((label, v))

    for label, val in bullets:
        console.print(f"  [dim]●[/dim] [bold]{label}:[/bold] {escape(str(val))}")

    hint = getattr(error, "hint", None)
    if hint:
        console.print(f"  [dim]●[/dim] [bold blue]Hint:[/bold blue] {escape(str(hint))}")



def _detect_provider(
    project_root: Path | Sequence[Path], config_path: str | Path | None = None
) -> str:
    """Detect whether a project is dbt, SQLMesh, Dataform, or Bruin."""
    return detect_provider(project_root, config_path=config_path)


def _get_adapter(provider: str) -> PipelineAdapter:
    """Load and return the adapter instance for the specified provider."""
    return get_adapter(provider)


def _convert_to_provider_error(
    exc: Exception,
    *,
    provider: str | None = None,
    project_roots: Path | Sequence[Path] | None = None,
) -> TffProviderError:
    """Convert an arbitrary exception into a structured TffProviderError."""
    if isinstance(exc, TffProviderError):
        return exc

    raw_msg = getattr(exc, "message", None) or str(exc)
    hint = getattr(exc, "hint", None)
    if not hint and "\n" in raw_msg:
        parts = raw_msg.split("\n", 1)
        msg = parts[0].strip()
        candidate_hint = parts[1].strip()
        if candidate_hint.startswith("Hint: "):
            hint = candidate_hint[6:].strip()
        elif candidate_hint.startswith("Please "):
            hint = candidate_hint[7:].strip()
            hint = hint[0].upper() + hint[1:]
        else:
            hint = candidate_hint
    else:
        msg = raw_msg
        if not hint:
            if provider:
                hint = f"Check provider '{provider}' configuration or install the required adapter plugin."
            else:
                hint = "Please run this command from your project root, or specify the provider explicitly using the --provider option."

    return TffProviderError(
        msg,
        hint=hint,
        provider=provider,
        project_root=project_roots,
        original_error=exc,
    )


def _convert_to_dependency_error(
    exc: Exception,
    *,
    provider: str | None = None,
    project_roots: Path | Sequence[Path] | None = None,
) -> TffDependencyError:
    """Convert an arbitrary exception into a structured TffDependencyError."""
    if isinstance(exc, TffDependencyError):
        return exc

    raw_msg = getattr(exc, "message", None) or str(exc)
    hint = getattr(exc, "hint", None)
    if not hint and "\n" in raw_msg:
        parts = raw_msg.split("\n", 1)
        msg = parts[0].strip()
        candidate_hint = parts[1].strip()
        if candidate_hint.startswith("Hint: "):
            hint = candidate_hint[6:].strip()
        elif candidate_hint.startswith("Please "):
            hint = candidate_hint[7:].strip()
            hint = hint[0].upper() + hint[1:]
        else:
            hint = candidate_hint
    else:
        msg = raw_msg
        if not hint:
            if provider:
                pkg = f"tff-core[{provider}]"
                hint = f'Please install it using: pip install "{pkg}" or uv add "{pkg}"'
            else:
                hint = "Please install the missing dependency."

    pkg_hint = getattr(exc, "package_hint", None) or (f"tff-core[{provider}]" if provider else None)
    return TffDependencyError(
        msg,
        hint=hint,
        provider=provider,
        project_root=project_roots,
        package_hint=pkg_hint,
        original_error=exc,
    )



def positive_int(value: str) -> int:
    """Validate that an argparse CLI value is a strictly positive integer (> 0)."""
    try:
        val = int(value)
    except (ValueError, TypeError):
        raise argparse.ArgumentTypeError(f"Invalid integer value: {value!r}")
    if val <= 0:
        raise argparse.ArgumentTypeError(
            f"Value must be a strictly positive integer (> 0), got {val}"
        )
    return val


def _parse_checks(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [part.strip() for part in value.split(",") if part.strip()]


def _inject_target_venv(project_roots: Sequence[Path]) -> list[str]:
    """Discover target projects' virtualenv site-packages, register them via site.addsitedir, and return their paths."""
    import site

    target_site_packages: list[str] = []
    for root in project_roots:
        for venv_name in (".venv", "venv", "env"):
            venv_dir = root / venv_name
            if venv_dir.is_dir():
                # Unix
                libs_dir = venv_dir / "lib"
                if libs_dir.is_dir():
                    for p in libs_dir.glob("python*/site-packages"):
                        if p.is_dir():
                            site.addsitedir(str(p))
                            target_site_packages.append(str(p))
                # Windows
                win_lib = venv_dir / "Lib" / "site-packages"
                if win_lib.is_dir():
                    site.addsitedir(str(win_lib))
                    target_site_packages.append(str(win_lib))
    return target_site_packages


def _get_package_version(
    pkg: str, target_site_packages: Sequence[str] | None = None
) -> str:
    """Retrieve installed version of a package from target virtualenv or active Python environment."""
    import importlib.metadata as metadata

    try:
        if target_site_packages:
            pkg_norm = pkg.lower().replace("_", "-")
            dists = metadata.distributions(path=list(target_site_packages))
            for dist in dists:
                name = dist.metadata.get("Name")
                if name and name.lower().replace("_", "-") == pkg_norm:
                    return dist.version
            return "not installed"
        return metadata.version(pkg)
    except Exception:
        return "not installed"


def _get_sqlmesh_info(
    target_site_packages: Sequence[str] | None = None,
) -> tuple[bool, str | None]:
    """Check if sqlmesh is available and return (is_available, version_or_none)."""
    import importlib.util

    try:
        has_sqlmesh = importlib.util.find_spec("sqlmesh") is not None
    except Exception:
        has_sqlmesh = False

    if not has_sqlmesh:
        return False, None

    ver = _get_package_version("sqlmesh", target_site_packages)
    return True, ver if ver != "not installed" else None


def _format_provider_status_display(
    provider: str,
    target_site_packages: Sequence[str] | None = None,
) -> str:
    """Return formatted status string for the provider (e.g. 'dbt (core)', 'sqlmesh (sqlmesh 0.236.2 enabled)')."""
    if provider in ("dbt", "dataform", "bruin"):
        return f"{provider} [dim](core)[/dim]"
    if provider == "sqlmesh":
        has_sqlmesh, sqlmesh_ver = _get_sqlmesh_info(target_site_packages)
        if has_sqlmesh:
            if sqlmesh_ver:
                return f"sqlmesh [dim](sqlmesh {sqlmesh_ver} enabled)[/dim]"
            return "sqlmesh [dim](sqlmesh extra enabled)[/dim]"
        return "sqlmesh [dim red](not enabled - install 'tff-core[sqlmesh]')[/dim red]"
    return f"{provider} [dim](plugin)[/dim]"


class TffArgumentParser(argparse.ArgumentParser):
    _current_argv: list[str] | None = None
    _KNOWN_SUBCOMMANDS: tuple[str, ...] = (
        "lint", "check", "health", "info", "help", "stats", "docs", "init", "action", "explain", "rules", "lsp",
    )

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")

        # Suggest closest valid subcommand for typos like 'tff lin' → 'Did you mean "lint"?'
        if "invalid choice:" in message:
            import re

            match = re.search(r"invalid choice:\s*'([^']+)'", message)
            if match:
                typo = match.group(1)
                close = difflib.get_close_matches(
                    typo, self._KNOWN_SUBCOMMANDS, n=1, cutoff=0.6,
                )
                if close:
                    sys.stderr.write(f"\n  Did you mean '{close[0]}'?\n\n")

        hint_cmd = self.prog
        # If the prog is already subcommand-specific (e.g. 'tff lint'), use it.
        # Otherwise, check the arguments to see if a subcommand was targetted.
        if hint_cmd == "tff" and TffArgumentParser._current_argv is not None:
            for sub in self._KNOWN_SUBCOMMANDS:
                if sub in TffArgumentParser._current_argv:
                    hint_cmd = f"tff {sub}"
                    break
        elif hint_cmd == "tff":
            for sub in self._KNOWN_SUBCOMMANDS:
                if sub in sys.argv:
                    hint_cmd = f"tff {sub}"
                    break

        sys.stderr.write(f"For help, try '{hint_cmd} --help'\n")
        self.exit(2)


# Backward compatibility alias
TFFArgumentParser = TffArgumentParser

SENSITIVE_ARG_FLAGS: frozenset[str] = frozenset(
    {
        "--github-token",
        "--token",
        "--auth-token",
        "--access-token",
        "--access-key",
        "--private-key",
        "--secret",
        "--client-secret",
        "--password",
        "--api-key",
    }
)

SENSITIVE_ARG_SUFFIXES: tuple[str, ...] = (
    "-token",
    "-secret",
    "-password",
    "-api-key",
    "-access-key",
    "-private-key",
    "-webhook-secret",
    "-webhook-url",
)


def _is_sensitive_flag(
    flag: str,
    sensitive_flags: frozenset[str] | set[str] | None = None,
) -> bool:
    """Return True if the flag matches known sensitive CLI argument patterns."""
    if not flag.startswith("-"):
        return False
    norm_flag = flag.lower().replace("_", "-")
    if sensitive_flags is not None and (
        flag in sensitive_flags or norm_flag in sensitive_flags
    ):
        return True
    if norm_flag in SENSITIVE_ARG_FLAGS:
        return True
    return any(norm_flag.endswith(suffix) for suffix in SENSITIVE_ARG_SUFFIXES)


def mask_sensitive_args(
    args_list: Sequence[str],
    sensitive_flags: frozenset[str] | set[str] | None = None,
) -> list[str]:
    """Sanitize sensitive flag values from command-line argument lists for safe logging.

    Masks sensitive values passed either separately (e.g. ``--github-token <val>`` ->
    ``['--github-token', '***']``) or joined with an equals sign (e.g.
    ``--github-token=<val>`` -> ``['--github-token=***']``).

    Args:
        args_list: Raw sequence of command-line argument strings.
        sensitive_flags: Optional custom set of flag names to treat as sensitive.

    Returns:
        A new list of strings with sensitive values masked with '***'.
    """
    sanitized: list[str] = []
    i = 0
    n = len(args_list)

    while i < n:
        arg = args_list[i]
        if arg.startswith("-") and "=" in arg:
            flag, sep, _val = arg.partition("=")
            if _is_sensitive_flag(flag, sensitive_flags):
                sanitized.append(f"{flag}=***")
                i += 1
                continue

        if _is_sensitive_flag(arg, sensitive_flags):
            sanitized.append(arg)
            if i + 1 < n:
                sanitized.append("***")
                i += 2
            else:
                i += 1
            continue

        sanitized.append(arg)
        i += 1

    return sanitized


def _check_to_dict(check: CheckDefinition) -> dict[str, Any]:
    """Serialize a check definition into a JSON-friendly dictionary."""
    return {
        "id": check.id,
        "label": check.label,
        "category": check.category,
        "scope": check.scope,
        "default_severity": check.default_severity,
        "aliases": list(check.aliases),
        "providers": list(check.providers),
        "is_fixable": check.is_fixable,
        "what_it_checks": check.description,
        "why_it_matters": check.why_it_matters,
        "how_to_fix": check.how_to_fix,
        "configuration": check.configuration_example,
        "docs_url": check.docs_url,
    }


def _explain_single_check(check: CheckDefinition, console: Console | None = None) -> None:
    """Render terminal documentation and remediation instructions for a single check."""
    if console is None:
        console = Console()

    console.print(f"[bold]{check.id}[/bold] [dim]({check.category})[/dim]")
    width = min(console.width if console.width else 80, 78)
    console.print("─" * width, style="dim")

    sev_label = "Error (Default)" if check.default_severity == "error" else "Warning (Default)"
    sev_style = "bold red" if check.default_severity == "error" else "bold yellow"
    console.print(f"[bold]Severity:[/bold]   [{sev_style}]{sev_label}[/{sev_style}]")

    prov_names = []
    for p in check.providers:
        if p.lower() == "sqlmesh":
            prov_names.append("SQLMesh")
        elif p.lower() == "dbt":
            prov_names.append("dbt")
        elif p.lower() == "dataform":
            prov_names.append("Dataform")
        elif p.lower() == "bruin":
            prov_names.append("Bruin")
        else:
            prov_names.append(p)
    console.print(f"[bold]Provider:[/bold]   {', '.join(prov_names)}")

    if check.is_fixable:
        console.print("[bold]Auto-fix:[/bold]   [bold green]Yes[/bold green] [dim](run 'tff lint --fix')[/dim]")

    if check.aliases:
        console.print(f"[bold]Aliases:[/bold]    {', '.join(check.aliases)}")

    if check.description:
        console.print("\n[bold]What it checks:[/bold]")
        console.print(check.description)

    if check.why_it_matters:
        console.print("\n[bold]Why it matters:[/bold]")
        console.print(check.why_it_matters)

    if check.how_to_fix:
        console.print("\n[bold]How to fix:[/bold]")
        console.print(check.how_to_fix)

    if check.configuration_example:
        console.print("\n[bold]Configuration (fitness_functions.yaml):[/bold]")
        console.print(f"[dim]{check.configuration_example}[/dim]")

    if check.docs_url:
        console.print(f"\n[bold]Documentation:[/bold] [link={check.docs_url}]{check.docs_url}[/link]")

    if check.id in ("sqlcomplexity", "sql_complexity"):
        console.print("\n[bold]Model Inspection:[/bold]")
        console.print("To inspect decision points in a specific model, run:")
        console.print("  [bold cyan]tff explain sqlcomplexity --model <model_name>[/bold cyan]")


def _render_rules_table(
    checks: list[CheckDefinition],
    title: str | None = None,
    console: Console | None = None,
) -> None:
    """Render a tabular catalog of checks with categories, severities, and descriptions."""
    from rich.table import Table

    if console is None:
        console = Console()

    header_text = title or "Available Fitness Checks & Rules"
    width = min(console.width if console.width else 80, 78)
    console.print(f"[bold]{header_text}[/bold]")
    console.print("─" * width, style="dim")

    table = Table(
        box=None,
        show_header=True,
        header_style="bold dim",
        padding=(0, 2, 0, 0),
    )
    table.add_column("Rule / Check", style="bold", no_wrap=True)
    table.add_column("Category", style="dim")
    table.add_column("Severity")
    table.add_column("Auto-fix", justify="center")
    table.add_column("Description")

    for check in checks:
        sev_style = "bold red" if check.default_severity == "error" else "bold yellow"
        sev_label = "error" if check.default_severity == "error" else "warning"
        fixable_label = "[green]PASS[/green]" if check.is_fixable else "·"
        table.add_row(
            check.id,
            check.category,
            f"[{sev_style}]{sev_label}[/{sev_style}]",
            fixable_label,
            check.description,
        )

    console.print(table)
    console.print("─" * width, style="dim")
    console.print("[dim]For detailed remediation guidance, try 'tff explain <rule_name>'[/dim]")


def _find_model_by_name(
    models: dict[str, ModelRepresentation], name: str
) -> ModelRepresentation | None:
    """Resolve a user-provided model query against loaded project models."""
    if not name or not models:
        return None
    if name in models:
        return models[name]
    norm_query = name.lower()
    for k, m in models.items():
        if k.lower() == norm_query:
            return m
    for k, m in models.items():
        m_name = getattr(m, "name", "")
        if m_name.lower() == norm_query:
            return m
        if normalize_model_name(m_name).lower() == norm_query:
            return m
        if normalize_model_name(k).lower() == norm_query:
            return m
    for k, m in models.items():
        m_name = getattr(m, "name", "")
        if m_name.lower().endswith(f".{norm_query}") or k.lower().endswith(f".{norm_query}"):
            return m
    for m in models.values():
        path_str = getattr(m, "path", "")
        if path_str:
            p = Path(path_str)
            if p.stem.lower() == norm_query or str(p).lower().endswith(norm_query):
                return m
    return None


def _render_complexity_inspection(
    inspection: Any,
    console: Console | None = None,
) -> None:
    """Render terminal inspection report for model SQL complexity and decision points."""
    if console is None:
        console = Console()

    from rich.table import Table

    width = min(console.width if console.width else 80, 78)
    console.print(f"[bold]Model Complexity Inspection: {inspection.model_name}[/bold]")
    console.print("─" * width, style="dim")
    if inspection.path:
        console.print(f"[bold]Path:[/bold]        {inspection.path}")
    console.print(f"[bold]Dialect:[/bold]     {inspection.dialect}")

    # Metrics Overview Table
    console.print("\n[bold]Metrics Overview[/bold]")
    table = Table(box=None, show_header=True, header_style="bold dim", padding=(0, 2, 0, 0))
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")
    table.add_column("Warn", justify="right", style="dim")
    table.add_column("Fail", justify="right", style="dim")
    table.add_column("Status", justify="center")

    metric_labels = [
        ("decision_points", "Decision Points"),
        ("cte_count", "CTEs"),
        ("join_count", "Joins"),
        ("line_count", "Lines"),
    ]

    for key, label in metric_labels:
        val = int(inspection.metrics.get(key, 0))
        if key in inspection.thresholds:
            warn, fail = inspection.thresholds[key]
            warn_str = str(warn)
            fail_str = str(fail)
            if val > fail:
                status = "[bold red]FAIL[/bold red]"
            elif val > warn:
                status = "[bold yellow]WARN[/bold yellow]"
            else:
                status = "[bold green]PASS[/bold green]"
        else:
            warn_str = "—"
            fail_str = "—"
            status = "[bold green]PASS[/bold green]"
        table.add_row(label, str(val), warn_str, fail_str, status)

    sub_val = inspection.nested_subquery
    sub_status = "[bold yellow]WARN[/bold yellow]" if sub_val else "[bold green]PASS[/bold green]"
    table.add_row("Subquery in Final", "Yes" if sub_val else "No", "—", "—", sub_status)
    console.print(table)

    # Decision Points Breakdown
    console.print(
        f"\n[bold]Decision Points Breakdown[/bold] [dim]({len(inspection.decision_points)} total)[/dim]"
    )
    if not inspection.decision_points:
        console.print("  [dim]No decision points found.[/dim]")
    else:
        dp_table = Table(box=None, show_header=True, header_style="bold dim", padding=(0, 2, 0, 0))
        dp_table.add_column("Line", justify="right", style="bold")
        dp_table.add_column("Scope / CTE", style="dim")
        dp_table.add_column("Kind", style="cyan")
        dp_table.add_column("Expression / Snippet")

        kind_labels = {
            "case": "CASE",
            "case_simple": "CASE (simple)",
            "when": "WHEN",
            "if": "IF",
            "where_and": "WHERE AND",
            "where_or": "WHERE OR",
        }

        for dp in inspection.decision_points:
            line_str = str(dp.line) if dp.line is not None else "·"
            scope = dp.cte_name or "[dim]main[/dim]"
            kind_str = kind_labels.get(dp.kind, dp.kind.upper())
            snip = dp.snippet.strip()
            if len(snip) > 55:
                snip = snip[:52] + "..."
            dp_table.add_row(line_str, scope, kind_str, snip)

        console.print(dp_table)

    # Recommendations
    console.print("\n[bold]Recommendations[/bold]")
    for rec in inspection.recommendations:
        console.print(f"  [dim]•[/dim] {rec}")
    console.print("─" * width, style="dim")


def handle_model_complexity_explain(
    model_name: str,
    project_roots: list[Path] | None = None,
    config_path: str | Path | None = None,
    dialect: str | None = None,
    manifest_path: str | Path | None = None,
    as_json: bool = False,
    console: Console | None = None,
) -> int:
    """Inspect and explain SQL complexity and decision points for a specific model."""
    import json
    from tff.core.rules.sql_complexity import inspect_sql_complexity

    if console is None:
        console = Console()

    roots = normalize_project_roots(project_roots or [Path.cwd()])
    fitness_config = load_fitness_config(roots[0], config_path=config_path)
    rule_config = fitness_config.rules.sql_complexity
    thresholds = rule_config.thresholds
    resolved_dialect = dialect or getattr(fitness_config, "dialect", None) or "duckdb"

    # 1. Direct file check
    candidate_file = Path(model_name)
    if not candidate_file.is_absolute():
        candidate_file = roots[0] / candidate_file
    if candidate_file.is_file():
        sql_content = candidate_file.read_text(encoding="utf-8")
        rel_path = str(
            candidate_file.relative_to(roots[0])
            if candidate_file.is_relative_to(roots[0])
            else candidate_file
        )
        inspection = inspect_sql_complexity(
            sql_content,
            dialect=resolved_dialect,
            model_name=candidate_file.stem,
            path=rel_path,
            thresholds=thresholds,
        )
        if as_json:
            print(json.dumps(inspection.to_dict(), indent=2))
            return 0
        _render_complexity_inspection(inspection, console=console)
        return 0

    # 2. Project model lookup via adapter
    try:
        provider = detect_provider(roots, config_path=config_path)
        adapter = get_adapter(provider)
        models = adapter.load_models(
            roots,
            dialect=dialect or getattr(fitness_config, "dialect", None),
            manifest_path=manifest_path,
        )
    except Exception as e:
        if as_json:
            print(json.dumps({"error": f"Failed to load project models: {e}"}, indent=2))
            return 1
        err_console = Console(stderr=True)
        err_console.print(f"[bold red]FAIL Error:[/bold red] Failed to load project models: {e}")
        return 1

    model = _find_model_by_name(models, model_name)
    if model is None:
        candidate_names = set()
        for m in models.values():
            candidate_names.add(m.name)
            candidate_names.add(m.name.split(".")[-1])
            candidate_names.add(normalize_model_name(m.name))
            if m.path:
                candidate_names.add(Path(m.path).stem)
        close = difflib.get_close_matches(model_name, sorted(candidate_names), n=1, cutoff=0.5)
        suggestion = f"\n  Did you mean '{close[0]}'?" if close else ""
        if as_json:
            payload: dict[str, Any] = {"error": f"Model '{model_name}' not found."}
            if close:
                payload["suggestion"] = close[0]
            print(json.dumps(payload, indent=2))
            return 1
        err_console = Console(stderr=True)
        err_console.print(
            f"[bold red]FAIL Error:[/bold red] Model '{model_name}' not found in project.{suggestion}"
        )
        return 1

    sql = model.get_sql(prefer_file=True, project_root=roots[0])
    if not sql:
        if as_json:
            print(
                json.dumps(
                    {"error": f"No SQL content available for model '{model.name}'."},
                    indent=2,
                )
            )
            return 1
        err_console = Console(stderr=True)
        err_console.print(
            f"[bold red]FAIL Error:[/bold red] No SQL content available for model '{model.name}'."
        )
        return 1

    inspection = inspect_sql_complexity(
        sql,
        dialect=model.dialect or resolved_dialect,
        model_name=model.name,
        path=model.path,
        thresholds=thresholds,
        parsed=model.expression or getattr(model, "_raw_ast", None),
    )

    if as_json:
        print(json.dumps(inspection.to_dict(), indent=2))
        return 0

    _render_complexity_inspection(inspection, console=console)
    return 0


def handle_explain(
    rule_arg: str | None,
    model_arg: str | None = None,
    as_json: bool = False,
    show_all: bool = False,
    console: Console | None = None,
    project_roots: list[Path] | None = None,
    config_path: str | Path | None = None,
    dialect: str | None = None,
    manifest_path: str | Path | None = None,
) -> int:
    """Handle explain and rules subcommands."""
    import json

    if console is None:
        console = Console()

    # If model_arg is explicitly provided, inspect model complexity
    if model_arg:
        return handle_model_complexity_explain(
            model_arg,
            project_roots=project_roots,
            config_path=config_path,
            dialect=dialect,
            manifest_path=manifest_path,
            as_json=as_json,
            console=console,
        )

    # If no rule argument given or --all, list all checks
    if not rule_arg or show_all:
        all_checks = registry.all_checks()
        if as_json:
            print(json.dumps({"checks": [_check_to_dict(c) for c in all_checks]}, indent=2))
            return 0
        _render_rules_table(all_checks, console=console)
        return 0

    # 1. Direct check lookup (id, finding_check_id, or alias)
    check = registry.get(rule_arg)
    if check is not None:
        if as_json:
            print(json.dumps(_check_to_dict(check), indent=2))
            return 0
        _explain_single_check(check, console=console)
        return 0

    # 2. Category lookup (e.g. CoA, CoV, CoN, CoT, CoP, CoM, DAG, quality, metadata)
    cat_checks = registry.get_by_category(rule_arg)
    if cat_checks:
        if len(cat_checks) == 1:
            if as_json:
                print(json.dumps(_check_to_dict(cat_checks[0]), indent=2))
                return 0
            _explain_single_check(cat_checks[0], console=console)
            return 0
        else:
            cat_name = cat_checks[0].category
            if as_json:
                print(
                    json.dumps(
                        {
                            "category": cat_name,
                            "checks": [_check_to_dict(c) for c in cat_checks],
                        },
                        indent=2,
                    )
                )
                return 0
            _render_rules_table(cat_checks, title=cat_name, console=console)
            return 0

    # 3. Check if rule_arg refers to a project model or a .sql file
    candidate_file = Path(rule_arg)
    roots = normalize_project_roots(project_roots or [Path.cwd()])
    if not candidate_file.is_absolute():
        candidate_file = roots[0] / candidate_file
    if candidate_file.is_file():
        return handle_model_complexity_explain(
            rule_arg,
            project_roots=project_roots,
            config_path=config_path,
            dialect=dialect,
            manifest_path=manifest_path,
            as_json=as_json,
            console=console,
        )

    try:
        provider = detect_provider(roots, config_path=config_path)
        adapter = get_adapter(provider)
        fit_cfg = load_fitness_config(roots[0], config_path=config_path)
        models = adapter.load_models(
            roots,
            dialect=dialect or getattr(fit_cfg, "dialect", None),
            manifest_path=manifest_path,
        )
        if _find_model_by_name(models, rule_arg) is not None:
            return handle_model_complexity_explain(
                rule_arg,
                project_roots=project_roots,
                config_path=config_path,
                dialect=dialect,
                manifest_path=manifest_path,
                as_json=as_json,
                console=console,
            )
    except Exception:
        pass


    # 4. Partial substring matching
    norm_query = normalize_check_name(rule_arg)
    if len(norm_query) >= 3:
        sub_matches = [
            c
            for c in registry.all_checks()
            if norm_query in normalize_check_name(c.id)
            or any(norm_query in normalize_check_name(a) for a in c.aliases)
        ]
        if len(sub_matches) == 1:
            if as_json:
                print(json.dumps(_check_to_dict(sub_matches[0]), indent=2))
                return 0
            _explain_single_check(sub_matches[0], console=console)
            return 0
        elif len(sub_matches) > 1:
            if as_json:
                print(
                    json.dumps(
                        {
                            "query": rule_arg,
                            "checks": [_check_to_dict(c) for c in sub_matches],
                        },
                        indent=2,
                    )
                )
                return 0
            _render_rules_table(
                sub_matches,
                title=f"Matches for '{rule_arg}'",
                console=console,
            )
            return 0

    # 5. Fuzzy matching for typos
    all_targets: list[str] = []
    for c in registry.all_checks():
        all_targets.append(c.id)
        if c.finding_check_id:
            all_targets.append(c.finding_check_id)
        all_targets.extend(c.aliases)

    abbr_keys = ["con", "cot", "cop", "com", "coa", "cov", "dag"]
    all_targets.extend(abbr_keys)
    unique_targets = sorted(set(all_targets))

    close_matches = difflib.get_close_matches(rule_arg.lower(), unique_targets, n=1, cutoff=0.6)
    suggestion = f"\n  Did you mean '{close_matches[0]}'?" if close_matches else ""

    if as_json:
        payload: dict[str, Any] = {"error": f"Unknown check or category '{rule_arg}'."}
        if close_matches:
            payload["suggestion"] = close_matches[0]
        print(json.dumps(payload, indent=2))
        return 1

    err_console = Console(stderr=True)
    err_console.print(f"[bold red]FAIL Error:[/bold red] Unknown check or category '{rule_arg}'.{suggestion}")
    err_console.print("  [dim]Run 'tff rules' or 'tff explain --all' to list all available checks.[/dim]")
    return 1


def _main_impl(argv: list[str] | None = None) -> int:
    if argv is None:
        args_list = sys.argv[1:]
    else:
        args_list = list(argv)

    if not args_list:
        args_list = ["help"]
    elif all(arg.startswith("-") for arg in args_list) and not any(
        arg in ("-h", "--help", "-v", "--version") for arg in args_list
    ):
        args_list = ["help"] + args_list

    TffArgumentParser._current_argv = args_list

    debug_parent = TffArgumentParser(add_help=False)
    debug_parent.add_argument(
        "--debug",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Enable verbose debug logging output",
    )

    safe_mode_parent = TffArgumentParser(add_help=False)
    safe_mode_parent.add_argument(
        "--safe-mode",
        "--no-plugins",
        dest="safe_mode",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Block local Python plugins, SQLMesh Python rules/config.py, target .venv injection, and CLI subprocesses",
    )
    safe_mode_parent.add_argument(
        "--no-safe-mode",
        dest="safe_mode",
        action="store_false",
        default=argparse.SUPPRESS,
        help="Allow local Python plugins and CLI subprocesses (overrides TFF_SAFE_MODE)",
    )

    parser = TffArgumentParser(
        prog="tff",
        description=f"tff {__version__} - Run Transformation Fitness Function (tff) checks",
    )
    parser.add_argument(
        "--version",
        "-v",
        action="version",
        version=f"tff {__version__}",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        default=False,
        help="Enable verbose debug logging output",
    )
    subparsers = parser.add_subparsers(
        dest="command", required=True, parser_class=TffArgumentParser
    )

    lint_parser = subparsers.add_parser(
        "lint",
        aliases=["check"],
        parents=[debug_parent, safe_mode_parent],
        help="Run all enabled fitness checks (alias: check)",
    )
    lint_parser.add_argument(
        "--project",
        "-p",
        action="append",
        dest="projects",
        type=Path,
        default=None,
        help="Project root directory (can be specified multiple times; default: current directory)",
    )
    lint_parser.add_argument(
        "--config",
        default="fitness_functions.yaml",
        help="Path to fitness_functions.yaml (relative to project root)",
    )
    lint_parser.add_argument(
        "--checks",
        default=None,
        help="Comma-separated checks to run (default: all enabled). "
        "Use 'rules' for general linter rules on dbt projects, or 'sqlmesh' on SQLMesh projects.",
    )
    lint_parser.add_argument(
        "--fail-level",
        choices=["error", "warning"],
        default="error",
        help="Exit non-zero when findings at or above this severity exist",
    )
    lint_parser.add_argument(
        "--group-by",
        choices=["connascence", "model"],
        default="model",
        help="How to group violations in the report (default: model)",
    )
    lint_parser.add_argument(
        "--provider",
        default="auto",
        help="Pipeline engine provider (default: auto-detected)",
    )

    lint_parser.add_argument(
        "--dialect",
        default=None,
        help="SQL dialect of models (dbt, Dataform, and Bruin; auto-inferred by default)",
    )
    lint_parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Path to precompiled manifest (dbt manifest.json, Dataform compilation_result.json, or Bruin parse-pipeline JSON)",
    )
    lint_parser.add_argument(
        "--json",
        action="store_true",
        help="Output results in JSON format to stdout",
    )
    lint_parser.add_argument(
        "--format",
        choices=["text", "json", "sarif", "github"],
        default=None,
        help="Output format to stdout (text, json, sarif, github; default: text)",
    )
    lint_parser.add_argument(
        "--github-annotations",
        action="store_true",
        help="Emit GitHub Actions workflow command annotations alongside console report",
    )
    lint_parser.add_argument(
        "--annotations-level",
        choices=["all", "errors-only"],
        default="all",
        help="Filter emitted GitHub Actions annotations by severity (default: all)",
    )
    lint_parser.add_argument(
        "--max-annotations-per-file",
        type=positive_int,
        default=None,
        help="Maximum number of GitHub Actions annotations to emit per file",
    )
    lint_parser.add_argument(
        "--junit-xml",
        type=Path,
        default=None,
        metavar="PATH",
        help="Write JUnit XML test results to the specified file path",
    )
    lint_parser.add_argument(
        "--fix",
        action="store_true",
        help="Automatically fix simple linting violations if possible",
    )
    lint_parser.add_argument(
        "--no-log",
        action="store_true",
        help="Disable saving run execution logs to .tff_logs/",
    )
    lint_parser.add_argument(
        "--workers",
        type=positive_int,
        default=None,
        help="Number of parallel worker processes for model loading and AST traversal",
    )
    lint_parser.add_argument(
        "--chunk-size",
        type=positive_int,
        default=None,
        help="Chunk size of models per thread worker during parallel rule execution",
    )
    lint_parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable disk-based AST caching",
    )
    lint_parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear persistent AST disk cache before execution",
    )
    lint_parser.add_argument(
        "--staged",
        action="store_true",
        default=False,
        help="Only evaluate models/files currently staged in git",
    )
    lint_parser.add_argument(
        "--since",
        "--diff",
        dest="since",
        metavar="REF",
        default=None,
        help="Only evaluate models/files modified relative to git ref (e.g. origin/main, HEAD~1)",
    )

    health_parser = subparsers.add_parser(
        "health", parents=[debug_parent, safe_mode_parent], help="Show project health report and scores"
    )
    health_parser.add_argument(
        "--project",
        "-p",
        action="append",
        dest="projects",
        type=Path,
        default=None,
        help="Project root directory (can be specified multiple times; default: current directory)",
    )
    health_parser.add_argument(
        "--config",
        default="fitness_functions.yaml",
        help="Path to fitness_functions.yaml (relative to project root)",
    )
    health_parser.add_argument(
        "--provider",
        default="auto",
        help="Pipeline engine provider (default: auto-detected)",
    )

    health_parser.add_argument(
        "--dialect",
        default=None,
        help="SQL dialect of models (dbt, Dataform, and Bruin; auto-inferred by default)",
    )
    health_parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Path to precompiled manifest (dbt manifest.json, Dataform compilation_result.json, or Bruin parse-pipeline JSON)",
    )
    health_parser.add_argument(
        "--fail-under",
        type=float,
        default=0.0,
        help="Exit non-zero when overall health score is below this threshold (0-100)",
    )
    health_parser.add_argument(
        "--scope",
        nargs="+",
        metavar="PATH_PREFIX",
        default=None,
        help=(
            "Restrict the health report to models whose path starts with one of the "
            "given prefixes (e.g. models/sources or models/marts/marketing)."
        ),
    )
    health_parser.add_argument(
        "--group-by",
        choices=["connascence", "domain"],
        default="connascence",
        dest="group_by",
        help="How to group the health breakdown (default: connascence)",
    )
    health_parser.add_argument(
        "--json",
        action="store_true",
        help="Output results in JSON format to stdout",
    )
    health_parser.add_argument(
        "--no-log",
        action="store_true",
        help="Disable saving run execution logs to .tff_logs/",
    )
    health_parser.add_argument(
        "--workers",
        type=positive_int,
        default=None,
        help="Number of parallel worker processes for model loading and AST traversal",
    )
    health_parser.add_argument(
        "--chunk-size",
        type=positive_int,
        default=None,
        help="Chunk size of models per thread worker during parallel rule execution",
    )
    health_parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable disk-based AST caching",
    )
    health_parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear persistent AST disk cache before execution",
    )
    health_parser.add_argument(
        "--staged",
        action="store_true",
        default=False,
        help="Only evaluate models/files currently staged in git",
    )
    health_parser.add_argument(
        "--since",
        "--diff",
        dest="since",
        metavar="REF",
        default=None,
        help="Only evaluate models/files modified relative to git ref (e.g. origin/main, HEAD~1)",
    )
    health_parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        default=False,
        help="Show detailed breakdown for all checks including passing and disabled checks",
    )

    # Info subcommand
    info_parser = subparsers.add_parser(
        "info",
        parents=[debug_parent, safe_mode_parent],
        help="Show configuration and environment information",
        description="Show configuration and environment information",
    )
    info_parser.add_argument(
        "--project",
        "-p",
        action="append",
        dest="projects",
        type=Path,
        default=None,
        help="Project root directory (can be specified multiple times; default: current directory)",
    )
    info_parser.add_argument(
        "--config",
        default="fitness_functions.yaml",
        help="Path to fitness_functions.yaml (relative to project root)",
    )
    info_parser.add_argument(
        "--provider",
        default="auto",
        help="Pipeline engine provider (default: auto-detected)",
    )
    info_parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output configuration and environment information in JSON format to stdout",
    )
    info_parser.add_argument(
        "--all-adapters",
        "--all",
        action="store_true",
        default=False,
        dest="all_adapters",
        help="Display compatibility and version info for all supported adapters",
    )


    # Stats subcommand
    stats_parser = subparsers.add_parser(
        "stats",
        parents=[debug_parent],
        help="Show history and trends of fitness checks",
        description="Show history and trends of fitness checks",
    )
    stats_parser.add_argument(
        "--project",
        "-p",
        action="append",
        dest="projects",
        type=Path,
        default=None,
        help="Project root directory (can be specified multiple times; default: current directory)",
    )
    stats_parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Number of days of history to display (default: 7)",
    )
    stats_parser.add_argument(
        "--json",
        action="store_true",
        help="Output stats in JSON format to stdout",
    )

    # Docs subcommand
    docs_parser = subparsers.add_parser(
        "docs",
        parents=[debug_parent, safe_mode_parent],
        help="Generate HTML documentation and health dashboard",
        description="Generate HTML documentation and health dashboard",
    )
    docs_parser.add_argument(
        "--project",
        "-p",
        action="append",
        dest="projects",
        type=Path,
        default=None,
        help="Project root directory (can be specified multiple times; default: current directory)",
    )
    docs_parser.add_argument(
        "--config",
        default="fitness_functions.yaml",
        help="Path to fitness_functions.yaml (relative to project root)",
    )
    docs_parser.add_argument(
        "--provider",
        default="auto",
        help="Pipeline engine provider (default: auto-detected)",
    )

    docs_parser.add_argument(
        "--dialect",
        default=None,
        help="SQL dialect of models (dbt, Dataform, and Bruin; auto-inferred by default)",
    )
    docs_parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Path to precompiled manifest (dbt manifest.json, Dataform compilation_result.json, or Bruin parse-pipeline JSON)",
    )
    docs_parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=None,
        help="Output HTML path (default: project_root / tff_report.html)",
    )
    docs_parser.add_argument(
        "--no-log",
        action="store_true",
        help="Disable saving run execution logs to .tff_logs/",
    )
    docs_parser.add_argument(
        "--workers",
        type=positive_int,
        default=None,
        help="Number of parallel worker processes for model loading and AST traversal",
    )
    docs_parser.add_argument(
        "--chunk-size",
        type=positive_int,
        default=None,
        help="Chunk size of models per thread worker during parallel rule execution",
    )
    docs_parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable disk-based AST caching",
    )
    docs_parser.add_argument(
        "--offline",
        "--standalone",
        action="store_true",
        dest="offline",
        help="Generate a self-contained offline dashboard with inlined assets (no external CDN requests)",
    )
    docs_parser.add_argument(
        "--assets-dir",
        type=Path,
        default=None,
        help="Directory containing custom vendor assets to inline for offline mode",
    )
    docs_parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear persistent AST disk cache before execution",
    )

    # Init subcommand
    init_parser = subparsers.add_parser(
        "init",
        parents=[debug_parent],
        help="Scaffold an annotated starter fitness_functions.yaml configuration file",
        description="Scaffold an annotated starter fitness_functions.yaml configuration file in the project directory",
    )
    init_parser.add_argument(
        "--project",
        "-p",
        type=Path,
        default=Path.cwd(),
        help="Project root directory (default: current directory)",
    )
    init_parser.add_argument(
        "--force",
        "-f",
        action="store_true",
        help="Overwrite existing fitness_functions.yaml if present",
    )
    init_parser.add_argument(
        "--preset",
        choices=list(LAYER_PRESETS.keys()),
        default=None,
        help="Layer hierarchy preset to scaffold (default, dbt-standard, medallion, kimball, domain-driven)",
    )
    init_parser.add_argument(
        "--detect",
        action="store_true",
        help="Auto-detect the closest layer preset from project model directories and prefixes",
    )

    # Action subcommand
    action_parser = subparsers.add_parser(
        "action",
        parents=[debug_parent, safe_mode_parent],
        help="Run tff GitHub Action pipeline (health scoring, baseline comparison, PR comment)",
        description="Run tff checks, compare against base branch, emit GitHub annotations, and create/update PR comments",
    )
    action_parser.add_argument(
        "--project",
        "-p",
        action="append",
        dest="projects",
        type=Path,
        default=None,
        help="Project root directory (can be specified multiple times; default: current directory)",
    )
    action_parser.add_argument(
        "--provider",
        default="auto",
        help="Pipeline engine provider (default: auto-detected)",
    )

    action_parser.add_argument(
        "--config",
        default="fitness_functions.yaml",
        help="Path to fitness_functions.yaml (relative to project root)",
    )
    action_parser.add_argument(
        "--checks",
        default=None,
        help="Comma-separated checks to run (default: all enabled)",
    )
    action_parser.add_argument(
        "--fail-under",
        type=float,
        default=0.0,
        help="Minimum health score required to pass (0.0 - 100.0, default: 0.0)",
    )
    action_parser.add_argument(
        "--fail-level",
        choices=["error", "warning"],
        default="error",
        help="Failure severity level (default: error)",
    )
    action_parser.add_argument(
        "--comment-pr",
        default="false",
        help="Post or update PR summary comment with health score and violations ('true' or 'false', default: false)",
    )
    action_parser.add_argument(
        "--comment-tag",
        default=None,
        help="Scoped identifier for PR comments in monorepos/matrix builds (default: derived from project path)",
    )
    action_parser.add_argument(
        "--github-token",
        default=None,
        help="GitHub token for PR comment creation/updating (default: GITHUB_TOKEN env var)",
    )
    action_parser.add_argument(
        "--base-ref",
        default=None,
        help="Git base branch reference to compare health score against (e.g. main)",
    )
    action_parser.add_argument(
        "--diff-against-base",
        action="store_true",
        default=True,
        help="Compute health score diff against base branch if available (default: true)",
    )
    action_parser.add_argument(
        "--no-diff-against-base",
        action="store_false",
        dest="diff_against_base",
        help="Disable computing health score diff against base branch",
    )
    action_parser.add_argument(
        "--only-changed",
        action="store_true",
        default=False,
        help="Only gate and report violations for models/files modified in this pull request",
    )
    action_parser.add_argument(
        "--delta-only",
        "--delta",
        action="store_true",
        default=False,
        dest="delta_only",
        help="Delta mode: only gate, annotate, and report violations newly introduced vs base branch/manifest",
    )
    action_parser.add_argument(
        "--annotations",
        action="store_true",
        default=True,
        help="Emit GitHub Actions workflow command annotations (default: true)",
    )
    action_parser.add_argument(
        "--no-annotations",
        action="store_false",
        dest="annotations",
        help="Disable emitting GitHub Actions workflow command annotations",
    )
    action_parser.add_argument(
        "--annotations-level",
        choices=["all", "errors-only"],
        default="all",
        help="Filter emitted GitHub Actions annotations by severity (default: all)",
    )
    action_parser.add_argument(
        "--max-annotations-per-file",
        type=positive_int,
        default=None,
        help="Maximum number of GitHub Actions annotations to emit per file",
    )
    action_parser.add_argument(
        "--compact-ledger",
        action="store_true",
        default=True,
        help="Group PR comment ledger rows by model and rule (default: true)",
    )
    action_parser.add_argument(
        "--no-compact-ledger",
        action="store_false",
        dest="compact_ledger",
        help="Disable grouping PR comment ledger rows by model and rule",
    )
    action_parser.add_argument(
        "--pr-number",
        type=int,
        default=None,
        help="Pull request number (auto-detected from GITHUB_EVENT_PATH if omitted)",
    )
    action_parser.add_argument(
        "--repo",
        default=None,
        help="GitHub repository full name (owner/repo; auto-detected if omitted)",
    )
    action_parser.add_argument(
        "--dialect",
        default=None,
        help="SQL dialect of models (dbt, Dataform, and Bruin; auto-inferred by default)",
    )
    action_parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Path to precompiled manifest (dbt manifest.json, Dataform compilation_result.json, or Bruin parse-pipeline JSON)",
    )
    action_parser.add_argument(
        "--base-manifest",
        type=Path,
        default=None,
        help="Path to precompiled baseline manifest for base branch comparison (e.g. dbt Cloud production manifest)",
    )
    action_parser.add_argument(
        "--json",
        action="store_true",
        help="Output results in JSON format to stdout",
    )
    action_parser.add_argument(
        "--workers",
        type=positive_int,
        default=None,
        help="Number of parallel worker processes for model loading and AST traversal",
    )
    action_parser.add_argument(
        "--chunk-size",
        type=positive_int,
        default=None,
        help="Chunk size of models per thread worker during parallel rule execution",
    )

    explain_parser = subparsers.add_parser(
        "explain",
        parents=[debug_parent, safe_mode_parent],
        help="Explain a fitness check, connascence category, and remediation steps",
        description="Explain a fitness check, connascence category, and remediation steps",
    )
    explain_parser.add_argument(
        "rule",
        nargs="?",
        default=None,
        help="Name or alias of the check or category to explain (e.g. duplicate_ctes, ban_select_star, CoA, CoV, sqlcomplexity)",
    )
    explain_parser.add_argument(
        "model",
        nargs="?",
        default=None,
        help="Optional model name or file path to inspect (e.g. 'tff explain sqlcomplexity customers')",
    )
    explain_parser.add_argument(
        "--model",
        "-m",
        dest="model_opt",
        default=None,
        help="Model name or file path to inspect (e.g. 'tff explain sqlcomplexity --model customers')",
    )
    explain_parser.add_argument(
        "--project",
        "-p",
        action="append",
        dest="projects",
        type=Path,
        default=None,
        help="Project root directory (default: current directory)",
    )
    explain_parser.add_argument(
        "--config",
        default="fitness_functions.yaml",
        help="Path to fitness_functions.yaml (relative to project root)",
    )
    explain_parser.add_argument(
        "--dialect",
        default=None,
        help="SQL dialect of models (default: auto-inferred or duckdb)",
    )
    explain_parser.add_argument(
        "--all",
        action="store_true",
        help="List and describe all available fitness checks",
    )
    explain_parser.add_argument(
        "--json",
        action="store_true",
        help="Output check explanation or rule list in JSON format to stdout",
    )

    rules_parser = subparsers.add_parser(
        "rules",
        parents=[debug_parent, safe_mode_parent],
        help="List all available fitness checks and linter rules",
        description="List all available fitness checks and linter rules",
    )
    rules_parser.add_argument(
        "rule",
        nargs="?",
        default=None,
        help="Optional name or alias of a specific rule to explain",
    )
    rules_parser.add_argument(
        "--json",
        action="store_true",
        help="Output rules list in JSON format to stdout",
    )

    lsp_parser = subparsers.add_parser(
        "lsp",
        parents=[debug_parent, safe_mode_parent],
        help="Start Language Server Protocol (LSP) server over stdio",
        description="Start Language Server Protocol (LSP) server over stdio",
    )
    lsp_parser.add_argument(
        "--project",
        "-p",
        type=Path,
        default=None,
        help="Project root directory (default: workspace root from LSP initialize or cwd)",
    )
    lsp_parser.add_argument(
        "--stdio",
        action="store_true",
        default=True,
        help="Communicate over standard input/output (default)",
    )

    help_parser = subparsers.add_parser("help", parents=[debug_parent], help="Show help details for a command")
    help_parser.add_argument(
        "subcommand",
        nargs="?",
        choices=["lint", "check", "health", "info", "stats", "docs", "init", "action", "explain", "rules", "lsp"],
        help="Specific command to get help for",
    )

    if len(args_list) >= 2 and args_list[0] in ("lint", "check") and args_list[1] == "explain":
        remaining = [a for a in args_list[2:] if a != "for"]
        args_list = ["explain", *remaining]
    elif len(args_list) >= 1 and args_list[0] == "explain":
        args_list = ["explain", *[a for a in args_list[1:] if a != "for"]]

    args = parser.parse_args(args_list)

    safe_mode = is_safe_mode(getattr(args, "safe_mode", None))
    apply_safe_mode(safe_mode)

    is_debug = is_debug_enabled(args)
    setup_cli_logging(debug=is_debug)
    logger.debug(
        "tff v%s initialized with command: %s (args: %s)",
        __version__,
        args.command,
        mask_sensitive_args(args_list),
    )

    if args.command == "help":
        if args.subcommand in ("lint", "check"):
            lint_parser.print_help()
        elif args.subcommand == "health":
            health_parser.print_help()
        elif args.subcommand == "info":
            info_parser.print_help()
        elif args.subcommand == "stats":
            stats_parser.print_help()
        elif args.subcommand == "docs":
            docs_parser.print_help()
        elif args.subcommand == "init":
            init_parser.print_help()
        elif args.subcommand == "action":
            action_parser.print_help()
        elif args.subcommand == "explain":
            explain_parser.print_help()
        elif args.subcommand == "rules":
            rules_parser.print_help()
        elif args.subcommand == "lsp":
            lsp_parser.print_help()
        else:
            parser.print_help()
        return 0

    if args.command == "lsp":
        from tff.lsp.server import serve_stdio

        lsp_proj = getattr(args, "project", None)
        lsp_safe = getattr(args, "safe_mode", None)
        return serve_stdio(
            project_root=Path(lsp_proj).resolve() if lsp_proj is not None else None,
            safe_mode=lsp_safe,
        )

    if args.command in ("explain", "rules"):
        rule_arg = getattr(args, "rule", None)
        model_arg = getattr(args, "model_opt", None) or getattr(args, "model", None)
        show_all = getattr(args, "all", False) or (
            args.command == "rules" and not rule_arg and not model_arg
        )
        as_json = getattr(args, "json", False)
        project_roots_raw = getattr(args, "projects", None) or getattr(args, "project", None)
        config_path = getattr(args, "config", "fitness_functions.yaml")
        return handle_explain(
            rule_arg=rule_arg,
            model_arg=model_arg,
            as_json=as_json,
            show_all=show_all,
            project_roots=[Path(p).resolve() for p in project_roots_raw]
            if project_roots_raw
            else None,
            config_path=config_path,
            dialect=getattr(args, "dialect", None),
            manifest_path=getattr(args, "manifest", None),
        )

    # Normalize project roots
    project_roots: list[Path] = []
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

    # Preserve backward compatibility
    args.projects = project_roots
    args.project = project_roots[0]
    project_root = project_roots[0]

    # Register target projects' virtualenv site-packages if present (disabled in --safe-mode)
    safe_mode_active = is_safe_mode(getattr(args, "safe_mode", None))
    target_site_packages = [] if safe_mode_active else _inject_target_venv(project_roots)

    if args.command == "info":
        # Run info command: show diagnostics
        from rich.table import Table
        import json
        import re

        as_json = getattr(args, "json", False)
        console = Console()
        provider = args.provider
        if provider == "auto":
            try:
                cfg_path = args.config if args.config != "fitness_functions.yaml" else None
                provider = (
                    _detect_provider(project_roots, config_path=cfg_path)
                    if cfg_path
                    else _detect_provider(project_roots)
                )
            except Exception as e:
                err = (
                    e
                    if isinstance(e, TffError)
                    else _convert_to_provider_error(e, project_roots=project_roots)
                )
                render_cli_error(err)
                if not as_json:
                    console.print(f"[red]Error detecting provider: {e}[/red]")
                return 1
        config_path = args.config
        resolved_config = (
            project_root / config_path
            if not Path(config_path).is_absolute()
            else Path(config_path)
        )
        config_exists = resolved_config.is_file()
        config_loaded = False
        width = min(console.width if console.width else 80, 78)
        if not as_json:
            console.print("[bold]tff Info[/bold]  [dim]·  TRANSFORMATION FITNESS FUNCTIONS[/dim]")
            console.print("─" * width, style="dim")
        table = Table(show_header=False, box=None, padding=(0, 2, 0, 0))
        table.add_column()
        table.add_column()

        raw_ver = _get_package_version("tff-core", target_site_packages)
        tff_ver = raw_ver if raw_ver != "not installed" else __version__

        table.add_row("  [bold]Project root:[/bold]", str(project_root))
        table.add_row("  [bold]tff version:[/bold]", f"[bold blue]{tff_ver}[/bold blue]")
        table.add_row(
            "  [bold]Provider:[/bold]",
            _format_provider_status_display(provider, target_site_packages),
        )
        config_status = (
            "[green]found[/green]" if config_exists else "[red]missing[/red]"
        )
        table.add_row("  [bold]Config file:[/bold]", f"{args.config} ({config_status})")
        if config_exists:
            try:
                cfg = load_fitness_config(project_root, config_path)
                config_loaded = True
                contract_path = resolve_project_path(cfg, cfg.contract_groups_path)
                exclusions_path = resolve_project_path(cfg, cfg.exclusions_path)
                contract_status = (
                    "[green]found[/green]"
                    if contract_path.exists()
                    else "[red]missing[/red]"
                )
                exclusions_status = (
                    "[green]found[/green]"
                    if exclusions_path.exists()
                    else "[red]missing[/red]"
                )
                table.add_row(
                    "  [bold]Contract groups:[/bold]",
                    f"{contract_path} ({contract_status})",
                )
                table.add_row(
                    "  [bold]Exclusions:[/bold]",
                    f"{exclusions_path} ({exclusions_status})",
                )
                if hasattr(cfg, "plugins") and cfg.plugins:
                    for p in cfg.plugins:
                        table.add_row("  [bold]Plugin:[/bold]", str(p))
            except Exception as e:
                norm_err = (
                    normalize_validation_error(e, config_path=resolved_config)
                    if isinstance(e, ValidationError)
                    else e
                )
                if isinstance(norm_err, TffError):
                    render_cli_error(norm_err, debug=is_debug)
                if not as_json:
                    console.print(f"[yellow]Failed to load config: {norm_err}[/yellow]")
        if not as_json:
            console.print(table)

        show_all_adapters = getattr(args, "all_adapters", False)
        if not as_json and show_all_adapters:
            console.print("\n[bold]Adapter Versions[/bold]")
            console.print("─" * width, style="dim")

            ver_table = Table(show_header=False, box=None, padding=(0, 2, 0, 0))
            ver_table.add_column()
            ver_table.add_column()

            tff_ver_display = f"[bold blue]{tff_ver}[/bold blue]"
            ver_table.add_row("  [bold]tff-core[/bold]", tff_ver_display)

            has_sqlmesh, sqlmesh_ver = _get_sqlmesh_info(target_site_packages)
            if has_sqlmesh:
                if sqlmesh_ver:
                    sqlmesh_status = (
                        f"[bold blue]{sqlmesh_ver}[/bold blue] [dim](sqlmesh extra enabled)[/dim]"
                    )
                else:
                    sqlmesh_status = f"{tff_ver_display} [dim](sqlmesh extra enabled)[/dim]"
            else:
                sqlmesh_status = (
                    "[dim red]not enabled[/dim red] [dim](install using 'tff-core[sqlmesh]')[/dim]"
                )
            ver_table.add_row("  [bold]sqlmesh integration[/bold]", sqlmesh_status)
            ver_table.add_row(
                "  [bold]dbt integration[/bold]", f"{tff_ver_display} [dim](core)[/dim]"
            )
            ver_table.add_row(
                "  [bold]dataform integration[/bold]", f"{tff_ver_display} [dim](core)[/dim]"
            )
            ver_table.add_row(
                "  [bold]bruin integration[/bold]", f"{tff_ver_display} [dim](core)[/dim]"
            )
            from tff.core.adapter import get_available_providers

            for prov in get_available_providers():
                if prov not in ("dbt", "sqlmesh", "dataform", "bruin"):
                    ver_table.add_row(
                        f"  [bold]{prov} integration[/bold]", "[bold blue]plugin[/bold blue]"
                    )
            console.print(ver_table)

        try:
            adapter = _get_adapter(provider)
        except (TffError, ImportError, ValueError) as e:
            render_cli_error(e)
            if not as_json:
                console.print(f"[red]Error loading adapter: {e}[/red]")
            return 1

        diag_files = adapter.get_diagnostic_files(project_roots)
        if as_json:
            models_loaded = 0
            external_sources = 0
            try:
                loaded_models = adapter.load_models(project_roots)
                for m in loaded_models.values():
                    if getattr(m, "is_external", False):
                        external_sources += 1
                    elif not getattr(m, "is_symbolic", False):
                        models_loaded += 1
            except Exception:
                pass
            info_payload: dict[str, Any] = {
                "version": tff_ver,
                "provider": provider,
                "project_root": str(project_root),
                "projects": [str(p) for p in project_roots],
                "config_path": str(resolved_config),
                "config_loaded": config_loaded,
                "files": {
                    label: re.sub(r"\[/?[^\]]+\]", "", val)
                    for label, val in diag_files
                },
                "models_loaded": models_loaded,
                "external_sources": external_sources,
            }
            if show_all_adapters:
                has_sqlmesh, sqlmesh_ver = _get_sqlmesh_info(target_site_packages)
                from tff.core.adapter import get_available_providers

                info_payload["adapters"] = {
                    "tff-core": tff_ver,
                    "dbt": "core",
                    "dataform": "core",
                    "bruin": "core",
                    "sqlmesh": (
                        sqlmesh_ver
                        if sqlmesh_ver
                        else ("enabled" if has_sqlmesh else "not enabled")
                    ),
                    **{
                        p: "plugin"
                        for p in get_available_providers()
                        if p not in ("dbt", "sqlmesh", "dataform", "bruin")
                    },
                }
            print(json.dumps(info_payload, indent=2))
            return 0

        prov_table = Table(show_header=False, box=None, padding=(0, 2, 0, 0))
        prov_table.add_column()
        prov_table.add_column()

        from rich.markup import escape

        for label, val in diag_files:
            prov_table.add_row(f"  [bold]{escape(label)}[/bold]", val)
        if prov_table.row_count > 0:
            console.print("\n[bold]Provider Files[/bold]")
            console.print("─" * width, style="dim")
            console.print(prov_table)
        return 0

    if args.command == "stats":
        from tff.core.logs import collect_stats, render_ascii_chart
        from datetime import datetime
        import json

        history = collect_stats(project_roots, args.days)
        if not history:
            print("No tff run logs found under .tff_logs/.", file=sys.stderr)
            print(
                "Please run 'tff lint' or 'tff health' to generate reports first.",
                file=sys.stderr,
            )
            return 1

        if args.json:
            result_payload: dict[str, Any] = {
                "project_root": str(project_root),
                "days": args.days,
                "history": history,
            }
            if len(project_roots) > 1:
                result_payload["project_roots"] = [str(p) for p in project_roots]
            print(
                json.dumps(
                    result_payload,
                    indent=2,
                )
            )
            return 0

        # Output ASCII trend charts
        dates = [item["date"] for item in history]
        health_scores = [item["health_score"] for item in history]
        errors = [item["errors_count"] for item in history]
        warnings = [item["warnings_count"] for item in history]

        # 1. Health Score Trend
        console = Console()
        width = min(console.width if console.width else 80, 78)
        console.print("[bold]tff Project Health Score Trend[/bold]")
        console.print("─" * width, style="dim")
        has_health_data = any(h is not None for h in health_scores)
        if has_health_data:
            chart = render_ascii_chart(
                health_scores, dates, height=6, is_percentage=True
            )
            console.print(chart)
        else:
            console.print("  (No health score data in this timeframe)")
        console.print()

        # 2. Lint Violations Trend
        console.print("[bold]tff Lint Violations Trend (Errors & Warnings)[/bold]")
        console.print("─" * width, style="dim")
        has_lint_data = any(
            e is not None or w is not None for e, w in zip(errors, warnings)
        )
        if has_lint_data:
            total_violations = []
            for e, w in zip(errors, warnings):
                if e is None and w is None:
                    total_violations.append(None)
                else:
                    total_violations.append((e or 0) + (w or 0))
            chart = render_ascii_chart(
                total_violations, dates, height=6, is_percentage=False
            )
            console.print(chart)
        else:
            console.print("  (No lint violation data in this timeframe)")
        console.print()

        # 3. Summary Table
        from rich.table import Table

        table = Table(
            box=None,
            show_header=True,
            header_style="bold dim",
            padding=(0, 2, 0, 0),
        )
        table.add_column("Date", style="bold", no_wrap=True)
        table.add_column("Health Score", justify="right")
        table.add_column("Errors", justify="right")
        table.add_column("Warnings", justify="right")

        for item in history:
            try:
                dt = datetime.strptime(item["date"], "%Y-%m-%d")
                d_formatted = dt.strftime("%b %d")
            except Exception:
                d_formatted = item["date"]

            h_val = (
                f"{item['health_score']:.1f}%"
                if item["health_score"] is not None
                else "·"
            )
            e_val = (
                str(item["errors_count"]) if item["errors_count"] is not None else "·"
            )
            w_val = (
                str(item["warnings_count"])
                if item["warnings_count"] is not None
                else "·"
            )

            # Colorize output
            if item["health_score"] is not None:
                score = item["health_score"]
                color = "green" if score >= 90 else "yellow" if score >= 70 else "red"
                h_val = f"[{color}]{h_val}[/{color}]"

            if item["errors_count"] and item["errors_count"] > 0:
                e_val = f"[red]{e_val}[/red]"
            if item["warnings_count"] and item["warnings_count"] > 0:
                w_val = f"[yellow]{w_val}[/yellow]"

            table.add_row(d_formatted, h_val, e_val, w_val)

        console.print("[bold]Summary History[/bold]")
        console.print("─" * width, style="dim")
        console.print(table)
        return 0

    if args.command == "docs":
        provider = args.provider
        if provider == "auto":
            try:
                cfg_path = getattr(args, "config", None)
                if cfg_path and cfg_path != "fitness_functions.yaml":
                    provider = _detect_provider(project_roots, config_path=cfg_path)
                else:
                    provider = _detect_provider(project_roots)
            except TffError:
                raise
            except ValueError as e:
                raise _convert_to_provider_error(e, project_roots=project_roots) from e

        from tff.core.docs import generate_docs_dashboard

        target_project_root = (
            project_roots if len(project_roots) > 1 else project_root
        )

        docs_kwargs: dict[str, Any] = {
            "project_root": target_project_root,
            "output_path": args.output,
            "provider": provider,
            "dialect": args.dialect,
            "config_path": args.config,
        }
        if getattr(args, "no_log", False):
            docs_kwargs["no_log"] = True
        if getattr(args, "manifest", None) is not None:
            docs_kwargs["manifest_path"] = args.manifest
        if getattr(args, "workers", None) is not None:
            docs_kwargs["workers"] = args.workers
        if getattr(args, "chunk_size", None) is not None:
            docs_kwargs["chunk_size"] = args.chunk_size
        if getattr(args, "offline", False):
            docs_kwargs["offline"] = True
        if getattr(args, "assets_dir", None) is not None:
            docs_kwargs["assets_dir"] = args.assets_dir
        if getattr(args, "no_cache", False):
            os.environ["TFF_NO_CACHE"] = "1"
            logger.debug("AST caching disabled via --no-cache")
        if getattr(args, "clear_cache", False):
            from tff.core.ast_cache import clear_ast_cache

            cleared = clear_ast_cache(project_root=project_root)
            logger.debug("Cleared %d AST cache files", cleared)
            print(f"Cleared {cleared} AST cache file(s).")
        try:
            output_file = generate_docs_dashboard(**docs_kwargs)
            print(f"Successfully generated HTML dashboard at: {output_file}")
            return 0
        except ValidationError as e:
            raise normalize_validation_error(e, config_path=args.config) from e
        except TffError:
            raise
        except Exception as e:
            print(f"Error generating dashboard: {e}", file=sys.stderr)
            return 1

    if args.command == "init":
        project_root = args.project.resolve()
        target_path = project_root / "fitness_functions.yaml"
        file_existed = target_path.exists()
        requested_preset = getattr(args, "preset", None)
        if requested_preset is None and getattr(args, "detect", False):
            requested_preset = detect_layer_preset(project_root)
        try:
            init_kwargs: dict[str, Any] = {"force": getattr(args, "force", False)}
            if requested_preset is not None:
                init_kwargs["preset"] = requested_preset
            init_fitness_config(project_root, **init_kwargs)
            action = "Overwrote" if file_existed else "Created"
            preset_note = f" (preset: {requested_preset})" if requested_preset else ""
            print(f"{action} {target_path.name} in {project_root}{preset_note}")
            return 0
        except FileExistsError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        except TffError:
            raise
        except Exception as e:
            print(f"Error creating configuration file: {e}", file=sys.stderr)
            return 1

    if args.command == "action":
        from tff.core.action import execute_action

        return execute_action(args)

    if args.command in ("lint", "check", "health"):
        logger.debug("Project root directories: %s", project_roots)

        # 1. Determine provider
        provider = args.provider
        if provider == "auto":
            try:
                cfg_path = args.config if args.config != "fitness_functions.yaml" else None
                provider = (
                    _detect_provider(project_roots, config_path=cfg_path)
                    if cfg_path
                    else _detect_provider(project_roots)
                )
                logger.debug("Auto-detected provider: %s", provider)
            except TffError:
                raise
            except ValueError as e:
                logger.debug("Provider auto-detection error: %s", e)
                raise _convert_to_provider_error(e, project_roots=project_roots) from e
        else:
            logger.debug("Using specified provider: %s", provider)

        # 2. Get adapter (checks adapter availability)
        try:
            adapter = _get_adapter(provider)
            logger.debug("Loaded pipeline adapter: %s", adapter.provider_name)
        except TffError:
            raise
        except ImportError as e:
            logger.debug("Failed to load adapter: %s", e)
            raise _convert_to_dependency_error(
                e, provider=provider, project_roots=project_roots
            ) from e
        except ValueError as e:
            logger.debug("Failed to load adapter: %s", e)
            raise _convert_to_provider_error(
                e, provider=provider, project_roots=project_roots
            ) from e

        # 3. Load config
        try:
            logger.debug("Loading config from %s (project: %s)", args.config, project_root)
            config = load_fitness_config(
                project_root,
                config_path=args.config,
            )
            logger.debug("Loaded config: %s", config)
        except ValidationError as e:
            raise normalize_validation_error(e, config_path=args.config) from e
        except TffError:
            raise
        except Exception as e:
            logger.debug("Failed to load config: %s", e)
            print(f"Error loading configuration: {e}", file=sys.stderr)
            return 1

        if not getattr(config, "_config_file_found", True) and not getattr(args, "json", False):
            print(MISSING_CONFIG_NOTICE, file=sys.stderr)

        if getattr(args, "workers", None) is not None:
            config.workers = args.workers
            logger.debug("Set config.workers to %d from CLI flag", args.workers)
        if getattr(args, "chunk_size", None) is not None:
            config.chunk_size = args.chunk_size
            logger.debug("Set config.chunk_size to %d from CLI flag", args.chunk_size)
        if getattr(args, "no_cache", False):
            config.cache_ast = False
            os.environ["TFF_NO_CACHE"] = "1"
            logger.debug("AST caching disabled via --no-cache")
        elif not getattr(config, "cache_ast", True):
            os.environ["TFF_NO_CACHE"] = "1"
            logger.debug("AST caching disabled via config")

        if getattr(args, "clear_cache", False):
            from tff.core.ast_cache import clear_ast_cache

            custom_cache = getattr(config, "cache_dir", None) if config else None
            cleared = clear_ast_cache(project_root=project_root, custom_dir=custom_cache)
            logger.debug("Cleared %d AST cache files", cleared)
            if not getattr(args, "json", False):
                print(f"Cleared {cleared} AST cache file(s).")

        if args.command in ("lint", "check"):
            checks = _parse_checks(args.checks)
        else:
            checks = None  # Always run all checks for health report

        # 4. Run checks
        if provider == "sqlmesh" and args.dialect is not None:
            print(
                "Warning: --dialect is ignored for SQLMesh projects (dialects are defined directly on models).",
                file=sys.stderr,
            )

        manifest_path = getattr(args, "manifest", None)
        logger.debug(
            "Running %s checks with adapter '%s' (checks=%s, dialect=%s, manifest=%s)",
            args.command,
            adapter.provider_name,
            checks,
            args.dialect,
            manifest_path,
        )

        # Git-scoping evaluation (--staged / --since / --diff)
        is_staged = getattr(args, "staged", False) is True
        since_raw = getattr(args, "since", None)
        since_ref = since_raw if isinstance(since_raw, str) and since_raw.strip() else None
        is_git_scoped = is_staged or (since_ref is not None)

        scoped_models: set[str] | None = None
        models: dict[str, ModelRepresentation] | None = None

        if is_git_scoped:
            from tff.core.git import (
                get_git_root,
                get_staged_files,
                get_changed_files_since,
                map_files_to_model_names,
            )
            from tff.core.exceptions import TffGitError

            repo_root = get_git_root(project_root)
            if repo_root is None:
                raise TffGitError(
                    "Git repository not found for git-scoped execution (--staged / --since / --diff).",
                    hint="Ensure you are running inside a git repository or remove git scoping flags.",
                )

            changed_files: set[str] = set()
            if is_staged:
                changed_files.update(get_staged_files(repo_root))
            if since_ref:
                changed_files.update(get_changed_files_since(repo_root, since_ref))

            logger.debug("Git-scoped files detected: %s", changed_files)

            model_candidate_files = {
                f
                for f in changed_files
                if Path(f).suffix.lower() in (".sql", ".sqlx", ".py", ".yaml", ".yml")
            }

            if not model_candidate_files:
                scoped_models = set()
                models = {}
            else:
                models = adapter.load_models(
                    project_root=project_roots,
                    dialect=args.dialect,
                    manifest_path=manifest_path,
                )

                scoped_models = map_files_to_model_names(
                    models,
                    model_candidate_files,
                    project_root=project_root,
                    repo_root=repo_root,
                )
                logger.debug("Mapped git-scoped files to models: %s", scoped_models)

        def _run_adapter(
            models_arg: dict[str, ModelRepresentation] | None = None,
        ) -> tuple[list[LintFinding], int, list[str]]:
            call_kwargs: dict[str, Any] = {
                "project_root": project_roots,
                "config": config,
                "checks": checks,
                "dialect": args.dialect,
                "manifest_path": manifest_path,
            }
            if models_arg is not None:
                call_kwargs["models"] = models_arg
            if scoped_models is not None:
                call_kwargs["scoped_models"] = scoped_models
            chunk_size = getattr(args, "chunk_size", None)
            if chunk_size is not None:
                call_kwargs["chunk_size"] = chunk_size
            return call_adapter_run_checks(adapter, **call_kwargs)

        is_interactive = (
            sys.stderr.isatty()
            and not getattr(args, "json", False)
            and getattr(args, "format", None) not in ("json", "sarif", "github")
            and os.environ.get("TERM") != "dumb"
            and os.environ.get("CI") not in ("1", "true")
        )

        import time

        start_time = time.perf_counter()
        if is_git_scoped and scoped_models is not None and len(scoped_models) == 0:
            findings = []
            models_checked = 0
            executed_checks = checks or []
            execution_duration = 0.0
        else:
            try:
                if is_interactive:
                    from tff.core.spinner import get_status

                    with get_status(
                        f"Evaluating fitness functions with {adapter.provider_name}...",
                        console=Console(stderr=True),
                    ):
                        findings, models_checked, executed_checks = _run_adapter(models)
                else:
                    findings, models_checked, executed_checks = _run_adapter(models)
                execution_duration = time.perf_counter() - start_time
                logger.debug(
                    "Check execution completed in %.2fs: evaluated %d model(s), executed %s, found %d violation(s)",
                    execution_duration,
                    models_checked,
                    executed_checks,
                    len(findings),
                )
            except TffError:
                raise
            except Exception as e:
                logger.debug("Error executing checks: %s", e)
                print(f"Error executing checks: {e}", file=sys.stderr)
                return 1

        # Apply auto-fixes if --fix is set
        if args.command in ("lint", "check") and getattr(args, "fix", False) and findings:
            if models is None:
                try:
                    if is_interactive:
                        from tff.core.spinner import get_status

                        with get_status(
                            f"Loading models for autofix with {adapter.provider_name}...",
                            console=Console(stderr=True),
                        ):
                            models = adapter.load_models(
                                project_root=project_roots,
                                dialect=args.dialect,
                                manifest_path=manifest_path,
                            )
                    else:
                        models = adapter.load_models(
                            project_root=project_roots,
                            dialect=args.dialect,
                            manifest_path=manifest_path,
                        )
                except Exception as e:
                    models = {}
                    print(
                        f"Warning: Could not load models for autofix: {e}", file=sys.stderr
                    )

            if models:
                from tff.core.autofix import apply_autofixes

                if is_interactive:
                    from tff.core.spinner import get_progress

                    with get_progress(console=Console(stderr=True)) as progress:
                        task = progress.add_task("Applying auto-fixes...", total=None)

                        def _on_fix_progress(abs_path: Path, current: int, total: int) -> None:
                            progress.update(
                                task,
                                total=total,
                                completed=current,
                                description=f"Applying auto-fixes ({abs_path.name})...",
                            )

                        fix_logs = apply_autofixes(
                            project_roots,
                            adapter,
                            findings,
                            models,
                            config=config,
                            on_progress=_on_fix_progress,
                        )
                else:
                    fix_logs = apply_autofixes(project_roots, adapter, findings, models, config=config)
                if fix_logs:
                    if not args.json:
                        console = Console(stderr=True)
                        for log in fix_logs:
                            console.print(f"[green]PASS[/green] {log}", highlight=False)
                    # Re-run checks to get the final state of the files (pass models_arg=None so adapter reloads from disk)
                    try:
                        rerun_start = time.perf_counter()
                        if is_interactive:
                            from tff.core.spinner import get_status

                            with get_status(
                                f"Re-evaluating fitness functions with {adapter.provider_name}...",
                                console=Console(stderr=True),
                            ):
                                findings, models_checked, executed_checks = _run_adapter(None)
                        else:
                            findings, models_checked, executed_checks = _run_adapter(None)
                        execution_duration = time.perf_counter() - rerun_start
                    except TffError:
                        raise
                    except Exception as e:
                        print(
                            f"Error executing checks after autofix: {e}",
                            file=sys.stderr,
                        )
                        return 1

        if args.command in ("lint", "check"):
            # 5. Render report
            from tff.core.logs import get_lint_json_data, save_log
            from tff.core.formatters import (
                emit_github_annotations,
                generate_junit_xml,
                generate_sarif_report,
            )
            import json

            json_data = get_lint_json_data(
                findings,
                models_checked,
                args.fail_level,
                duration=execution_duration,
            )
            save_log(
                project_root,
                "lint",
                json_data,
                no_log=getattr(args, "no_log", False),
            )

            # Write JUnit XML if requested
            if getattr(args, "junit_xml", None):
                xml_path = Path(args.junit_xml).resolve()
                xml_path.parent.mkdir(parents=True, exist_ok=True)
                xml_content = generate_junit_xml(
                    findings,
                    project_root=project_root,
                    fail_level=args.fail_level,
                )
                xml_path.write_text(xml_content, encoding="utf-8")

            output_format = args.format or ("json" if args.json else "text")

            # Determine whether and where to emit GitHub Actions workflow command annotations
            is_github_actions = os.environ.get("GITHUB_ACTIONS") == "true"
            github_annotations_requested = getattr(args, "github_annotations", False)
            annotations_errors_only = (
                getattr(args, "annotations_level", "all") == "errors-only"
            )
            max_annotations_per_file = getattr(args, "max_annotations_per_file", None)

            if output_format == "github":
                # Pure annotations mode directly to stdout (no tables or banners)
                if findings:
                    emit_github_annotations(
                        findings,
                        project_root=project_root,
                        stream=sys.stdout,
                        max_annotations_per_file=max_annotations_per_file,
                        errors_only=annotations_errors_only,
                    )
                passed = json_data["passed"]
                return 0 if passed else 1

            # For text format: emit annotations to stdout (explicitly requested or auto-detected in CI)
            # For structured formats (sarif/json): if explicitly requested, route to stderr to keep stdout JSON clean
            if output_format == "text":
                if (github_annotations_requested or is_github_actions) and findings:
                    emit_github_annotations(
                        findings,
                        project_root=project_root,
                        stream=sys.stdout,
                        max_annotations_per_file=max_annotations_per_file,
                        errors_only=annotations_errors_only,
                    )
            elif output_format in ("sarif", "json"):
                if github_annotations_requested and findings:
                    emit_github_annotations(
                        findings,
                        project_root=project_root,
                        stream=sys.stderr,
                        max_annotations_per_file=max_annotations_per_file,
                        errors_only=annotations_errors_only,
                    )

            if output_format == "sarif":
                sarif_data = generate_sarif_report(
                    findings,
                    project_root=project_root,
                    tool_version=__version__,
                )
                print(json.dumps(sarif_data, indent=2))
                passed = json_data["passed"]
            elif output_format == "json":
                print(json.dumps(json_data, indent=2))
                passed = json_data["passed"]
            else:
                passed = render_lint_report(
                    findings,
                    models_checked=models_checked,
                    executed_checks=executed_checks,
                    fail_level=args.fail_level,  # type: ignore[arg-type]
                    group_by=args.group_by,  # type: ignore[arg-type]
                    duration=execution_duration,
                )
            logger.debug("Lint report finished: passed=%s", passed)
            return 0 if passed else 1
        else:
            # health command
            from tff.core.health import calculate_health_scores, render_health_report
            from tff.core.logs import get_health_json_data, save_log
            import json

            scope: list[str] | None = getattr(args, "scope", None)
            group_by: str = getattr(args, "group_by", "connascence")

            scoped_models_count = None
            if scope:
                scoped_files: set[Path] = set()
                for sc in scope:
                    sc_path = (project_root / sc).resolve()
                    if sc_path.is_file():
                        scoped_files.add(sc_path)
                    elif sc_path.is_dir():
                        for p in sc_path.rglob("*"):
                            if p.is_file() and p.suffix in (".sql", ".sqlx"):
                                scoped_files.add(p.resolve())
                if scoped_files:
                    scoped_models_count = len(scoped_files)
            elif is_git_scoped:
                scoped_models_count = models_checked

            scores = calculate_health_scores(
                findings,
                models_checked,
                config,
                provider,
                scope=scope,
                scoped_models_count=scoped_models_count,
            )

            effective_models_checked = (
                scoped_models_count
                if scoped_models_count is not None
                else models_checked
            )
            json_data = get_health_json_data(
                scores,
                effective_models_checked,
                duration=execution_duration,
            )
            save_log(
                project_root,
                "health",
                json_data,
                no_log=getattr(args, "no_log", False),
            )

            if args.json:
                print(json.dumps(json_data, indent=2))
            else:
                render_health_report(
                    scores,
                    config,
                    provider,
                    group_by=group_by,
                    duration=execution_duration,
                    fail_under=args.fail_under,
                    verbose=getattr(args, "verbose", False),
                    project_root=project_root,
                )

            overall_score = scores["overall_score"]
            logger.debug("Overall project health score: %.2f%% (fail_under=%.1f%%)", overall_score, args.fail_under)
            if args.fail_under > 0.0 and overall_score < args.fail_under:
                if not args.json:
                    print(
                        f"Error: Project health score {overall_score:.1f}% is below threshold {args.fail_under:.1f}%",
                        file=sys.stderr,
                    )
                return 1
            return 0

    return 1


def _deprecated_provider_cli(fn: Any, args: Any) -> int:
    """Execute a deprecated provider CLI handler with standardized TffError rendering."""
    try:
        return fn(args)
    except TffError as err:
        render_cli_error(err)
        return 1


def _is_debug_requested(argv: list[str] | None = None) -> bool:
    """Return True if --debug was passed in argv or TFF_DEBUG=1 is set."""
    if is_debug_enabled():
        return True
    args_list = sys.argv[1:] if argv is None else argv
    return "--debug" in args_list


def main(argv: list[str] | None = None) -> int:
    orig_tff_no_cache = os.environ.get("TFF_NO_CACHE")
    orig_safe_mode_state = apply_safe_mode(is_safe_mode())
    console = Console(stderr=True)
    debug = _is_debug_requested(argv)
    try:
        try:
            return _main_impl(argv)
        except ValidationError as exc:
            render_cli_error(normalize_validation_error(exc), console=console, debug=debug)
            return 1
        except TffError as err:
            render_cli_error(err, console=console, debug=debug)
            return 1
        except KeyboardInterrupt:
            console.print("Aborted by user.")
            return 130
        except Exception as exc:
            if debug:
                console.print_exception()
            else:
                console.print(f"[bold red]FAIL Unexpected Error:[/bold red] {escape(str(exc))}")
                console.print("  [dim]●[/dim] Please report this issue at: https://github.com/tjirab/tff/issues")
                console.print("  [dim]●[/dim] [bold blue]Hint:[/bold blue] Re-run with [bold]--debug[/bold] or set [bold]TFF_DEBUG=1[/bold] to display the full traceback.")
            return 1
    finally:
        if orig_tff_no_cache is None:
            os.environ.pop("TFF_NO_CACHE", None)
        else:
            os.environ["TFF_NO_CACHE"] = orig_tff_no_cache
        restore_safe_mode(orig_safe_mode_state)



if __name__ == "__main__":
    sys.exit(main())
