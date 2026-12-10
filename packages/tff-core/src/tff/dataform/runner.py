"""Orchestrator runner executing tff-core rules and checks against Dataform models."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Sequence

from tff.core.config import FitnessFunctionsConfig, load_fitness_config
from tff.core.model import ModelRepresentation
from tff.core.registry import registry
from tff.core.report import LintFinding
from tff.dataform.manifest import load_dataform_models

logger = logging.getLogger(__name__)

CHECK_COLLECTORS = {
    c.finding_id: c.get_collector_fn()
    for c in registry.dag_checks()
    if c.get_collector_fn() is not None
}


def collect_dataform_rules_findings(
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
    return registry.is_check_enabled(config, check_name, provider="dataform")


def run_all_checks(
    project_root: Path | Sequence[Path] | None = None,
    config: FitnessFunctionsConfig | None = None,
    checks: list[str] | None = None,
    dialect: str | None = None,
    manifest_path: str | Path | None = None,
    models: dict[str, ModelRepresentation] | None = None,
    workers: int | None = None,
    scoped_models: set[str] | None = None,
    chunk_size: int | None = None,
) -> tuple[list[LintFinding], int, list[str]]:
    project_root = project_root or Path.cwd()
    if config is None:
        first_root = project_root if isinstance(project_root, Path) else project_root[0]
        config = load_fitness_config(Path(first_root))

    resolved_workers = workers if workers is not None else getattr(config, "workers", None)

    # Load Dataform models if not already provided
    if models is None:
        models = load_dataform_models(
            project_root,
            manifest_path=manifest_path,
            dialect=dialect,
            max_workers=resolved_workers,
            config=config,
        )

    findings, selected = registry.run_checks(
        models=models,
        config=config,
        checks=checks,
        provider="dataform",
        max_workers=resolved_workers,
        scoped_models=scoped_models,
        chunk_size=chunk_size,
    )

    if scoped_models is not None:
        models_checked = len(scoped_models)
    else:
        # Count of non-external, non-symbolic models checked
        models_checked = sum(
            1 for m in models.values() if not m.is_external and not m.is_symbolic
        )

    return findings, models_checked, selected
