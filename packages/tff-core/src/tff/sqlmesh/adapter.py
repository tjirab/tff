"""SQLMesh adapter implementation for tff."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from tff.core.adapter import PipelineAdapter, normalize_project_roots

if TYPE_CHECKING:
    from tff.core.config import FitnessFunctionsConfig
    from tff.core.model import ModelRepresentation
    from tff.core.report import LintFinding


class SQLMeshAdapter(PipelineAdapter):
    """Pipeline adapter for SQLMesh projects."""

    @property
    def provider_name(self) -> str:
        return "sqlmesh"

    def is_applicable(self, project_root: Path) -> bool:
        from tff.core.adapter import _detect_provider_from_models, is_sqlmesh_project

        if is_sqlmesh_project(project_root):
            return True
        return _detect_provider_from_models(project_root) == "sqlmesh"

    def load_models(
        self,
        project_root: Path | Sequence[Path],
        dialect: str | None = None,
        manifest_path: str | Path | None = None,
    ) -> dict[str, ModelRepresentation]:
        from tff.core.config import is_safe_mode, safe_mode_env
        from tff.sqlmesh.static_parser import (
            assert_sqlmesh_safe_mode,
            is_sqlmesh_installed,
            load_sqlmesh_models_static,
        )

        roots = normalize_project_roots(project_root)
        with safe_mode_env(is_safe_mode()):
            if is_sqlmesh_installed():
                try:
                    from sqlmesh.core.context import Context
                    from tff.sqlmesh.loader import FitnessLoader
                    from tff.sqlmesh.runner import map_sqlmesh_context_models
                except ImportError:
                    return load_sqlmesh_models_static(roots, dialect=dialect)

                assert_sqlmesh_safe_mode(roots)
                context = Context(
                    paths=[str(r) for r in roots],
                    loader=FitnessLoader,
                )
                return map_sqlmesh_context_models(context)
            return load_sqlmesh_models_static(roots, dialect=dialect)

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
        from typing import Any
        from tff.sqlmesh.runner import run_all_checks

        kwargs: dict[str, Any] = {
            "project_root": project_root,
            "config": config,
            "checks": checks,
            "models": models,
        }
        if dialect is not None:
            kwargs["dialect"] = dialect
        if scoped_models is not None:
            kwargs["scoped_models"] = scoped_models
        if chunk_size is not None:
            kwargs["chunk_size"] = chunk_size
        return run_all_checks(**kwargs)

    def get_diagnostic_files(
        self, project_root: Path | Sequence[Path]
    ) -> list[tuple[str, str]]:
        roots = normalize_project_roots(project_root)
        rows: list[tuple[str, str]] = []
        for root in roots:
            prefix = f"[{root.name}] " if len(roots) > 1 else ""
            config_py = root / "config.py"
            settings_yaml = root / "settings.yaml"
            config_py_status = (
                "[green]found[/green]" if config_py.exists() else "[red]missing[/red]"
            )
            settings_yaml_status = (
                "[green]found[/green]"
                if settings_yaml.exists()
                else "[red]missing[/red]"
            )
            rows.append((f"{prefix}config.py", f"{config_py} ({config_py_status})"))
            rows.append((f"{prefix}settings.yaml", f"{settings_yaml} ({settings_yaml_status})"))
        return rows
