"""Orchestrator runner executing tff-core rules and checks against Bruin assets."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from tff.bruin.manifest import load_bruin_models
from tff.core.config import FitnessFunctionsConfig, load_fitness_config
from tff.core.model import ModelRepresentation
from tff.core.registry import registry
from tff.core.report import LintFinding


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
    """Run all enabled tff rules and DAG checks against a Bruin project."""
    project_root = project_root or Path.cwd()
    if config is None:
        first_root = project_root[0] if isinstance(project_root, (list, tuple)) else project_root
        config = load_fitness_config(Path(first_root))

    resolved_workers = workers if workers is not None else getattr(config, "workers", None)

    if models is None:
        models = load_bruin_models(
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
        provider="bruin",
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
