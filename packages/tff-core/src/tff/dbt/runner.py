"""Orchestrator runner executing tff-core rules and checks against dbt manifest models."""

from __future__ import annotations

import logging
from pathlib import Path

from typing import Sequence

from tff.core.adapter import normalize_project_roots
from tff.core.config import FitnessFunctionsConfig, load_fitness_config
from tff.core.model import ModelRepresentation
from tff.core.registry import registry
from tff.core.report import LintFinding
from tff.dbt.manifest import load_dbt_models

logger = logging.getLogger(__name__)

CHECK_COLLECTORS = {
    c.finding_id: c.get_collector_fn()
    for c in registry.dag_checks()
    if c.get_collector_fn() is not None
}


def collect_dbt_rules_findings(
    models: dict[str, ModelRepresentation],
    config: FitnessFunctionsConfig | None = None,
    chunk_size: int | None = None,
) -> list[LintFinding]:
    """Collect findings for all registered model-level rules."""
    resolved_config = config or FitnessFunctionsConfig()
    findings: list[LintFinding] = []
    for rule_def in registry.model_rules():
        findings.extend(rule_def.run(models, config=resolved_config, chunk_size=chunk_size))
    return findings


def _check_enabled(config: FitnessFunctionsConfig, check_name: str) -> bool:
    return registry.is_check_enabled(config, check_name, provider="dbt")


def run_all_checks(
    project_root: Path | Sequence[Path] | None = None,
    config: FitnessFunctionsConfig | None = None,
    checks: list[str] | None = None,
    dialect: str | None = None,
    models: dict[str, ModelRepresentation] | None = None,
    workers: int | None = None,
    scoped_models: set[str] | None = None,
    chunk_size: int | None = None,
    manifest_path: str | Path | None = None,
) -> tuple[list[LintFinding], int, list[str]]:
    roots = normalize_project_roots(project_root) if project_root is not None else [Path.cwd()]
    primary_root = roots[0]
    if config is None:
        config = load_fitness_config(primary_root)

    resolved_workers = workers if workers is not None else getattr(config, "workers", None)

    # Parse and load manifest.json if models not already provided
    if models is None:
        target_root = roots if len(roots) > 1 else primary_root
        if manifest_path is not None:
            models = load_dbt_models(
                target_root,
                dialect=dialect,
                max_workers=resolved_workers,
                config=config,
                manifest_path=manifest_path,
            )
        else:
            models = load_dbt_models(
                target_root,
                dialect=dialect,
                max_workers=resolved_workers,
                config=config,
            )

    findings, selected = registry.run_checks(
        models=models,
        config=config,
        checks=checks,
        provider="dbt",
        max_workers=resolved_workers,
        scoped_models=scoped_models,
        chunk_size=chunk_size,
    )

    if scoped_models is not None:
        models_checked = len(scoped_models)
    else:
        models_checked = sum(
            1 for m in models.values() if not m.is_external and not m.is_symbolic
        )

    return findings, models_checked, selected
