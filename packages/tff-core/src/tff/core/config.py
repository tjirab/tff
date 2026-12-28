"""Pydantic models and loaders for fitness_functions.yaml."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Generator, Literal, Sequence

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    field_validator,
    model_validator,
)
from tff.core.exceptions import TffConfigError



Severity = Literal["error", "warning"]

DEFAULT_LAYER_ORDER: list[str] = ["staging", "intermediate", "core", "marts"]

SKIP_DIRS: frozenset[str] = frozenset(
    {".git", ".venv", ".tff_cache", "node_modules", "__pycache__", ".bruin"}
)

DEFAULT_LAYER_PREFIXES: dict[str, str] = {
    "stg_": "staging",
    "int_": "intermediate",
    "fct_": "marts",
    "dim_": "marts",
}


@dataclass(frozen=True)
class LayerPreset:
    """Built-in architectural layer convention preset for `tff init`."""

    name: str
    order: tuple[str, ...]
    skip_layers: tuple[str, ...]
    mart_layer: str
    prefixes: dict[str, str]
    description: str


LAYER_PRESETS: dict[str, LayerPreset] = {
    "default": LayerPreset(
        name="default",
        order=("staging", "intermediate", "core", "marts"),
        skip_layers=("sources",),
        mart_layer="marts",
        prefixes=dict(DEFAULT_LAYER_PREFIXES),
        description="Standard 4-tier warehouse convention (staging -> intermediate -> core -> marts)",
    ),
    "dbt-standard": LayerPreset(
        name="dbt-standard",
        order=("staging", "intermediate", "marts"),
        skip_layers=("sources",),
        mart_layer="marts",
        prefixes=dict(DEFAULT_LAYER_PREFIXES),
        description="Official dbt Labs 3-tier layout (staging -> intermediate -> marts)",
    ),
    "medallion": LayerPreset(
        name="medallion",
        order=("bronze", "silver", "gold"),
        skip_layers=("bronze",),
        mart_layer="gold",
        prefixes={
            "brz_": "bronze",
            "bronze_": "bronze",
            "slv_": "silver",
            "silver_": "silver",
            "gld_": "gold",
            "gold_": "gold",
        },
        description="Lakehouse medallion architecture (bronze -> silver -> gold)",
    ),
    "kimball": LayerPreset(
        name="kimball",
        order=("staging", "core", "marts"),
        skip_layers=("sources",),
        mart_layer="marts",
        prefixes={
            "stg_": "staging",
            "fct_": "marts",
            "dim_": "marts",
        },
        description="Kimball dimensional modeling layout (staging -> core -> marts)",
    ),
    "domain-driven": LayerPreset(
        name="domain-driven",
        order=("raw", "base", "domain", "reporting"),
        skip_layers=("raw",),
        mart_layer="reporting",
        prefixes={
            "raw_": "raw",
            "base_": "base",
            "dom_": "domain",
            "rpt_": "reporting",
        },
        description="Domain-oriented warehouse layout (raw -> base -> domain -> reporting)",
    ),
}


def render_starter_config(preset: str = "default") -> str:
    """Render an annotated fitness_functions.yaml template for the requested preset."""
    if preset not in LAYER_PRESETS:
        valid = ", ".join(LAYER_PRESETS.keys())
        raise TffConfigError(
            f"Unknown layer preset '{preset}'.",
            hint=f"Choose one of: {valid}",
            details={"preset": preset, "valid_presets": list(LAYER_PRESETS.keys())},
        )
    spec = LAYER_PRESETS[preset]
    order_lines = "\n".join(f"    - {layer}" for layer in spec.order)
    skip_layers_str = f"[{', '.join(spec.skip_layers)}]"
    prefixes_block = ""
    if spec.prefixes != DEFAULT_LAYER_PREFIXES:
        prefix_lines = "\n".join(f'    "{k}": {v}' for k, v in spec.prefixes.items())
        prefixes_block = f"\n  prefixes:\n{prefix_lines}"

    return _STARTER_CONFIG_TEMPLATE.format(
        order_lines=order_lines,
        prefixes_block=prefixes_block,
        skip_layers=skip_layers_str,
        mart_layer=spec.mart_layer,
    )


_PRESET_MODEL_EXTENSIONS: tuple[str, ...] = (
    ".asset.yml",
    ".asset.yaml",
    ".sql",
    ".sqlx",
    ".py",
    ".r",
)


def detect_layer_preset(project_root: Path) -> str:
    """Inspect model folders and filenames to suggest the closest built-in layer preset."""
    from tff.core.utils.paths import iter_pruned_walk

    dir_names: set[str] = set()
    stems: list[str] = []
    for base_name in ("models", "definitions", "assets"):
        for _root, dirs, files in iter_pruned_walk(
            project_root / base_name,
            project_root=project_root,
            extensions=_PRESET_MODEL_EXTENSIONS,
        ):
            for d in dirs:
                dir_names.add(d.lower())
            for file_path in files:
                lower = file_path.name.lower()
                if lower.endswith((".asset.yml", ".asset.yaml")):
                    stems.append(lower.rsplit(".asset.", 1)[0])
                else:
                    stems.append(Path(lower).stem)

    if dir_names & {"bronze", "silver", "gold"} or any(
        s.startswith(("brz_", "bronze_", "slv_", "silver_", "gld_", "gold_")) for s in stems
    ):
        return "medallion"
    if dir_names & {"base", "domain", "reporting"} or (
        "raw" in dir_names and not (dir_names & {"staging", "intermediate", "marts"})
    ):
        return "domain-driven"
    if "core" in dir_names and "intermediate" not in dir_names and (
        "staging" in dir_names or "marts" in dir_names
    ):
        return "kimball"
    if (
        ("staging" in dir_names or "intermediate" in dir_names or "marts" in dir_names)
        and "core" not in dir_names
    ) or (
        not (dir_names & {"core", "bronze", "silver", "gold"})
        and any(s.startswith(("stg_", "int_", "fct_", "dim_")) for s in stems)
    ):
        return "dbt-standard"
    return "default"


MISSING_CONFIG_NOTICE: str = (
    "Notice: No fitness_functions.yaml found. Running with default layer conventions (staging -> intermediate -> core -> marts).\n"
    "Run 'tff init' to generate a project configuration file."
)

_STARTER_CONFIG_TEMPLATE: str = """# =============================================================================
# Transformation Fitness Functions (tff) Configuration
# Documentation: https://github.com/tjirab/tff
# =============================================================================

