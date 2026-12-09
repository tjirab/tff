"""SQLMesh loader that wraps tff-core package rules and registers them."""

from __future__ import annotations

import os
import typing as t
from pathlib import Path

from sqlglot.helper import subclasses
from sqlmesh.core import constants as c
from sqlmesh.core.linter.definition import RuleSet
from sqlmesh.core.linter.rule import Rule as SqlMeshRule, RuleViolation as SqlMeshRuleViolation
from sqlmesh.core.model import Model as SqlMeshModel
from sqlmesh.core.loader import SqlMeshLoader
from sqlmesh.utils import UniqueKeyDict
from sqlmesh.utils.metaprogramming import import_python_file

from tff.core.config import FitnessFunctionsConfig, is_safe_mode, load_fitness_config
from tff.core.exceptions import TffConfigError
from tff.core.model import ColumnRepresentation, ModelRepresentation
from tff.core.registry import CheckRegistry
from tff.core.rules import ALL_RULES as CORE_RULES


def map_sqlmesh_model(model: SqlMeshModel) -> ModelRepresentation:
    column_descriptions = getattr(model, "column_descriptions", {}) or {}
    columns_to_types = {
        name: str(dtype)
        for name, dtype in (model.columns_to_types or {}).items()
    }
    columns = {
        name.lower(): ColumnRepresentation(
            name=name,
            data_type=str(dtype).lower(),
            description=column_descriptions.get(name),
            tags=[],
            meta={},
        )
        for name, dtype in (model.columns_to_types or {}).items()
    }
    
    audits = []
    if model.audits:
        for audit_name, audit_args in model.audits:
            audits.append((audit_name, audit_args or {}))

    if not model.dialect:
        raise ValueError(f"Model {model.name} does not have a SQL dialect configured.")

    query_obj = getattr(model, "query", None)
    query_sql = None
    if query_obj and hasattr(query_obj, "sql"):
        try:
            query_sql = query_obj.sql(dialect=model.dialect)
        except Exception:
            pass

    return ModelRepresentation(
        name=str(model.name),
        path=str(model._path),
        dialect=model.dialect,
        is_symbolic=bool(model.kind.is_symbolic),
        is_external=bool(model.kind.name == "EXTERNAL"),
        columns_to_types=columns_to_types,
        columns=columns,
        depends_on={str(dep) for dep in model.depends_on},
        description=model.description,
        owner=model.owner,
        grains=[str(g) for g in (model.grains or [])],
        audits=audits,
        materialized="view" if model.kind.is_view else "table",
        query=query_sql,
        expression=query_obj,
        tags=getattr(model, "tags", []) or [],
        meta=getattr(model, "meta", {}) or {},
        provider="sqlmesh",
    )



def wrap_core_rule(
    core_rule_cls, config: FitnessFunctionsConfig | None = None
) -> type[SqlMeshRule]:
    def check_model(self, model: SqlMeshModel) -> t.Optional[SqlMeshRuleViolation]:
        rep = map_sqlmesh_model(model)
        bound_config = getattr(self, "_ff_config", config)
        rule_instance = core_rule_cls(config=bound_config)
        violation = rule_instance.check_model(rep)
        if violation:
            return self.violation(violation.violation_msg)
        return None

    cls_name = core_rule_cls.__name__
    attrs = {
        "_ff_config": config,
        "check_model": check_model,
        "__doc__": core_rule_cls.__doc__,
    }
    return type(cls_name, (SqlMeshRule,), attrs)


_wrap_core_rule_for_sqlmesh = wrap_core_rule


_SQLMESH_PYTHON_DIRS: tuple[str, ...] = (
    c.MACROS,
    c.MODELS,
    c.MATERIALIZATIONS,
    c.SIGNALS,
    c.LINTER,
)


