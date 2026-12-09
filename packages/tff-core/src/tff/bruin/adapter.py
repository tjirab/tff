"""Bruin adapter implementation for tff."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from tff.core.adapter import PipelineAdapter, normalize_project_roots

if TYPE_CHECKING:
    from tff.core.config import FitnessFunctionsConfig
    from tff.core.model import ModelRepresentation
    from tff.core.report import LintFinding


class BruinAdapter(PipelineAdapter):
    """Pipeline adapter for Bruin projects."""

    @property
    def provider_name(self) -> str:
        return "bruin"

    def is_applicable(self, project_root: Path) -> bool:
        from tff.core.adapter import _detect_provider_from_models, is_bruin_project

        if is_bruin_project(project_root):
            return True
        return _detect_provider_from_models(project_root) == "bruin"

    def load_models(
        self,
        project_root: Path | Sequence[Path],
        dialect: str | None = None,
        manifest_path: str | Path | None = None,
    ) -> dict[str, ModelRepresentation]:
        from tff.bruin.manifest import load_bruin_models

        roots = normalize_project_roots(project_root)
        root_arg = roots[0] if len(roots) == 1 else roots
        return load_bruin_models(
            project_root=root_arg,
            manifest_path=manifest_path,
            dialect=dialect,
        )

    def run_checks(
        self,
        project_root: Path | Sequence[Path],
        config: FitnessFunctionsConfig,
        checks: list[str] | None = None,
        dialect: str | None = None,
        manifest_path: str | Path | None = None,
        models: dict[str, ModelRepresentation] | None = None,
        scoped_models: set[str] | None = None,
        chunk_size: int | None = None,
    ) -> tuple[list[LintFinding], int, list[str]]:
        from tff.bruin.runner import run_all_checks

        roots = normalize_project_roots(project_root)
        root_arg = roots[0] if len(roots) == 1 else roots
        kwargs: dict[str, Any] = {
            "project_root": root_arg,
            "config": config,
            "checks": checks,
            "dialect": dialect,
            "manifest_path": manifest_path,
            "models": models,
        }
        if scoped_models is not None:
            kwargs["scoped_models"] = scoped_models
        if chunk_size is not None:
            kwargs["chunk_size"] = chunk_size
        return run_all_checks(**kwargs)

    def get_diagnostic_files(
        self, project_root: Path | Sequence[Path]
    ) -> list[tuple[str, str]]:
        from tff.bruin.manifest import _discover_pipeline_dirs

        roots = normalize_project_roots(project_root)
        rows: list[tuple[str, str]] = []
        for root in roots:
            prefix = f"[{root.name}] " if len(roots) > 1 else ""
            bruin_yml = root / ".bruin.yml"
            bruin_status = (
                "[green]found[/green]" if bruin_yml.is_file() else "[dim]not found[/dim]"
            )
            rows.append((f"{prefix}.bruin.yml", f"{bruin_yml} ({bruin_status})"))

            pipeline_dirs = _discover_pipeline_dirs(root)
            if pipeline_dirs:
                for p_dir in pipeline_dirs:
                    p_file = (
                        p_dir / "pipeline.yml"
                        if (p_dir / "pipeline.yml").is_file()
                        else p_dir / "pipeline.yaml"
                    )
                    rel = (
                        p_file.relative_to(root)
                        if p_file.is_relative_to(root)
                        else p_file
                    )
                    rows.append((f"{prefix}{rel}", f"{p_file} ([green]found[/green])"))
            else:
                rows.append((f"{prefix}pipeline.yml", "[red]missing[/red]"))
        return rows