# Pipeline engine provider (optional: auto, dbt, sqlmesh, dataform, bruin)
# provider: dbt

# Parallelism and caching options (optional)
# workers: 4          # Number of worker processes (default: auto, capped at CPU count)
# cache_ast: true     # Enable persistent AST caching in .tff_cache/ (default: true)
# cache_dir: ".tff_cache" # Persistent AST cache directory (default: ".tff_cache")

# Define the architectural layer hierarchy (upstream -> downstream).
# Models in an upstream layer cannot depend on models in a downstream layer.
layers:
  order:
{order_lines}{prefixes_block}

# Project-level architectural and DAG checks
# Every check supports `severity: error` or `severity: warning` (optional).
checks:
  # Enforce unidirectional dependencies between layers and domain boundaries in marts
  layer_integrity:
    enabled: true

  # Flag models with excessive fan-in (dependents) or fan-out (dependencies)
  dependency_graph:
    enabled: true
    fan_out_warn: 15
    fan_out_fail: 25
    fan_in_warn: 10

  # Warn on excessively deep chains of views / non-table materializations
  materialization_depth:
    enabled: true
    max_depth_warn: 3
    max_depth_fail: 5

  # Detect identical or duplicate CTEs across models
  duplicate_ctes:
    enabled: true
    severity: warning
    min_ast_nodes: 12

  # Detect repeated hardcoded literals and magic values across models
  connascence_of_value:
    enabled: true
    severity: warning
    min_occurrences: 2
    min_length: 0
    ignored_values: ["0", "1", ""]
    ignored_punctuation: ["|", " ", "-", "_", "/", ":"]

  # Validate type parity for joined columns to prevent Connascence of Type (CoT)
  join_type_parity:
    enabled: true
    severity: error

  # Enforce custom layer/domain dependency exclusions and allowed exceptions
  custom_exclusions:
    enabled: true
    exclusions: []
    allowed_exceptions: []

  # Enforce column parity and dimension parity contracts across model groups
  schema_contracts:
    enabled: true
    column_parity_groups: []
    dimension_parity_groups: []

# Model-level SQL rules
# Every rule supports `severity: error` or `severity: warning` (optional).
rules:
  # Prohibit 'SELECT *' to avoid silent breakage from upstream schema drift
  ban_select_star:
    enabled: true
    skip_layers: {skip_layers}

  # Prohibit inline subqueries; enforce CTEs or upstream models
  no_subqueries:
    enabled: false
    skip_layers: {skip_layers}

  # Require explicit column names instead of positional references in GROUP BY
  no_positional_group_by:
    enabled: true
    skip_layers: {skip_layers}

  # Require explicit column names instead of positional references in ORDER BY
  no_positional_order_by:
    enabled: true
    skip_layers: {skip_layers}

  # Require explicit column names instead of positional references (e.g. GROUP BY 1, 2)
  no_positional_group_by_or_order_by:
    enabled: true
    skip_layers: {skip_layers}

  # Prevent hardcoded environment prefixes/databases (e.g. prod, dev, uat)
  environment_agnostic_references:
    enabled: true
    banned_environments: [prod, dev, staging, uat, qa]

  # Enforce model documentation and metadata requirements
  metadata:
    enabled: true
    owner: true
    model_description: true
    column_description: false
    grain: true
    not_null: true
    unique_values: true
    # table:
    #   priority: true
    # column:
    #   tag:
    #     allowed_values: [pii, not_pii]

  # Monitor SQL complexity (cyclomatic decision points, join count, line count)
  sql_complexity:
    enabled: true
    thresholds:
      decision_points: [15, 25]
      cte_count: [8, 12]
      join_count: [8, 12]
      line_count: [250, 400]

  # Require SQL model filename to match model name
  filename_equals_modelname:
    enabled: true

  # Mart model naming convention (e.g. prefix with subdirectory)
  mart_naming:
    enabled: true
    layer_name: {mart_layer}
    rule: prefix_with_subdirectory

  # Enforce standardized column naming conventions and replacements
  column_names:
    enabled: true
    replacements: {{}}

  # Enforce expected data types for columns matching specific naming patterns
  column_types:
    enabled: true
    rules: []

  # Require standardized classification macros for specific columns
  classification_macros:
    enabled: true
    skip_layers: {skip_layers}

# External plugins and custom rules (paths to Python files or installed packages)
# plugins:
#   - "rules/custom_company_rules.py"