def assert_sqlmesh_safe_mode(roots: t.Sequence[Path]) -> None:
    """Block SQLMesh Python configs, models, macros, materializations, signals, and linters in safe mode."""
    if not is_safe_mode():
        return
    for root in roots:
        config_py = root / "config.py"
        if config_py.is_file():
            raise TffConfigError(
                f"Executing SQLMesh Python configuration '{config_py}' is disabled in --safe-mode.",
                path=config_py,
                hint=(
                    "Use declarative config.yaml/settings.yaml or re-run without "
                    "--safe-mode (set safe-mode: 'false' in GitHub Actions) for trusted repositories."
                ),
            )
        for subdir in _SQLMESH_PYTHON_DIRS:
            sub_path = root / subdir
            if not sub_path.is_dir():
                continue
            for py_file in sorted(sub_path.rglob("*.py")):
                if py_file.is_file():
                    raise TffConfigError(
                        f"Loading Python file '{py_file}' in SQLMesh '{subdir}/' is disabled in --safe-mode.",
                        path=py_file,
                        hint=(
                            f"Review local {subdir}/*.py files and re-run without --safe-mode "
                            "(or set safe-mode: 'false' in GitHub Actions) for trusted repositories."
                        ),
                    )


class FitnessLoader(SqlMeshLoader):
    """Load core fitness rules adapted for SQLMesh, plus optional project-local rules."""

    def __init__(self, context, path: Path, **loader_kwargs: t.Any) -> None:
        super().__init__(context, path)
        self._safe_mode = is_safe_mode(loader_kwargs.get("safe_mode"))
        config_path = loader_kwargs.get("fitness_functions_config", "fitness_functions.yaml")
        overrides = {
            key: value
            for key, value in loader_kwargs.items()
            if key != "fitness_functions_config"
        }
        ff_config = load_fitness_config(
            self.config_path,
            config_path=config_path,
            overrides=overrides or None,
            safe_mode=self._safe_mode,
        )
        self._ff_config = ff_config
        self._fitness_config = ff_config

    def _reject_python_files_in_safe_mode(self, subdir: str) -> None:
        if not is_safe_mode(getattr(self, "_safe_mode", None)):
            return
        for path in self._glob_paths(
            self.config_path / subdir,
            ignore_patterns=self.config.ignore_patterns,
            extension=".py",
        ):
            raise TffConfigError(
                f"Loading Python file '{path}' in SQLMesh '{subdir}/' is disabled in --safe-mode.",
                path=Path(path),
                hint=(
                    f"Review local {subdir}/*.py files and re-run without --safe-mode "
                    "(or set safe-mode: 'false' in GitHub Actions) for trusted repositories."
                ),
            )

    def _load_scripts(self) -> t.Tuple[t.Any, t.Any]:
        self._reject_python_files_in_safe_mode(c.MACROS)
        return super()._load_scripts()

    def _load_python_models(self, *args: t.Any, **kwargs: t.Any) -> t.Any:
        self._reject_python_files_in_safe_mode(c.MODELS)
        return super()._load_python_models(*args, **kwargs)

    def _load_materializations(self) -> None:
        self._reject_python_files_in_safe_mode(c.MATERIALIZATIONS)
        return super()._load_materializations()

    def _load_signals(self) -> t.Any:
        self._reject_python_files_in_safe_mode(c.SIGNALS)
        return super()._load_signals()

    def _load_linting_rules(self) -> RuleSet:
        user_rules: UniqueKeyDict[str, type[SqlMeshRule]] = UniqueKeyDict("rules")

        # Dynamically wrap all tff-core rules to be SQLMesh-compatible
        for core_rule_cls in CORE_RULES:
            wrapped = _wrap_core_rule_for_sqlmesh(core_rule_cls, config=self._ff_config)
            user_rules[wrapped.name] = wrapped

        for check_def in CheckRegistry.get_default().get_all_checks():
            if check_def.rule_cls is not None and check_def.rule_cls not in CORE_RULES:
                wrapped = _wrap_core_rule_for_sqlmesh(
                    check_def.rule_cls, config=self._ff_config
                )
                user_rules[wrapped.name] = wrapped

        self._reject_python_files_in_safe_mode(c.LINTER)

        for path in self._glob_paths(
            self.config_path / c.LINTER,
            ignore_patterns=self.config.ignore_patterns,
            extension=".py",
        ):
            if os.path.getsize(path):
                self._track_file(path)
                module = import_python_file(path, self.config_path)
                _rule_exclude: t.Set[t.Type[SqlMeshRule]] = {SqlMeshRule}  # type: ignore[type-abstract]
                module_rules = subclasses(module.__name__, SqlMeshRule, exclude=_rule_exclude)
                for user_rule in module_rules:
                    user_rules[user_rule.name] = user_rule

        return RuleSet(user_rules.values())