# Health scoring configuration (weights and penalties)
# health:
#   weights:
#     layer_integrity: 3.0
#     schema_contracts: 2.0
#     column_names: 0.5
#   penalties:
#     error: 1.0
#     warning: 0.5
#     project_error: 100.0
#     project_warning: 50.0
"""

STARTER_CONFIG_YAML: str = render_starter_config("default")


class LayersConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order: list[str] = Field(default_factory=lambda: list(DEFAULT_LAYER_ORDER))
    prefixes: dict[str, str] = Field(
        default_factory=lambda: dict(DEFAULT_LAYER_PREFIXES)
    )


class CheckEnabled(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    severity: Severity | None = None

    @field_validator("severity", mode="before")
    @classmethod
    def _validate_severity(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.lower()
        return v


class LayerFilterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    severity: Severity | None = None
    skip_layers: list[str] = Field(default_factory=list)
    only_layers: list[str] | None = None

    @field_validator("severity", mode="before")
    @classmethod
    def _validate_severity(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.lower()
        return v

    def should_run(self, layer: str | None) -> bool:
        if not self.enabled:
            return False
        if layer is None:
            return True
        if self.only_layers is not None:
            return layer in self.only_layers
        return layer not in self.skip_layers


class DependencyGraphCheckConfig(LayerFilterConfig):
    fan_out_warn: int = 15
    fan_out_fail: int = 25
    fan_in_warn: int = 10


class MaterializationDepthCheckConfig(LayerFilterConfig):
    max_depth_warn: int = 3
    max_depth_fail: int = 5


class DuplicateCtesCheckConfig(LayerFilterConfig):
    severity: Severity | None = "warning"
    min_ast_nodes: int = 12
    ignore_macros: bool = True


class ConnascenceOfValueCheckConfig(LayerFilterConfig):
    severity: Severity | None = "warning"
    min_occurrences: int = 2
    min_length: int = Field(default=0, ge=0)
    min_string_length: int | None = Field(default=None, ge=0)
    ignored_values: list[str] = Field(default_factory=lambda: ["0", "1", ""])
    ignored_punctuation: list[str] = Field(
        default_factory=lambda: ["|", " ", "-", "_", "/", ":"]
    )

    @model_validator(mode="after")
    def resolve_min_length(self) -> ConnascenceOfValueCheckConfig:
        if self.min_string_length is not None and self.min_length == 0:
            self.min_length = self.min_string_length
        return self


class JoinTypeParityCheckConfig(LayerFilterConfig):
    severity: Severity | None = "error"
    equivalent_types: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "text": ["text", "varchar", "string", "char", "nvarchar", "bpchar", "nchar"],
            "integer": [
                "int",
                "integer",
                "bigint",
                "smallint",
                "tinyint",
                "int2",
                "int4",
                "int8",
                "int16",
                "int32",
                "int64",
                "uint",
                "ubigint",
                "usmallint",
                "utinyint",
            ],
            "numeric": ["decimal", "numeric", "number", "fixed", "bignumeric", "bigdecimal"],
            "float": [
                "float",
                "double",
                "real",
                "float4",
                "float8",
                "double precision",
                "float64",
                "float32",
            ],
            "timestamp": [
                "timestamp",
                "timestamptz",
                "timestamp_ntz",
                "timestamp_ltz",
                "timestamp_tz",
                "datetime",
                "date",
            ],
            "boolean": ["boolean", "bool"],
        }
    )


class CustomExclusionRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_layer: str | None = None
    source_domain: str | None = None
    source_tag: str | None = None
    source_tags: list[str] | None = None
    source_meta: dict[str, Any] | None = None
    target_layer: str | None = None
    target_domain: str | None = None
    target_tag: str | None = None
    target_tags: list[str] | None = None
    target_meta: dict[str, Any] | None = None


class AllowedExceptionRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    dependency: str


class CustomExclusionsCheckConfig(LayerFilterConfig):
    exclusions: list[CustomExclusionRule] = Field(default_factory=list)
    allowed_exceptions: list[AllowedExceptionRule] = Field(default_factory=list)


class ColumnParityMember(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str
    substitutions: dict[str, str] = Field(default_factory=dict)

    @field_validator("file", mode="before")
    @classmethod
    def validate_file(cls, v: Any) -> str:
        return str(v)


class ColumnParityGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    models_dir: str = ""
    reference: str
    members: list[ColumnParityMember] = Field(default_factory=list)
    exclude_columns: list[str] = Field(default_factory=list)
    reference_substitutions: dict[str, str] = Field(default_factory=dict)

    @field_validator("members", mode="before")
    @classmethod
    def validate_members(cls, v: Any) -> Any:
        if isinstance(v, list):
            result = []
            for item in v:
                if isinstance(item, str):
                    result.append({"file": item})
                else:
                    result.append(item)
            return result
        return v


class DimensionParityTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str
    exclude_columns: list[str] = Field(default_factory=list)


class DimensionParityGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    models_dir: str = ""
    left: DimensionParityTarget
    right: DimensionParityTarget

    @field_validator("left", "right", mode="before")
    @classmethod
    def validate_target(cls, v: Any) -> Any:
        if isinstance(v, str):
            return {"file": v}
        return v


class ContractGroupsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column_parity_groups: list[ColumnParityGroup] = Field(default_factory=list)
    dimension_parity_groups: list[DimensionParityGroup] = Field(default_factory=list)


class SchemaContractsCheckConfig(LayerFilterConfig):
    column_parity_groups: list[ColumnParityGroup] = Field(default_factory=list)
    dimension_parity_groups: list[DimensionParityGroup] = Field(default_factory=list)


class ChecksConfig(BaseModel):
    model_config = ConfigDict(extra="allow")
    layer_integrity: CheckEnabled = Field(default_factory=CheckEnabled)

    custom_exclusions: CustomExclusionsCheckConfig = Field(
        default_factory=CustomExclusionsCheckConfig
    )
    schema_contracts: SchemaContractsCheckConfig = Field(
        default_factory=SchemaContractsCheckConfig
    )
    dependency_graph: DependencyGraphCheckConfig = Field(
        default_factory=DependencyGraphCheckConfig
    )
    materialization_depth: MaterializationDepthCheckConfig = Field(
        default_factory=MaterializationDepthCheckConfig
    )
    duplicate_ctes: DuplicateCtesCheckConfig = Field(
        default_factory=DuplicateCtesCheckConfig
    )
    connascence_of_value: ConnascenceOfValueCheckConfig = Field(
        default_factory=ConnascenceOfValueCheckConfig
    )
    join_type_parity: JoinTypeParityCheckConfig = Field(
        default_factory=JoinTypeParityCheckConfig
    )

    @model_validator(mode="before")
    @classmethod
    def _validate_check_entries(cls, data: Any) -> Any:
        if isinstance(data, dict):
            known = set(cls.model_fields.keys())
            for k, v in data.items():
                if k not in known:
                    if not isinstance(v, (dict, bool)):
                        raise TffConfigError(
                            f"Invalid configuration for check '{k}': expected a dictionary of options or boolean, got {type(v).__name__}",
                            hint=f"Configure check '{k}' with a dictionary of options or a boolean.",
                            details={"check": k, "provided_type": type(v).__name__},
                        )
                    if isinstance(v, dict) and "severity" in v and v["severity"] is not None:
                        sev = v["severity"]
                        sev_norm = sev.lower() if isinstance(sev, str) else sev
                        if sev_norm not in ("error", "warning"):
                            raise TffConfigError(
                                f"Invalid severity '{sev}' for check '{k}': expected 'error' or 'warning'",
                                hint=f"Set 'severity' for check '{k}' to either 'error' or 'warning'.",
                                details={"check": k, "severity": sev},
                            )
                        v["severity"] = sev_norm
        return data


class ClassificationMacrosRuleConfig(LayerFilterConfig):
    skip_layers: list[str] = Field(default_factory=lambda: ["sources"])
    columns: dict[str, str] = Field(
        default_factory=lambda: {
            "product_type": r"@product_type\b|@PRODUCT_TYPE\b",
            "billing_segment": r"@BILLING_SEGMENT\b|@billing_segment\b",
            "industry": r"@INDUSTRY\b|@industry\b",
        }
    )


DEFAULT_SQL_COMPLEXITY_THRESHOLDS: dict[str, list[int]] = {
    "decision_points": [15, 25],
    "cte_count": [8, 12],
    "join_count": [8, 12],
    "line_count": [250, 400],
}


class SqlComplexityRuleConfig(LayerFilterConfig):
    thresholds: dict[str, list[int]] = Field(
        default_factory=lambda: dict(DEFAULT_SQL_COMPLEXITY_THRESHOLDS)
    )

    @field_validator("thresholds", mode="before")
    @classmethod
    def validate_thresholds(cls, v: Any) -> Any:
        if not isinstance(v, dict):
            raise TffConfigError(
                f"Expected dictionary for thresholds in 'rules.sql_complexity', got {type(v).__name__}",
                hint="Configure thresholds as a dictionary mapping metrics (e.g. 'decision_points', 'line_count') to [warn, fail] pairs.",
                details={"rule": "sql_complexity", "field": "thresholds", "provided_type": type(v).__name__},
            )
        result = dict(DEFAULT_SQL_COMPLEXITY_THRESHOLDS)
        for metric, val in v.items():
            if (
                val is None
                or val is False
                or (
                    isinstance(val, (list, tuple))
                    and len(val) == 2
                    and val[0] is None
                    and val[1] is None
                )
            ):
                result.pop(metric, None)
                continue
            if not isinstance(val, (list, tuple)) or len(val) != 2:
                raise TffConfigError(
                    f"Threshold for metric '{metric}' in 'rules.sql_complexity' must be a pair [warn, fail], got {val}",
                    hint="Provide a list of two non-negative integers [warn, fail] where warn <= fail, or null to disable.",
                    details={"rule": "sql_complexity", "metric": metric, "threshold": val},
                )
            warn, fail = val
            if isinstance(warn, bool) or isinstance(fail, bool) or not isinstance(warn, int) or not isinstance(fail, int):
                raise TffConfigError(
                    f"Threshold values for metric '{metric}' in 'rules.sql_complexity' must be integers, got {val}",
                    hint="Provide integer values for warn and fail thresholds.",
                    details={"rule": "sql_complexity", "metric": metric, "threshold": val},
                )
            if warn < 0 or fail < 0:
                raise TffConfigError(
                    f"Threshold values for metric '{metric}' in 'rules.sql_complexity' must be non-negative, got {val}",
                    hint="Provide non-negative integer values for warn and fail thresholds.",
                    details={"rule": "sql_complexity", "metric": metric, "threshold": val},
                )
            if warn > fail:
                raise TffConfigError(
                    f"Warn threshold ({warn}) cannot be greater than fail threshold ({fail}) for metric '{metric}' in 'rules.sql_complexity'",
                    hint="Ensure the warning threshold is less than or equal to the fail threshold: [warn, fail].",
                    details={"rule": "sql_complexity", "metric": metric, "warn": warn, "fail": fail},
                )
            result[metric] = list(val)
        return result

    @model_validator(mode="before")
    @classmethod
    def reject_warn_only(cls, data: Any) -> Any:
        if isinstance(data, dict) and "warn_only" in data:
            raise TffConfigError(
                "'rules.sql_complexity.warn_only' is deprecated and no longer supported. "
                "To emit warnings only, configure 'severity: warning' under 'rules.sql_complexity'. "
                "To configure strict thresholds, define [warn, fail] values in 'thresholds'.",
                hint="Configure 'severity: warning' under 'rules.sql_complexity' or define [warn, fail] values in 'thresholds'.",
                details={"rule": "sql_complexity", "field": "warn_only"},
            )
        return data

    @property
    def warn_only(self) -> None:
        raise AttributeError(
            "'rules.sql_complexity.warn_only' is deprecated and no longer supported. "
            "To emit warnings only, configure 'severity: warning' under 'rules.sql_complexity'. "
            "To configure strict thresholds, define [warn, fail] values in 'thresholds'."
        )

    @warn_only.setter
    def warn_only(self, value: Any) -> None:
        raise TffConfigError(
            "'rules.sql_complexity.warn_only' is deprecated and no longer supported. "
            "To emit warnings only, configure 'severity: warning' under 'rules.sql_complexity'. "
            "To configure strict thresholds, define [warn, fail] values in 'thresholds'.",
            hint="Configure 'severity: warning' under 'rules.sql_complexity' or define [warn, fail] values in 'thresholds'.",
            details={"rule": "sql_complexity", "field": "warn_only"},
        )


class MartNamingRuleConfig(LayerFilterConfig):
    layer_name: str = "marts"
    rule: str = "prefix_with_subdirectory"


class ColumnNamesRuleConfig(LayerFilterConfig):
    replacements: dict[str, str] = Field(default_factory=dict)


class ColumnTypeRuleEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    pattern: str
    data_type: str


class ColumnTypesRuleConfig(LayerFilterConfig):
    rules: list[ColumnTypeRuleEntry] = Field(default_factory=list)
    equivalent_types: dict[str, list[str]] = Field(
        default_factory=lambda: {"text": ["text", "varchar"]}
    )


class MetadataAttributeRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    required: bool = True
    allowed_values: list[Any] | None = None
    pattern: str | None = None
    column_pattern: str | None = None
    skip_columns: list[str] = Field(default_factory=list)
    description: str | None = None


def _normalize_metadata_attributes(raw: Any) -> dict[str, MetadataAttributeRequirement]:
    if raw is None:
        return {}
    if isinstance(raw, list):
        result: dict[str, MetadataAttributeRequirement] = {}
        for item in raw:
            if isinstance(item, dict):
                attr_name = item.get("name") or item.get("attribute")
                if not attr_name:
                    raise TffConfigError(
                        "Metadata requirement entry in list must specify 'name' or 'attribute'.",
                        hint="Specify 'name: <attribute_name>' for each metadata requirement.",
                        details={"item": item},
                    )
                opts = {k: v for k, v in item.items() if k not in ("name", "attribute")}
                if "value" in opts and "allowed_values" not in opts:
                    val = opts.pop("value")
                    if isinstance(val, (list, tuple)):
                        opts["allowed_values"] = list(val)
                    elif isinstance(val, bool):
                        opts["required"] = val
                    elif isinstance(val, (str, int, float)):
                        opts["allowed_values"] = [val]
                result[str(attr_name)] = MetadataAttributeRequirement.model_validate(opts)
            elif isinstance(item, str):
                result[item] = MetadataAttributeRequirement(required=True)
            else:
                raise TffConfigError(
                    f"Invalid metadata requirement item: expected dict or str, got {type(item).__name__}",
                    hint="Provide a list of metadata attribute names or objects.",
                    details={"item": item},
                )
        return result
    if isinstance(raw, dict):
        result = {}
        for key, val in raw.items():
            if isinstance(val, bool):
                if val:
                    result[key] = MetadataAttributeRequirement(required=True)
            elif isinstance(val, (list, tuple)):
                result[key] = MetadataAttributeRequirement(
                    required=True, allowed_values=list(val)
                )
            elif isinstance(val, (str, int, float)):
                result[key] = MetadataAttributeRequirement(
                    required=True, allowed_values=[val]
                )
            elif isinstance(val, dict):
                result[key] = MetadataAttributeRequirement.model_validate(val)
            elif isinstance(val, MetadataAttributeRequirement):
                result[key] = val
            else:
                raise TffConfigError(
                    f"Invalid configuration for metadata attribute '{key}': unexpected type {type(val).__name__}",
                    hint="Configure attribute with boolean, list of allowed values, or a dictionary of options.",
                    details={"attribute": key, "value": val},
                )
        return result
    raise TffConfigError(
        f"Expected dictionary or list for metadata requirements, got {type(raw).__name__}",
        hint="Define metadata requirements as a key-value mapping.",
        details={"provided_type": type(raw).__name__},
    )


class MetadataRuleConfig(LayerFilterConfig):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    owner: bool | CheckEnabled = True
    model_description: bool | CheckEnabled = True
    column_description: bool | CheckEnabled = False
    grain: bool | CheckEnabled = True
    not_null: bool | CheckEnabled = True
    unique_values: bool | CheckEnabled = True
    table: dict[str, MetadataAttributeRequirement] = Field(default_factory=dict)
    column: dict[str, MetadataAttributeRequirement] = Field(default_factory=dict)

    @property
    def description(self) -> bool | CheckEnabled:
        return self.model_description

    @description.setter
    def description(self, value: bool | CheckEnabled) -> None:
        self.model_description = value

    def is_field_enabled(self, field: str) -> bool:
        val = getattr(self, field)
        if isinstance(val, CheckEnabled):
            return bool(val.enabled)
        return bool(val)

    def get_field_severity(self, field: str) -> Severity | None:
        val = getattr(self, field)
        if isinstance(val, CheckEnabled) and val.severity is not None:
            return val.severity
        return self.severity

    @model_validator(mode="before")
    @classmethod
    def _normalize_metadata_config(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        d = dict(data)

        if "tables" in d:
            tables_val = d.pop("tables")
            if "table" not in d:
                d["table"] = tables_val
            elif isinstance(d["table"], dict) and isinstance(tables_val, dict):
                d["table"] = {**tables_val, **d["table"]}

        if "columns" in d:
            cols_val = d.pop("columns")
            if "column" not in d:
                d["column"] = cols_val
            elif isinstance(d["column"], dict) and isinstance(cols_val, dict):
                d["column"] = {**cols_val, **d["column"]}

        if "description" in d:
            desc_val = d.pop("description")
            if "model_description" not in d:
                d["model_description"] = desc_val

        known_keys = {
            "enabled",
            "severity",
            "skip_layers",
            "only_layers",
            "owner",
            "model_description",
            "column_description",
            "grain",
            "not_null",
            "unique_values",
            "table",
            "column",
        }

        extra_keys = [k for k in d if k not in known_keys]
        if extra_keys:
            current_table = d.get("table", {})
            if isinstance(current_table, dict):
                current_table = dict(current_table)
                for k in extra_keys:
                    current_table[k] = d.pop(k)
                d["table"] = current_table
            elif isinstance(current_table, list):
                current_table = list(current_table)
                for k in extra_keys:
                    current_table.append({"name": k, "value": d.pop(k)})
                d["table"] = current_table

        return d

    @field_validator("table", "column", mode="before")
    @classmethod
    def _validate_attributes(cls, v: Any) -> dict[str, MetadataAttributeRequirement]:
        return _normalize_metadata_attributes(v)

    @field_validator("grain", mode="before")
    @classmethod
    def validate_model_grain(cls, v: Any) -> bool | CheckEnabled:
        if isinstance(v, (bool, CheckEnabled)):
            return v
        if isinstance(v, dict):
            return CheckEnabled.model_validate(v)
        if isinstance(v, str) and v.lower() in ("true", "false", "1", "0"):
            return v.lower() in ("true", "1")
        raise TffConfigError(
            f"Invalid configuration for 'rules.metadata.grain': expected boolean or mapping, got {type(v).__name__}",
            hint="Set 'grain: true' or 'grain: false' under 'rules.metadata'.",
            details={"rule": "metadata", "field": "grain", "value": v, "provided_type": type(v).__name__},
        )


class FilenameEqualsModelnameRuleConfig(LayerFilterConfig):
    pass


class BanSelectStarRuleConfig(LayerFilterConfig):
    skip_layers: list[str] = Field(default_factory=lambda: ["sources"])


class NoSubqueriesRuleConfig(LayerFilterConfig):
    enabled: bool = False
    skip_layers: list[str] = Field(default_factory=lambda: ["sources"])


class NoPositionalGroupByRuleConfig(LayerFilterConfig):
    skip_layers: list[str] = Field(default_factory=lambda: ["sources"])


class NoPositionalOrderByRuleConfig(LayerFilterConfig):
    skip_layers: list[str] = Field(default_factory=lambda: ["sources"])


class NoPositionalGroupByOrOrderByRuleConfig(LayerFilterConfig):
    skip_layers: list[str] = Field(default_factory=lambda: ["sources"])
    group_by: bool = True
    order_by: bool = True


class EnvironmentAgnosticReferencesRuleConfig(LayerFilterConfig):
    banned_environments: list[str] = Field(
        default_factory=lambda: ["prod", "dev", "staging", "uat", "qa"]
    )


class RulesConfig(BaseModel):
    model_config = ConfigDict(extra="allow")
    classification_macros: ClassificationMacrosRuleConfig = Field(
        default_factory=ClassificationMacrosRuleConfig
    )
    sql_complexity: SqlComplexityRuleConfig = Field(
        default_factory=SqlComplexityRuleConfig
    )
    mart_naming: MartNamingRuleConfig = Field(default_factory=MartNamingRuleConfig)
    column_names: ColumnNamesRuleConfig = Field(default_factory=ColumnNamesRuleConfig)
    column_types: ColumnTypesRuleConfig = Field(default_factory=ColumnTypesRuleConfig)
    metadata: MetadataRuleConfig = Field(default_factory=MetadataRuleConfig)
    filename_equals_modelname: FilenameEqualsModelnameRuleConfig = Field(
        default_factory=FilenameEqualsModelnameRuleConfig
    )
    ban_select_star: BanSelectStarRuleConfig = Field(
        default_factory=BanSelectStarRuleConfig
    )
    no_subqueries: NoSubqueriesRuleConfig = Field(
        default_factory=NoSubqueriesRuleConfig
    )
    no_positional_group_by: NoPositionalGroupByRuleConfig = Field(
        default_factory=NoPositionalGroupByRuleConfig
    )
    no_positional_order_by: NoPositionalOrderByRuleConfig = Field(
        default_factory=NoPositionalOrderByRuleConfig
    )
    no_positional_group_by_or_order_by: NoPositionalGroupByOrOrderByRuleConfig = Field(
        default_factory=NoPositionalGroupByOrOrderByRuleConfig
    )
    environment_agnostic_references: EnvironmentAgnosticReferencesRuleConfig = Field(
        default_factory=EnvironmentAgnosticReferencesRuleConfig
    )

    @model_validator(mode="before")
    @classmethod
    def _validate_rule_entries(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Normalize boolean rule entries
            for k in list(data.keys()):
                if isinstance(data[k], bool):
                    data[k] = {"enabled": data[k]}

            # Synchronize positional group by and order by settings
            if "no_positional_group_by_or_order_by" in data:
                parent = data["no_positional_group_by_or_order_by"]
                if isinstance(parent, dict):
                    p_enabled = parent.get("enabled", True)
                    p_group = parent.get("group_by", True)
                    p_order = parent.get("order_by", True)
                    p_skip = parent.get("skip_layers")
                    p_only = parent.get("only_layers")
                    p_sev = parent.get("severity")

                    if "no_positional_group_by" not in data:
                        grp_dict: dict[str, Any] = {"enabled": bool(p_enabled and p_group)}
                        if p_skip is not None:
                            grp_dict["skip_layers"] = p_skip
                        if p_only is not None:
                            grp_dict["only_layers"] = p_only
                        if p_sev is not None:
                            grp_dict["severity"] = p_sev
                        data["no_positional_group_by"] = grp_dict

                    if "no_positional_order_by" not in data:
                        ord_dict: dict[str, Any] = {"enabled": bool(p_enabled and p_order)}
                        if p_skip is not None:
                            ord_dict["skip_layers"] = p_skip
                        if p_only is not None:
                            ord_dict["only_layers"] = p_only
                        if p_sev is not None:
                            ord_dict["severity"] = p_sev
                        data["no_positional_order_by"] = ord_dict
            elif "no_positional_group_by" in data or "no_positional_order_by" in data:
                p_dict: dict[str, Any] = {}
                if "no_positional_group_by" in data:
                    g_val = data["no_positional_group_by"]
                    if isinstance(g_val, dict) and "enabled" in g_val:
                        p_dict["group_by"] = bool(g_val["enabled"])
                if "no_positional_order_by" in data:
                    o_val = data["no_positional_order_by"]
                    if isinstance(o_val, dict) and "enabled" in o_val:
                        p_dict["order_by"] = bool(o_val["enabled"])
                if p_dict:
                    data["no_positional_group_by_or_order_by"] = p_dict

            known = set(cls.model_fields.keys())
            for k, v in data.items():
                if k not in known:
                    if not isinstance(v, (dict, bool)):
                        raise TffConfigError(
                            f"Invalid configuration for rule '{k}': expected a dictionary of options or boolean, got {type(v).__name__}",
                            hint=f"Configure rule '{k}' with a dictionary of options or a boolean.",
                            details={"rule": k, "provided_type": type(v).__name__},
                        )
                    if isinstance(v, dict) and "severity" in v and v["severity"] is not None:
                        sev = v["severity"]
                        sev_norm = sev.lower() if isinstance(sev, str) else sev
                        if sev_norm not in ("error", "warning"):
                            raise TffConfigError(
                                f"Invalid severity '{sev}' for rule '{k}': expected 'error' or 'warning'",
                                hint=f"Set 'severity' for rule '{k}' to either 'error' or 'warning'.",
                                details={"rule": k, "severity": sev},
                            )
                        v["severity"] = sev_norm
        return data


class HealthCheckPenaltyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    error: float | None = Field(default=None, ge=0.0)
    warning: float | None = Field(default=None, ge=0.0)


class HealthPenaltiesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    error: float = Field(default=1.0, ge=0.0)
    warning: float = Field(default=0.5, ge=0.0)
    project_error: float = Field(default=100.0, ge=0.0)
    project_warning: float = Field(default=50.0, ge=0.0)
    checks: dict[str, HealthCheckPenaltyConfig] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize_penalties(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "model" in data and isinstance(data["model"], dict):
                model_data = data.pop("model")
                if "error" in model_data and "error" not in data:
                    data["error"] = model_data["error"]
                if "warning" in model_data and "warning" not in data:
                    data["warning"] = model_data["warning"]
            if "project" in data and isinstance(data["project"], dict):
                proj_data = data.pop("project")
                if "error" in proj_data and "project_error" not in data:
                    data["project_error"] = proj_data["error"]
                if "warning" in proj_data and "project_warning" not in data:
                    data["project_warning"] = proj_data["warning"]
        return data

    def get_project_error_penalty(self) -> float:
        val = self.project_error
        if 0.0 < val <= 1.0:
            return val * 100.0
        return val

    def get_project_warning_penalty(self) -> float:
        val = self.project_warning
        if 0.0 < val <= 1.0:
            return val * 100.0
        return val

    def get_check_error_penalty(self, check: str, is_project_level: bool) -> float:
        norm = check.lower().replace("-", "").replace("_", "").replace(" ", "")
        for k, v in self.checks.items():
            if (
                k.lower().replace("-", "").replace("_", "").replace(" ", "") == norm
                and v.error is not None
            ):
                val = v.error
                if is_project_level and 0.0 < val <= 1.0:
                    return val * 100.0
                return val
        if is_project_level:
            return self.get_project_error_penalty()
        return self.error

    def get_check_warning_penalty(self, check: str, is_project_level: bool) -> float:
        norm = check.lower().replace("-", "").replace("_", "").replace(" ", "")
        for k, v in self.checks.items():
            if (
                k.lower().replace("-", "").replace("_", "").replace(" ", "") == norm
                and v.warning is not None
            ):
                val = v.warning
                if is_project_level and 0.0 < val <= 1.0:
                    return val * 100.0
                return val
        if is_project_level:
            return self.get_project_warning_penalty()
        return self.warning


class HealthConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weights: dict[str, float] = Field(default_factory=dict)
    category_weights: dict[str, float] = Field(default_factory=dict)
    penalties: HealthPenaltiesConfig = Field(default_factory=HealthPenaltiesConfig)

    @field_validator("weights", "category_weights", mode="before")
    @classmethod
    def _validate_weights(cls, v: Any) -> Any:
        if v is None:
            return {}
        if isinstance(v, dict):
            validated: dict[str, float] = {}
            for k, val in v.items():
                flt_val = float(val)
                if flt_val < 0.0:
                    raise TffConfigError(
                        f"Weight for '{k}' must be non-negative, got {flt_val}",
                        hint=f"Set weight for '{k}' to a non-negative number under 'health'.",
                        details={"key": k, "weight": flt_val},
                    )
                validated[str(k)] = flt_val
            return validated
        return v


class FitnessFunctionsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    _project_root: Path = PrivateAttr(default_factory=Path.cwd)
    _config_file_found: bool = PrivateAttr(default=True)
    version: int | str | None = None
    project_name: str | None = None
    contract_groups_path: str = "linter_contract_groups.json"
    exclusions_path: str = "linter_exclusions.json"
    plugins: list[str] = Field(default_factory=list)
    provider: str | None = None
    layers: LayersConfig = Field(default_factory=LayersConfig)
    checks: ChecksConfig = Field(default_factory=ChecksConfig)
    rules: RulesConfig = Field(default_factory=RulesConfig)
    health: HealthConfig = Field(default_factory=HealthConfig)
    contract_groups: ContractGroupsConfig | None = None
    exclusions: list[CustomExclusionRule] | None = None
    allowed_exceptions: list[AllowedExceptionRule] | None = None
    workers: int | None = None
    chunk_size: int | None = None
    cache_ast: bool = True
    cache_dir: str = ".tff_cache"

    @field_validator("provider", mode="before")
    @classmethod
    def _validate_provider(cls, v: Any) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise TffConfigError(
                f"Expected string for provider, got {type(v).__name__}",
                hint="Specify provider as a string, e.g. 'dbt', 'sqlmesh', 'dataform', 'bruin', or 'auto'.",
                details={"field": "provider", "provided_type": type(v).__name__},
            )
        val = v.strip().lower()
        if not val or val == "auto":
            return None
        return val

    @field_validator("workers", mode="before")
    @classmethod
    def _validate_workers(cls, v: Any) -> int | None:
        if v is None:
            return None
        val = int(v)
        if val < 1:
            raise TffConfigError(
                f"workers must be at least 1, got {val}",
                hint="Set workers to an integer >= 1 in fitness_functions.yaml or CLI flag.",
                details={"field": "workers", "workers": val, "min_workers": 1},
            )
        return val

    @field_validator("chunk_size", mode="before")
    @classmethod
    def _validate_chunk_size(cls, v: Any) -> int | None:
        if v is None:
            return None
        val = int(v)
        if val < 1:
            raise TffConfigError(
                f"chunk_size must be at least 1, got {val}",
                hint="Set chunk_size to an integer >= 1 in fitness_functions.yaml or CLI flag.",
                details={"field": "chunk_size", "chunk_size": val, "min_chunk_size": 1},
            )
        return val

    @field_validator("plugins", mode="before")
    @classmethod
    def _validate_plugins(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            return [v]
        if isinstance(v, (list, tuple)):
            return [str(item) for item in v]
        raise TffConfigError(
            f"Expected list of strings for plugins, got {type(v).__name__}",
            hint="Configure plugins as a list of file paths or module names under 'plugins'.",
            details={"field": "plugins", "provided_type": type(v).__name__},
        )

    @property
    def config_file_found(self) -> bool:
        return self._config_file_found


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


_SAFE_MODE_PIN: ContextVar[bool | None] = ContextVar("_SAFE_MODE_PIN", default=None)


def is_safe_mode(safe_mode: bool | None = None) -> bool:
    """Return True when untrusted Python/CLI execution is disabled via safe_mode, pin, or TFF_SAFE_MODE."""
    if safe_mode is not None:
        return bool(safe_mode)
    pinned = _SAFE_MODE_PIN.get()
    if pinned is not None:
        return pinned
    return os.environ.get("TFF_SAFE_MODE", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def apply_safe_mode(enabled: bool) -> tuple[str | None, Token[bool | None]]:
    """Pin safe mode in-process and sync TFF_SAFE_MODE, returning previous state for restoration."""
    prev_env = os.environ.get("TFF_SAFE_MODE")
    token = _SAFE_MODE_PIN.set(enabled)
    if enabled:
        os.environ["TFF_SAFE_MODE"] = "1"
    else:
        os.environ.pop("TFF_SAFE_MODE", None)
    return prev_env, token


def restore_safe_mode(prev_state: tuple[str | None, Token[bool | None]]) -> None:
    """Restore TFF_SAFE_MODE and in-process safe mode pin from apply_safe_mode."""
    prev_env, token = prev_state
    _SAFE_MODE_PIN.reset(token)
    if prev_env is None:
        os.environ.pop("TFF_SAFE_MODE", None)
    else:
        os.environ["TFF_SAFE_MODE"] = prev_env


@contextmanager
def safe_mode_env(enabled: bool) -> Generator[None, None, None]:
    """Temporarily pin safe mode and TFF_SAFE_MODE for the duration of a call."""
    prev_state = apply_safe_mode(enabled)
    try:
        yield
    finally:
        restore_safe_mode(prev_state)


def load_fitness_config(
    project_root: Path | Sequence[Path | str] | str,
    config_path: str | Path | None = "fitness_functions.yaml",
    overrides: dict[str, Any] | None = None,
    *,
    safe_mode: bool | None = None,
) -> FitnessFunctionsConfig:
    """Load fitness config with defaults, yaml file, and optional overrides."""
    from tff.core.adapter import normalize_project_roots

    roots = normalize_project_roots(project_root)
    primary_root = roots[0]

    data: dict[str, Any] = {}
    config_found = False

    if config_path is not None:
        yaml_path = Path(config_path)
        if not yaml_path.is_absolute():
            found = False
            for r in roots:
                candidate = r / yaml_path
                if candidate.exists():
                    yaml_path = candidate
                    found = True
                    break
            if not found:
                yaml_path = primary_root / yaml_path
        if yaml_path.exists():
            config_found = True
            if yaml_path.is_dir():
                import errno
                from tff.core.exceptions import normalize_os_error

                raise normalize_os_error(
                    IsADirectoryError(errno.EISDIR, "Is a directory", str(yaml_path)),
                    path=yaml_path,
                    operation="read",
                    expected_type="configuration file",
                    hint="Expected fitness_functions.yaml to be a file, but encountered a directory.",
                )
            try:
                content = yaml_path.read_text(encoding="utf-8")
                loaded = yaml.safe_load(content) or {}
            except yaml.YAMLError as exc:
                raise TffConfigError(
                    f"Failed to parse YAML configuration at '{yaml_path}': {exc}",
                    path=yaml_path,
                    hint="Check YAML syntax and formatting in your configuration file.",
                    original_error=exc,
                ) from exc
            except OSError as exc:
                from tff.core.exceptions import normalize_os_error

                raise normalize_os_error(
                    exc,
                    path=yaml_path,
                    operation="read",
                    expected_type="configuration file",
                ) from exc
            if not isinstance(loaded, dict):
                raise TffConfigError(
                    f"Expected mapping in {yaml_path}",
                    path=yaml_path,
                    hint="The root of the configuration file must be a key-value mapping.",
                )
            data = loaded

    if overrides:
        data = _deep_merge(data, overrides)

    config = FitnessFunctionsConfig.model_validate(data)
    config._project_root = primary_root
    config._config_file_found = config_found

    if config.plugins:
        from tff.core.plugins import load_plugins

        load_plugins(config.plugins, project_root=primary_root, safe_mode=safe_mode)

    return config


def init_fitness_config(
    project_root: Path,
    filename: str = "fitness_functions.yaml",
    force: bool = False,
    preset: str = "default",
) -> Path:
    """Scaffold an annotated starter fitness_functions.yaml configuration file."""
    content = render_starter_config(preset)
    target = project_root / filename
    if target.exists() and not force:
        raise FileExistsError(
            f"'{target.name}' already exists in {project_root}. Use --force to overwrite."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def _ensure_under_root(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    root_resolved = root.resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError:
        raise TffConfigError(
            f"Path {path} resolves outside project root {root}",
            path=path,
            hint=f"Ensure path stays within project root '{root}'.",
        ) from None
    return resolved


def resolve_project_path(config: FitnessFunctionsConfig, relative: str) -> Path:
    root: Path = getattr(config, "_project_root", Path.cwd())
    path = Path(relative)
    if path.is_absolute():
        return _ensure_under_root(path, root)
    return _ensure_under_root(root / path, root)
