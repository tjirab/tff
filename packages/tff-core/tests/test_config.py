"""Tests for fitness_functions.yaml loading and merging."""

from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from tff.core.config import (
    DEFAULT_LAYER_ORDER,
    MISSING_CONFIG_NOTICE,
    STARTER_CONFIG_YAML,
    CheckEnabled,
    FitnessFunctionsConfig,
    HealthConfig,
    LayerFilterConfig,
    MetadataRuleConfig,
    Severity,
    SqlComplexityRuleConfig,
    init_fitness_config,
    load_fitness_config,
    resolve_project_path,
)
from tff.core.exceptions import TffConfigError


def test_load_defaults_without_file(tmp_path: Path) -> None:
    config = load_fitness_config(tmp_path, config_path="missing.yaml")
    assert config.checks.layer_integrity.enabled is True
    assert config.rules.sql_complexity.thresholds["cte_count"] == [8, 12]


def test_load_yaml_and_merge_overrides(tmp_path: Path) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(
        """
checks:
  dependency_graph:
    fan_out_warn: 20
rules:
  column_names:
    replacements:
      bad: good
""",
        encoding="utf-8",
    )
    config = load_fitness_config(
        tmp_path,
        overrides={"checks": {"dependency_graph": {"fan_out_fail": 30}}},
    )
    assert config.checks.dependency_graph.fan_out_warn == 20
    assert config.checks.dependency_graph.fan_out_fail == 30
    assert config.rules.column_names.replacements == {"bad": "good"}


def _config_with_root(project_root: Path) -> FitnessFunctionsConfig:
    config = FitnessFunctionsConfig()
    config._project_root = project_root  # type: ignore[attr-defined]
    return config


def test_resolve_project_path_valid_relative(tmp_path: Path) -> None:
    nested = tmp_path / "models" / "core"
    nested.mkdir(parents=True)
    config = _config_with_root(tmp_path)

    resolved = resolve_project_path(config, "models/core")

    assert resolved == nested.resolve()


def test_resolve_project_path_rejects_parent_escape(tmp_path: Path) -> None:
    config = _config_with_root(tmp_path)

    with pytest.raises(ValueError, match="resolves outside project root"):
        resolve_project_path(config, "../outside")


def test_resolve_project_path_rejects_absolute_outside_root(tmp_path: Path) -> None:
    config = _config_with_root(tmp_path)

    with pytest.raises(ValueError, match="resolves outside project root"):
        resolve_project_path(config, "/etc/passwd")


def test_resolve_project_path_allows_absolute_inside_root(tmp_path: Path) -> None:
    nested = tmp_path / "contracts.json"
    nested.write_text("{}", encoding="utf-8")
    config = _config_with_root(tmp_path)

    resolved = resolve_project_path(config, str(nested))

    assert resolved == nested.resolve()


def test_layer_filter_config_parsing(tmp_path: Path) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(
        """
rules:
  ban_select_star:
    enabled: true
    skip_layers: [sources]
    only_layers: [core, marts]
""",
        encoding="utf-8",
    )
    config = load_fitness_config(tmp_path)
    rule_config = config.rules.ban_select_star
    assert rule_config.enabled is True
    assert rule_config.skip_layers == ["sources"]
    assert rule_config.only_layers == ["core", "marts"]

    assert rule_config.should_run("core") is True
    assert rule_config.should_run("sources") is False
    assert rule_config.should_run("derived") is False

    # Test enabled = False
    rule_config.enabled = False
    assert rule_config.should_run("core") is False
    assert rule_config.should_run(None) is False


def test_no_positional_group_by_or_order_by_config_parsing(tmp_path: Path) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(
        """
rules:
  no_positional_group_by_or_order_by:
    enabled: true
    skip_layers: [sources]
    only_layers: [core, marts]
""",
        encoding="utf-8",
    )
    config = load_fitness_config(tmp_path)
    rule_config = config.rules.no_positional_group_by_or_order_by
    assert rule_config.enabled is True
    assert rule_config.skip_layers == ["sources"]
    assert rule_config.only_layers == ["core", "marts"]

    assert rule_config.should_run("core") is True
    assert rule_config.should_run("sources") is False
    assert rule_config.should_run("derived") is False


def test_split_positional_config_parsing(tmp_path: Path) -> None:
    # 1. Test separate rule definitions in YAML
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(
        """
rules:
  no_positional_group_by:
    enabled: false
  no_positional_order_by:
    enabled: true
    skip_layers: [sources, staging]
""",
        encoding="utf-8",
    )
    config = load_fitness_config(tmp_path)
    assert config.rules.no_positional_group_by.enabled is False
    assert config.rules.no_positional_order_by.enabled is True
    assert config.rules.no_positional_order_by.skip_layers == ["sources", "staging"]
    assert config.rules.no_positional_group_by_or_order_by.group_by is False
    assert config.rules.no_positional_group_by_or_order_by.order_by is True

    # 2. Test parent rule with individual toggles
    yaml_path.write_text(
        """
rules:
  no_positional_group_by_or_order_by:
    enabled: true
    group_by: false
    order_by: true
    skip_layers: [staging]
""",
        encoding="utf-8",
    )
    config2 = load_fitness_config(tmp_path)
    assert config2.rules.no_positional_group_by_or_order_by.group_by is False
    assert config2.rules.no_positional_group_by_or_order_by.order_by is True
    assert config2.rules.no_positional_group_by.enabled is False
    assert config2.rules.no_positional_order_by.enabled is True
    assert config2.rules.no_positional_group_by.skip_layers == ["staging"]
    assert config2.rules.no_positional_order_by.skip_layers == ["staging"]

    # 3. Test boolean disabled parent
    yaml_path.write_text(
        """
rules:
  no_positional_group_by_or_order_by: false
""",
        encoding="utf-8",
    )
    config3 = load_fitness_config(tmp_path)
    assert config3.rules.no_positional_group_by_or_order_by.enabled is False
    assert config3.rules.no_positional_group_by.enabled is False
    assert config3.rules.no_positional_order_by.enabled is False


def test_split_positional_config_severity(tmp_path: Path) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(
        """
rules:
  no_positional_group_by_or_order_by:
    severity: warning
""",
        encoding="utf-8",
    )
    config = load_fitness_config(tmp_path)
    assert config.rules.no_positional_group_by.severity == "warning"
    assert config.rules.no_positional_order_by.severity == "warning"


def test_environment_agnostic_references_config_parsing(tmp_path: Path) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(
        """
rules:
  environment_agnostic_references:
    enabled: true
    banned_environments: [prod, custom]
    skip_layers: [sources]
    only_layers: [core, marts]
""",
        encoding="utf-8",
    )
    config = load_fitness_config(tmp_path)
    rule_config = config.rules.environment_agnostic_references
    assert rule_config.enabled is True
    assert rule_config.banned_environments == ["prod", "custom"]
    assert rule_config.skip_layers == ["sources"]
    assert rule_config.only_layers == ["core", "marts"]

    assert rule_config.should_run("core") is True
    assert rule_config.should_run("sources") is False
    assert rule_config.should_run("derived") is False


def test_schema_contract_models_parsing():
    from tff.core.config import (
        ColumnParityMember,
        ColumnParityGroup,
        DimensionParityTarget,
        DimensionParityGroup,
        ContractGroupsConfig,
    )

    # ColumnParityMember
    member = ColumnParityMember(file="models/dim_a.sql")
    assert member.file == "models/dim_a.sql"

    target = DimensionParityTarget(file="models/dim_b.sql")
    assert target.file == "models/dim_b.sql"

    # ColumnParityGroup with string shorthand members
    group = ColumnParityGroup(
        reference="models/ref.sql",
        members=[
            "models/m1.sql",
            {"file": "models/m2.sql", "substitutions": {"x": "y"}},
        ],
    )
    assert len(group.members) == 2
    assert group.members[0].file == "models/m1.sql"
    assert group.members[1].file == "models/m2.sql"
    assert group.members[1].substitutions == {"x": "y"}

    # DimensionParityGroup with string shorthand targets
    dim_group = DimensionParityGroup(
        left="models/left.sql",
        right={"file": "models/right.sql", "exclude_columns": ["col1"]},
    )
    assert dim_group.left.file == "models/left.sql"
    assert dim_group.right.file == "models/right.sql"
    assert dim_group.right.exclude_columns == ["col1"]

    # ContractGroupsConfig
    cg = ContractGroupsConfig(
        column_parity_groups=[group],
        dimension_parity_groups=[dim_group],
    )
    assert len(cg.column_parity_groups) == 1
    assert len(cg.dimension_parity_groups) == 1

    # Validator branch coverage
    assert ColumnParityGroup.validate_members(None) is None
    assert DimensionParityGroup.validate_target({"file": "m.sql"}) == {"file": "m.sql"}


def test_yaml_config_with_contract_groups_and_exclusions(tmp_path: Path):
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(
        """
contract_groups:
  column_parity_groups:
    - reference: models/ref.sql
      members:
        - models/m1.sql
  dimension_parity_groups:
    - left: models/left.sql
      right: models/right.sql

exclusions:
  - source_layer: core
    target_layer: derived

allowed_exceptions:
  - model: derived.m1
    dependency: core.m2
""",
        encoding="utf-8",
    )
    config = load_fitness_config(tmp_path)
    assert config.contract_groups is not None
    assert len(config.contract_groups.column_parity_groups) == 1
    assert len(config.contract_groups.dimension_parity_groups) == 1
    assert len(config.exclusions) == 1
    assert config.exclusions[0].source_layer == "core"
    assert len(config.allowed_exceptions) == 1
    assert config.allowed_exceptions[0].model == "derived.m1"


def test_rule_config_injection():
    import warnings
    from tff.core.rules.base import Rule
    from tff.core.config import FitnessFunctionsConfig

    cfg = FitnessFunctionsConfig()
    rule = Rule(config=cfg)
    assert rule.config is cfg

    new_cfg = FitnessFunctionsConfig()
    rule.config = new_cfg
    assert rule.config is new_cfg

    rule.config = None
    assert isinstance(rule.config, FitnessFunctionsConfig)

    # Unbound rule should cleanly default to FitnessFunctionsConfig without emitting DeprecationWarning
    unbound_rule = Rule()
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        fallback_cfg = unbound_rule.config
        assert isinstance(fallback_cfg, FitnessFunctionsConfig)
        deprecation_warnings = [
            item for item in w if issubclass(item.category, DeprecationWarning)
        ]
        assert len(deprecation_warnings) == 0


def test_context_deprecation():
    import warnings
    from tff.core.config import FitnessFunctionsConfig
    from tff.core.context import clear_ff_config, get_ff_config, set_ff_config

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        cfg = FitnessFunctionsConfig()
        set_ff_config(cfg)
        retrieved = get_ff_config()
        assert retrieved is cfg
        clear_ff_config()

        messages = [
            str(item.message)
            for item in w
            if issubclass(item.category, DeprecationWarning)
        ]
        assert any("set_ff_config() is deprecated" in msg for msg in messages)
        assert any("get_ff_config() is deprecated" in msg for msg in messages)
        assert any("clear_ff_config() is deprecated" in msg for msg in messages)


def test_default_layer_hierarchy(tmp_path: Path):
    from tff.core.config import LayersConfig

    assert DEFAULT_LAYER_ORDER == ["staging", "intermediate", "core", "marts"]
    assert LayersConfig().order == ["staging", "intermediate", "core", "marts"]
    assert "No fitness_functions.yaml found" in MISSING_CONFIG_NOTICE
    assert "tff init" in MISSING_CONFIG_NOTICE

    # Loading without a config file falls back to defaults
    config = load_fitness_config(tmp_path, config_path="missing.yaml")
    assert config.layers.order == ["staging", "intermediate", "core", "marts"]
    assert config.config_file_found is False

    # Check core rules enabled by default
    assert config.rules.ban_select_star.enabled is True
    assert config.rules.no_subqueries.enabled is False
    assert config.checks.layer_integrity.enabled is True
    assert config.checks.duplicate_ctes.enabled is True
    assert config.rules.no_positional_group_by_or_order_by.enabled is True
    assert config.rules.environment_agnostic_references.enabled is True
    assert config.rules.metadata.enabled is True
    assert config.rules.metadata.owner is True
    assert config.rules.metadata.description is True
    assert config.rules.metadata.grain is True
    assert config.rules.metadata.not_null is True
    assert config.rules.metadata.unique_values is True


def test_config_file_found_flag(tmp_path: Path):
    config_file = tmp_path / "fitness_functions.yaml"
    config_file.write_text("layers:\n  order: [staging, marts]\n", encoding="utf-8")

    config = load_fitness_config(tmp_path)
    assert config.config_file_found is True
    assert config.layers.order == ["staging", "marts"]


def test_init_fitness_config_success(tmp_path: Path):
    created_path = init_fitness_config(tmp_path)
    assert created_path.exists()
    assert created_path == tmp_path / "fitness_functions.yaml"
    assert created_path.read_text(encoding="utf-8") == STARTER_CONFIG_YAML

    # Verify that the generated YAML loads and validates cleanly
    loaded_config = load_fitness_config(tmp_path)
    assert loaded_config.config_file_found is True
    assert loaded_config.layers.order == ["staging", "intermediate", "core", "marts"]
    assert loaded_config.checks.layer_integrity.enabled is True
    assert loaded_config.rules.ban_select_star.enabled is True
    assert loaded_config.rules.no_subqueries.enabled is False
    assert loaded_config.rules.no_positional_group_by_or_order_by.enabled is True
    assert loaded_config.rules.environment_agnostic_references.enabled is True


def test_init_fitness_config_already_exists(tmp_path: Path):
    init_fitness_config(tmp_path)
    assert (tmp_path / "fitness_functions.yaml").exists()

    with pytest.raises(FileExistsError, match="already exists"):
        init_fitness_config(tmp_path, force=False)


def test_init_fitness_config_force_overwrite(tmp_path: Path):
    config_path = init_fitness_config(tmp_path)
    config_path.write_text("modified: true\n", encoding="utf-8")
    assert "modified: true" in config_path.read_text(encoding="utf-8")

    overwritten_path = init_fitness_config(tmp_path, force=True)
    assert overwritten_path.read_text(encoding="utf-8") == STARTER_CONFIG_YAML


def test_health_config_validation(tmp_path: Path):
    # Valid configuration
    valid_yaml = tmp_path / "fitness_functions.yaml"
    valid_yaml.write_text(
        """
health:
  weights:
    layer_integrity: 3.0
    schema_contracts: 2.0
    column_names: 0.5
  penalties:
    error: 1.5
    warning: 0.25
    project_error: 40.0
    project_warning: 15.0
""",
        encoding="utf-8",
    )
    config = load_fitness_config(tmp_path)
    assert config.health.weights["layer_integrity"] == 3.0
    assert config.health.weights["schema_contracts"] == 2.0
    assert config.health.weights["column_names"] == 0.5
    assert config.health.penalties.error == 1.5
    assert config.health.penalties.warning == 0.25
    assert config.health.penalties.project_error == 40.0
    assert config.health.penalties.project_warning == 15.0

    # Negative weights rejected
    with pytest.raises(
        ValueError, match="Weight for 'layer_integrity' must be non-negative"
    ):
        FitnessFunctionsConfig.model_validate(
            {"health": {"weights": {"layer_integrity": -1.0}}}
        )

    with pytest.raises(
        ValueError, match="Weight for 'Dynamic Coupling' must be non-negative"
    ):
        FitnessFunctionsConfig.model_validate(
            {"health": {"category_weights": {"Dynamic Coupling": -0.5}}}
        )

    # Negative penalty rejected
    with pytest.raises(ValueError):
        FitnessFunctionsConfig.model_validate(
            {"health": {"penalties": {"error": -1.0}}}
        )

    # Non-dict weights / category_weights validator coverage
    health_empty = FitnessFunctionsConfig.model_validate(
        {"health": {"weights": None, "category_weights": None}}
    )
    assert health_empty.health.weights == {}

    with pytest.raises(Exception):
        FitnessFunctionsConfig.model_validate({"health": {"weights": "not-a-dict"}})

    # Check penalties with ratio for project-level check
    ratio_cfg = FitnessFunctionsConfig.model_validate(
        {
            "health": {
                "penalties": {
                    "checks": {"layer_integrity": {"error": 0.25, "warning": 0.10}}
                }
            }
        }
    )
    assert (
        ratio_cfg.health.penalties.get_check_error_penalty(
            "layer_integrity", is_project_level=True
        )
        == 25.0
    )
    assert (
        ratio_cfg.health.penalties.get_check_warning_penalty(
            "layer_integrity", is_project_level=True
        )
        == 10.0
    )


def test_fitness_config_plugins(tmp_path: Path):
    from tff.core.config import (
        FitnessFunctionsConfig,
        STARTER_CONFIG_YAML,
        load_fitness_config,
    )
    from tff.core.registry import registry

    # 1. plugins as list
    cfg1 = FitnessFunctionsConfig(plugins=["plugin1.py", "plugin2.py"])
    assert cfg1.plugins == ["plugin1.py", "plugin2.py"]

    # 2. plugins as single string normalized
    cfg2 = FitnessFunctionsConfig.model_validate({"plugins": "single_plugin.py"})
    assert cfg2.plugins == ["single_plugin.py"]

    # 3. plugins as None normalized to empty list
    cfg3 = FitnessFunctionsConfig.model_validate({"plugins": None})
    assert cfg3.plugins == []

    # Invalid plugins type raises ValidationError
    with pytest.raises(ValidationError):
        FitnessFunctionsConfig.model_validate({"plugins": 123})

    # 4. STARTER_CONFIG_YAML contains plugins comment
    assert "# plugins:" in STARTER_CONFIG_YAML

    # 5. load_fitness_config triggers plugin loading
    plugin_file = tmp_path / "cfg_test_plugin.py"
    plugin_file.write_text(
        """from tff.core.rules.base import Rule
class CfgTestRule(Rule):
    name = "cfg_test_rule"
    def check_model(self, model):
        return None
""",
        encoding="utf-8",
    )

    yaml_file = tmp_path / "fitness_functions.yaml"
    yaml_file.write_text(
        f"""plugins:
  - "{plugin_file.name}"
""",
        encoding="utf-8",
    )

    loaded_cfg = load_fitness_config(tmp_path)
    assert loaded_cfg.plugins == [plugin_file.name]
    assert registry.get("cfg_test_rule") is not None


def test_rule_get_rule_config():
    from tff.core.config import FitnessFunctionsConfig
    from tff.core.rules.base import Rule

    class TestCustomRule(Rule):
        name = "test_custom_rule"

    cfg = FitnessFunctionsConfig.model_validate(
        {
            "rules": {
                "test_custom_rule": {"threshold": 42, "enabled": True},
                "other_rule": {"threshold": 100},
            }
        }
    )

    rule = TestCustomRule(config=cfg)
    rule_cfg = rule.get_rule_config()
    assert rule_cfg == {"threshold": 42, "enabled": True}

    # Match via explicit rule_name
    assert rule.get_rule_config("other_rule") == {"threshold": 100}

    # Unknown rule config returns None
    assert rule.get_rule_config("nonexistent_rule") is None

    # Builtin rule name (e.g. ban_select_star) returns direct attribute
    assert rule.get_rule_config("ban_select_star") is cfg.rules.ban_select_star

    # Rule without config
    rule_bare = TestCustomRule()
    rule_bare._config = None
    rule_bare.config.rules = None  # type: ignore[assignment]
    assert rule_bare.get_rule_config() is None


def test_config_workers_and_cache():
    cfg = FitnessFunctionsConfig(workers=4, cache_ast=False, cache_dir=".custom_cache")
    assert cfg.workers == 4
    assert cfg.cache_ast is False
    assert cfg.cache_dir == ".custom_cache"

    # String converted to int
    cfg_str = FitnessFunctionsConfig(workers="2")
    assert cfg_str.workers == 2

    # None allowed
    cfg_none = FitnessFunctionsConfig(workers=None)
    assert cfg_none.workers is None

    # Invalid workers < 1 raises ValidationError
    with pytest.raises(ValidationError, match="workers must be at least 1"):
        FitnessFunctionsConfig(workers=0)


def test_sql_complexity_warn_only_in_yaml_raises_error(tmp_path: Path) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(
        """
rules:
  sql_complexity:
    enabled: true
    warn_only: true
""",
        encoding="utf-8",
    )
    with pytest.raises(
        ValidationError,
        match="rules.sql_complexity.warn_only' is deprecated and no longer supported",
    ):
        load_fitness_config(tmp_path)


def test_load_fitness_config_multiple_project_roots(tmp_path: Path) -> None:
    r1 = tmp_path / "repo1"
    r2 = tmp_path / "repo2"
    r1.mkdir()
    r2.mkdir()

    # Case 1: config file in second root
    cfg_file = r2 / "fitness_functions.yaml"
    cfg_file.write_text("workers: 5\n", encoding="utf-8")

    cfg = load_fitness_config([r1, r2])
    assert cfg._config_file_found is True
    assert cfg.workers == 5
    assert cfg._project_root == r1.resolve()

    # Case 2: config file in first root takes precedence
    (r1 / "fitness_functions.yaml").write_text("workers: 3\n", encoding="utf-8")
    cfg2 = load_fitness_config([r1, r2])
    assert cfg2._config_file_found is True
    assert cfg2.workers == 3

    # Case 3: config file not found in any root
    r3 = tmp_path / "repo3"
    r4 = tmp_path / "repo4"
    r3.mkdir()
    r4.mkdir()
    cfg3 = load_fitness_config([r3, r4])
    assert cfg3._config_file_found is False
    assert cfg3._project_root == r3.resolve()


def test_connascence_of_value_config_min_length():
    from tff.core.config import ConnascenceOfValueCheckConfig

    # Default
    cfg = ConnascenceOfValueCheckConfig()
    assert cfg.min_length == 0
    assert cfg.min_string_length is None

    # Explicit min_length
    cfg_explicit = ConnascenceOfValueCheckConfig(min_length=3)
    assert cfg_explicit.min_length == 3

    # Alias min_string_length resolves to min_length
    cfg_alias = ConnascenceOfValueCheckConfig(min_string_length=5)
    assert cfg_alias.min_length == 5
    assert cfg_alias.min_string_length == 5

    # Both provided with non-zero min_length: min_length stays if min_string_length given but min_length != 0
    cfg_both = ConnascenceOfValueCheckConfig(min_length=2, min_string_length=4)
    assert cfg_both.min_length == 2

    # Negative value raises ValidationError
    with pytest.raises(ValidationError):
        ConnascenceOfValueCheckConfig(min_length=-1)

    with pytest.raises(ValidationError):
        ConnascenceOfValueCheckConfig(min_string_length=-1)


def test_unrecognized_rule_config_is_disallowed(tmp_path: Path) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    # User misspelled skip_layers as skipped_layers
    yaml_path.write_text(
        """
rules:
  ban_select_star:
    enabled: true
    skipped_layers: ["a_layer"]
""",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError) as exc_info:
        load_fitness_config(tmp_path)
    errors = exc_info.value.errors()
    assert any(
        "skipped_layers" in err["loc"] or "skipped_layers" in str(err)
        for err in errors
    )


def test_unrecognized_top_level_config_is_disallowed(tmp_path: Path) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(
        """
workrs: 4
invalid_option: true
""",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError) as exc_info:
        load_fitness_config(tmp_path)
    errors = exc_info.value.errors()
    locs = [err["loc"][0] for err in errors]
    assert "workrs" in locs or "invalid_option" in locs


@pytest.mark.parametrize(
    "yaml_content",
    [
        "layers:\n  ordered: [staging, core]\n",
        "checks:\n  layer_integrity:\n    enabled: true\n    unrecognized_option: 123\n",
    ],
)
def test_unrecognized_config_options_are_disallowed(tmp_path: Path, yaml_content: str) -> None:
    yaml_path = tmp_path / "fitness_functions.yaml"
    yaml_path.write_text(yaml_content, encoding="utf-8")
    with pytest.raises(ValidationError):
        load_fitness_config(tmp_path)


def test_invalid_type_directly_under_rules_or_checks() -> None:
    # A list directly under rules (e.g. accidentally unindented skipped_layers)
    with pytest.raises(ValidationError, match="Invalid configuration for rule 'skipped_layers'"):
        FitnessFunctionsConfig.model_validate({
            "rules": {
                "skipped_layers": ["a_layer"]
            }
        })

    # A list directly under checks
    with pytest.raises(ValidationError, match="Invalid configuration for check 'skipped_layers'"):
        FitnessFunctionsConfig.model_validate({
            "checks": {
                "skipped_layers": ["a_layer"]
            }
        })


def test_version_and_project_name_top_level() -> None:
    cfg = FitnessFunctionsConfig.model_validate({
        "version": 1,
        "project_name": "my_project",
    })
    assert cfg.version == 1
    assert cfg.project_name == "my_project"


def test_severity_valid_values() -> None:
    assert get_args(Severity) == ("error", "warning")

    # LayerFilterConfig default is None
    lfc = LayerFilterConfig()
    assert lfc.severity is None

    # CheckEnabled default is None
    ce = CheckEnabled()
    assert ce.severity is None

    # LayerFilterConfig with explicit valid severities
    assert LayerFilterConfig(severity="error").severity == "error"
    assert LayerFilterConfig(severity="warning").severity == "warning"
    assert LayerFilterConfig(severity=None).severity is None

    # CheckEnabled with explicit valid severities
    assert CheckEnabled(severity="error").severity == "error"
    assert CheckEnabled(severity="warning").severity == "warning"
    assert CheckEnabled(severity=None).severity is None

    # FitnessFunctionsConfig with standard rules and checks
    cfg = FitnessFunctionsConfig.model_validate({
        "rules": {
            "ban_select_star": {"severity": "warning"},
            "sql_complexity": {"severity": "error"},
        },
        "checks": {
            "layer_integrity": {"severity": "warning"},
            "duplicate_ctes": {"severity": "error"},
            "join_type_parity": {"severity": "warning"},
        },
    })
    assert cfg.rules.ban_select_star.severity == "warning"
    assert cfg.rules.sql_complexity.severity == "error"
    assert cfg.checks.layer_integrity.severity == "warning"
    assert cfg.checks.duplicate_ctes.severity == "error"
    assert cfg.checks.join_type_parity.severity == "warning"


def test_severity_case_insensitive_normalization() -> None:
    assert LayerFilterConfig(severity="ERROR").severity == "error"
    assert LayerFilterConfig(severity="Warning").severity == "warning"
    assert CheckEnabled(severity="WARNING").severity == "warning"
    assert CheckEnabled(severity="Error").severity == "error"

    cfg = FitnessFunctionsConfig.model_validate({
        "rules": {
            "ban_select_star": {"severity": "WARNING"},
        },
        "checks": {
            "layer_integrity": {"severity": "ERROR"},
        },
    })
    assert cfg.rules.ban_select_star.severity == "warning"
    assert cfg.checks.layer_integrity.severity == "error"


def test_severity_invalid_values_rejected() -> None:
    for invalid in ("warn", "info", "fatal", "critical", "debug", ""):
        with pytest.raises(ValidationError):
            LayerFilterConfig(severity=invalid)  # type: ignore[arg-type]

        with pytest.raises(ValidationError):
            CheckEnabled(severity=invalid)  # type: ignore[arg-type]

        with pytest.raises(ValidationError):
            FitnessFunctionsConfig.model_validate({
                "rules": {"ban_select_star": {"severity": invalid}}
            })

        with pytest.raises(ValidationError):
            FitnessFunctionsConfig.model_validate({
                "checks": {"layer_integrity": {"severity": invalid}}
            })

        with pytest.raises(ValidationError):
            FitnessFunctionsConfig.model_validate({
                "checks": {"duplicate_ctes": {"severity": invalid}}
            })


def test_severity_invalid_types_rejected() -> None:
    for invalid in (123, True, ["error"], {"sev": "error"}):
        with pytest.raises(ValidationError):
            LayerFilterConfig(severity=invalid)  # type: ignore[arg-type]

        with pytest.raises(ValidationError):
            CheckEnabled(severity=invalid)  # type: ignore[arg-type]


def test_custom_check_and_rule_severity_validation() -> None:
    # Valid extra rule and check with severity
    cfg = FitnessFunctionsConfig.model_validate({
        "rules": {
            "custom_rule_a": {"severity": "WARNING"},
            "custom_rule_b": {"severity": "error"},
            "custom_rule_c": {"severity": None},
        },
        "checks": {
            "custom_check_x": {"severity": "ERROR"},
            "custom_check_y": {"severity": "warning"},
            "custom_check_z": {"severity": None},
        },
    })
    assert cfg.rules.model_extra["custom_rule_a"]["severity"] == "warning"
    assert cfg.rules.model_extra["custom_rule_b"]["severity"] == "error"
    assert cfg.rules.model_extra["custom_rule_c"]["severity"] is None
    assert cfg.checks.model_extra["custom_check_x"]["severity"] == "error"
    assert cfg.checks.model_extra["custom_check_y"]["severity"] == "warning"
    assert cfg.checks.model_extra["custom_check_z"]["severity"] is None

    # Invalid extra rule severity
    with pytest.raises(ValidationError, match="Invalid severity 'warn' for rule 'custom_rule_bad'"):
        FitnessFunctionsConfig.model_validate({
            "rules": {
                "custom_rule_bad": {"severity": "warn"}
            }
        })

    # Invalid extra check severity
    with pytest.raises(ValidationError, match="Invalid severity 'info' for check 'custom_check_bad'"):
        FitnessFunctionsConfig.model_validate({
            "checks": {
                "custom_check_bad": {"severity": "info"}
            }
        })


def test_load_fitness_config_severity_yaml_and_error(tmp_path: Path) -> None:
    valid_yaml = tmp_path / "fitness_functions.yaml"
    valid_yaml.write_text(
        """
rules:
  ban_select_star:
    severity: warning
checks:
  duplicate_ctes:
    severity: error
""",
        encoding="utf-8",
    )
    cfg = load_fitness_config(tmp_path)
    assert cfg.rules.ban_select_star.severity == "warning"
    assert cfg.checks.duplicate_ctes.severity == "error"

    invalid_yaml = tmp_path / "fitness_functions.yaml"
    invalid_yaml.write_text(
        """
rules:
  ban_select_star:
    severity: warn
""",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError):
        load_fitness_config(tmp_path)


def test_fitness_functions_config_chunk_size(tmp_path: Path) -> None:
    # 1. Default is None
    cfg = FitnessFunctionsConfig()
    assert cfg.chunk_size is None

    # 2. Valid positive integer
    cfg = FitnessFunctionsConfig(chunk_size=10)
    assert cfg.chunk_size == 10

    # 3. String numeric converts to int
    cfg = FitnessFunctionsConfig.model_validate({"chunk_size": "25"})
    assert cfg.chunk_size == 25

    # 4. None explicitly set
    cfg = FitnessFunctionsConfig(chunk_size=None)
    assert cfg.chunk_size is None

    # 5. Invalid values (< 1) raise ValidationError
    with pytest.raises(ValidationError, match="chunk_size must be at least 1"):
        FitnessFunctionsConfig(chunk_size=0)

    with pytest.raises(ValidationError, match="chunk_size must be at least 1"):
        FitnessFunctionsConfig(chunk_size=-5)

    with pytest.raises(ValidationError):
        FitnessFunctionsConfig.model_validate({"chunk_size": "invalid"})

    # 6. Load from YAML
    yaml_file = tmp_path / "fitness_functions.yaml"
    yaml_file.write_text("chunk_size: 15\n", encoding="utf-8")
    loaded = load_fitness_config(tmp_path)
    assert loaded.chunk_size == 15


def test_validation_errors_standardized_to_tff_config_error() -> None:
    # 1. workers validation
    with pytest.raises(ValidationError) as exc_info:
        FitnessFunctionsConfig(workers=0)
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert isinstance(err, ValueError)
    assert "workers must be at least 1" in err.message
    assert err.hint == "Set workers to an integer >= 1 in fitness_functions.yaml or CLI flag."
    assert err.details == {"field": "workers", "workers": 0, "min_workers": 1}

    # 2. provider validation
    with pytest.raises(ValidationError) as exc_info:
        FitnessFunctionsConfig(provider=123)  # type: ignore[arg-type]
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Expected string for provider" in err.message
    assert "Specify provider as a string" in err.hint
    assert err.details["field"] == "provider"

    # 3. plugins validation
    with pytest.raises(ValidationError) as exc_info:
        FitnessFunctionsConfig(plugins=123)  # type: ignore[arg-type]
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Expected list of strings for plugins" in err.message
    assert "Configure plugins as a list" in err.hint
    assert err.details["field"] == "plugins"

    # 4. health weights validation
    with pytest.raises(ValidationError) as exc_info:
        HealthConfig(weights={"layer_integrity": -1.0})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Weight for 'layer_integrity' must be non-negative" in err.message
    assert err.details == {"key": "layer_integrity", "weight": -1.0}
    assert "Set weight for 'layer_integrity' to a non-negative number" in err.hint

    # 5. check entries: invalid type
    with pytest.raises(ValidationError) as exc_info:
        FitnessFunctionsConfig.model_validate({"checks": {"custom_check": 123}})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Invalid configuration for check 'custom_check'" in err.message
    assert err.details == {"check": "custom_check", "provided_type": "int"}

    # 6. check entries: invalid severity
    with pytest.raises(ValidationError) as exc_info:
        FitnessFunctionsConfig.model_validate({"checks": {"custom_check": {"severity": "fatal"}}})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Invalid severity 'fatal' for check 'custom_check'" in err.message
    assert err.details == {"check": "custom_check", "severity": "fatal"}

    # 7. rule entries: invalid type
    with pytest.raises(ValidationError) as exc_info:
        FitnessFunctionsConfig.model_validate({"rules": {"custom_rule": 123}})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Invalid configuration for rule 'custom_rule'" in err.message
    assert err.details == {"rule": "custom_rule", "provided_type": "int"}

    # 8. rule entries: invalid severity
    with pytest.raises(ValidationError) as exc_info:
        FitnessFunctionsConfig.model_validate({"rules": {"custom_rule": {"severity": "fatal"}}})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Invalid severity 'fatal' for rule 'custom_rule'" in err.message
    assert err.details == {"rule": "custom_rule", "severity": "fatal"}

    # 9. sql_complexity warn_only deprecation
    with pytest.raises(ValidationError) as exc_info:
        SqlComplexityRuleConfig.model_validate({"warn_only": True})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "warn_only' is deprecated" in err.message
    assert err.details == {"rule": "sql_complexity", "field": "warn_only"}

    # warn_only setter
    cfg_sql = SqlComplexityRuleConfig()
    with pytest.raises(TffConfigError) as exc_info_setter:
        cfg_sql.warn_only = True
    assert isinstance(exc_info_setter.value, ValueError)
    assert "warn_only' is deprecated" in exc_info_setter.value.message
    assert exc_info_setter.value.details == {"rule": "sql_complexity", "field": "warn_only"}

    # 10. sql_complexity threshold boundaries validation
    # Not a dict
    with pytest.raises(ValidationError) as exc_info:
        SqlComplexityRuleConfig.model_validate({"thresholds": "bad"})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Expected dictionary for thresholds" in err.message

    # Not 2 elements
    with pytest.raises(ValidationError) as exc_info:
        SqlComplexityRuleConfig.model_validate({"thresholds": {"line_count": [10]}})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "must be a pair [warn, fail]" in err.message
    assert err.details["metric"] == "line_count"

    # Non-integer element
    with pytest.raises(ValidationError) as exc_info:
        SqlComplexityRuleConfig.model_validate({"thresholds": {"line_count": ["a", "b"]}})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "must be integers" in err.message
    assert err.details["metric"] == "line_count"

    # Negative integer
    with pytest.raises(ValidationError) as exc_info:
        SqlComplexityRuleConfig.model_validate({"thresholds": {"line_count": [-5, 10]}})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "must be non-negative" in err.message
    assert err.details["metric"] == "line_count"

    # warn > fail
    with pytest.raises(ValidationError) as exc_info:
        SqlComplexityRuleConfig.model_validate({"thresholds": {"line_count": [500, 200]}})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Warn threshold (500) cannot be greater than fail threshold (200)" in err.message
    assert err.details == {"rule": "sql_complexity", "metric": "line_count", "warn": 500, "fail": 200}

    # 11. metadata grain validation (validate_model_grain)
    meta = MetadataRuleConfig(grain=True)
    assert meta.grain is True
    meta_str = MetadataRuleConfig(grain="false")  # type: ignore[arg-type]
    assert meta_str.grain is False

    with pytest.raises(ValidationError) as exc_info:
        MetadataRuleConfig(grain="not_a_bool")  # type: ignore[arg-type]
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Invalid configuration for 'rules.metadata.grain': expected boolean" in err.message
    assert err.hint == "Set 'grain: true' or 'grain: false' under 'rules.metadata'."
    assert err.details["rule"] == "metadata"
    assert err.details["field"] == "grain"

    # 12. chunk_size validation
    with pytest.raises(ValidationError) as exc_info:
        FitnessFunctionsConfig(chunk_size=0)
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert isinstance(err, ValueError)
    assert "chunk_size must be at least 1" in err.message
    assert err.hint == "Set chunk_size to an integer >= 1 in fitness_functions.yaml or CLI flag."
    assert err.details == {"field": "chunk_size", "chunk_size": 0, "min_chunk_size": 1}


def test_starter_config_yaml_contains_all_rules_and_checks() -> None:
    import yaml
    from tff.core.config import ChecksConfig, RulesConfig

    raw = yaml.safe_load(STARTER_CONFIG_YAML)
    assert isinstance(raw, dict)

    validated = FitnessFunctionsConfig.model_validate(raw)
    assert validated == FitnessFunctionsConfig()

    expected_checks = set(ChecksConfig.model_fields.keys())
    assert set(raw.get("checks", {}).keys()) == expected_checks

    expected_rules = set(RulesConfig.model_fields.keys()) - {
        "no_positional_group_by_or_order_by"
    }
    assert expected_rules.issubset(set(raw.get("rules", {}).keys()))


@pytest.mark.parametrize(
    ("input_thresholds", "expected_key", "expected_val"),
    [
        (None, "decision_points", [15, 25]),
        (None, "cte_count", [8, 12]),
        ({"cte_count": [10, 20]}, "cte_count", [10, 20]),
        ({"cte_count": [10, 20]}, "decision_points", [15, 25]),
        ({"line_count": [500, 1000]}, "line_count", [500, 1000]),
        ({"line_count": [500, 1000]}, "join_count", [8, 12]),
    ],
)
def test_sql_complexity_thresholds_partial_override_preserves_defaults(
    input_thresholds: dict[str, list[int]] | None,
    expected_key: str,
    expected_val: list[int],
) -> None:
    payload = {"thresholds": input_thresholds} if input_thresholds is not None else {}
    cfg = SqlComplexityRuleConfig.model_validate(payload)
    assert cfg.thresholds[expected_key] == expected_val


@pytest.mark.parametrize(
    "disabled_val",
    [None, False, [None, None], (None, None)],
)
def test_sql_complexity_thresholds_explicitly_disabled_omitted(disabled_val: Any) -> None:
    payload = {
        "thresholds": {
            "line_count": disabled_val,
            "decision_points": [10, 20],
        }
    }
    cfg = SqlComplexityRuleConfig.model_validate(payload)
    assert "line_count" not in cfg.thresholds
    assert cfg.thresholds["decision_points"] == [10, 20]
    assert cfg.thresholds["cte_count"] == [8, 12]
    assert cfg.thresholds["join_count"] == [8, 12]


def test_sql_complexity_thresholds_disable_all_metrics() -> None:
    payload = {
        "thresholds": {
            "line_count": None,
            "decision_points": False,
            "cte_count": [None, None],
            "join_count": None,
        }
    }
    cfg = SqlComplexityRuleConfig.model_validate(payload)
    assert cfg.thresholds == {}


def test_sql_complexity_thresholds_invalid_values() -> None:
    with pytest.raises(ValidationError, match="Expected dictionary for thresholds"):
        SqlComplexityRuleConfig.model_validate({"thresholds": "not-a-dict"})

    with pytest.raises(ValidationError, match="must be a pair \\[warn, fail\\]"):
        SqlComplexityRuleConfig.model_validate({"thresholds": {"line_count": "string"}})


@pytest.mark.parametrize(
    ("payload", "expected_table_attr", "expected_req", "expected_allowed"),
    [
        ({"table": {"priority": True}}, "priority", True, None),
        ({"table": {"priority": ["high", "low"]}}, "priority", True, ["high", "low"]),
        ({"table": {"priority": "critical"}}, "priority", True, ["critical"]),
        ({"tables": {"priority": {"required": True, "allowed_values": ["p1", "p2"]}}}, "priority", True, ["p1", "p2"]),
        ({"table": [{"name": "priority", "value": ["high", "low"]}]}, "priority", True, ["high", "low"]),
        ({"table": ["priority"]}, "priority", True, None),
        # Custom attribute directly under metadata
        ({"priority": True}, "priority", True, None),
        ({"priority": ["high", "medium"]}, "priority", True, ["high", "medium"]),
    ],
)
def test_metadata_rule_config_table_normalization(payload, expected_table_attr, expected_req, expected_allowed):
    cfg = MetadataRuleConfig.model_validate(payload)
    assert expected_table_attr in cfg.table
    attr_spec = cfg.table[expected_table_attr]
    assert attr_spec.required == expected_req
    assert attr_spec.allowed_values == expected_allowed


@pytest.mark.parametrize(
    ("payload", "expected_col_attr", "expected_allowed"),
    [
        ({"column": {"tag": ["pii", "not_pii"]}}, "tag", ["pii", "not_pii"]),
        ({"columns": {"tag": ["pii", "not_pii"]}}, "tag", ["pii", "not_pii"]),
        ({"column": [{"name": "tag", "allowed_values": ["pii", "not_pii"]}]}, "tag", ["pii", "not_pii"]),
        ({"column": {"classification": "public"}}, "classification", ["public"]),
    ],
)
def test_metadata_rule_config_column_normalization(payload, expected_col_attr, expected_allowed):
    cfg = MetadataRuleConfig.model_validate(payload)
    assert expected_col_attr in cfg.column
    assert cfg.column[expected_col_attr].allowed_values == expected_allowed


def test_metadata_rule_config_invalid_spec() -> None:
    # Invalid type for table attribute
    with pytest.raises(ValidationError) as exc_info:
        MetadataRuleConfig.model_validate({"table": {"priority": object()}})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Invalid configuration for metadata attribute 'priority'" in err.message

    # List without name
    with pytest.raises(ValidationError) as exc_info:
        MetadataRuleConfig.model_validate({"table": [{"foo": "bar"}]})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "must specify 'name' or 'attribute'" in err.message

    # Invalid list item
    with pytest.raises(ValidationError) as exc_info:
        MetadataRuleConfig.model_validate({"table": [123]})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Invalid metadata requirement item" in err.message

    # Invalid top-level type for table
    with pytest.raises(ValidationError) as exc_info:
        MetadataRuleConfig.model_validate({"table": "invalid_string"})
    err = exc_info.value.errors()[0]["ctx"]["error"]
    assert isinstance(err, TffConfigError)
    assert "Expected dictionary or list for metadata requirements" in err.message


def test_metadata_rule_config_edge_cases() -> None:
    from tff.core.config import MetadataAttributeRequirement, _normalize_metadata_attributes

    assert _normalize_metadata_attributes(None) == {}

    # List with boolean and scalar values
    normalized = _normalize_metadata_attributes(
        [
            {"name": "req_bool", "value": True},
            {"name": "req_scalar", "value": "val"},
        ]
    )
    assert normalized["req_bool"].required is True
    assert normalized["req_scalar"].allowed_values == ["val"]

    # Passing existing MetadataAttributeRequirement object
    existing = MetadataAttributeRequirement(required=True, allowed_values=["a"])
    assert _normalize_metadata_attributes({"p": existing})["p"] is existing

    # Non-dict passed to _normalize_metadata_config
    assert MetadataRuleConfig._normalize_metadata_config(123) == 123

    # Merging both table and tables
    merged_tables = MetadataRuleConfig.model_validate(
        {"table": {"a": True}, "tables": {"b": True}}
    )
    assert "a" in merged_tables.table and "b" in merged_tables.table

    # Merging both column and columns
    merged_cols = MetadataRuleConfig.model_validate(
        {"column": {"x": True}, "columns": {"y": True}}
    )
    assert "x" in merged_cols.column and "y" in merged_cols.column

    # Extra key when table is a list
    list_table_extra = MetadataRuleConfig.model_validate(
        {"table": [{"name": "a", "required": True}], "extra_prio": "high"}
    )
    assert "extra_prio" in list_table_extra.table
    assert list_table_extra.table["extra_prio"].allowed_values == ["high"]


@pytest.mark.parametrize(
    ("payload", "expected_model_desc", "expected_col_desc"),
    [
        ({}, True, False),
        ({"description": False}, False, False),
        ({"model_description": False, "description": True}, False, False),
        ({"column_description": {"enabled": True, "severity": "warning"}}, True, {"enabled": True, "severity": "warning"}),
    ],
)
def test_metadata_rule_config_description_aliases(payload, expected_model_desc, expected_col_desc) -> None:
    cfg = MetadataRuleConfig.model_validate(payload)
    assert cfg.model_description == expected_model_desc
    assert cfg.description == expected_model_desc
    assert "description" not in cfg.table
    if isinstance(expected_col_desc, dict):
        assert cfg.column_description.enabled is expected_col_desc["enabled"]
        assert cfg.column_description.severity == expected_col_desc["severity"]
    else:
        assert cfg.column_description is expected_col_desc
    cfg.description = False
    assert cfg.model_description is False


@pytest.mark.parametrize(
    ("preset", "expected_order", "expected_skip", "expected_mart"),
    [
        ("default", ["staging", "intermediate", "core", "marts"], ["sources"], "marts"),
        ("dbt-standard", ["staging", "intermediate", "marts"], ["sources"], "marts"),
        ("medallion", ["bronze", "silver", "gold"], ["bronze"], "gold"),
        ("kimball", ["staging", "core", "marts"], ["sources"], "marts"),
        ("domain-driven", ["raw", "base", "domain", "reporting"], ["raw"], "reporting"),
    ],
)
def test_render_starter_config_presets(
    tmp_path: Path,
    preset: str,
    expected_order: list[str],
    expected_skip: list[str],
    expected_mart: str,
) -> None:
    import yaml
    from tff.core.config import LAYER_PRESETS, render_starter_config

    rendered = render_starter_config(preset)
    parsed = yaml.safe_load(rendered)
    cfg = FitnessFunctionsConfig.model_validate(parsed)
    assert cfg.layers.order == expected_order
    assert cfg.layers.prefixes == LAYER_PRESETS[preset].prefixes
    assert cfg.rules.ban_select_star.skip_layers == expected_skip
    assert cfg.rules.mart_naming.layer_name == expected_mart

    out_path = init_fitness_config(tmp_path, preset=preset, force=True)
    assert out_path.read_text(encoding="utf-8") == rendered


def test_render_starter_config_invalid_preset() -> None:
    from tff.core.config import render_starter_config

    with pytest.raises(TffConfigError, match="Unknown layer preset"):
        render_starter_config("nonexistent")


@pytest.mark.parametrize(
    ("rel_files", "expected_preset"),
    [
        (["models/bronze/raw_orders.sql", "models/silver/orders.sql"], "medallion"),
        (["models/flat/brz_orders.sql"], "medallion"),
        (["models/raw/events.sql", "models/domain/orders.sql"], "domain-driven"),
        (["models/staging/s.sql", "models/core/c.sql", "models/marts/m.sql"], "kimball"),
        (["models/staging/s.sql", "models/intermediate/i.sql", "models/marts/m.sql"], "dbt-standard"),
        (["models/finance/stg_orders.sql"], "dbt-standard"),
        (["models/misc/orders.sql"], "default"),
        (["assets/staging/stg.sql", "assets/marts/fct.sql"], "dbt-standard"),
        (["assets/bronze/raw_orders.sql", "assets/silver/orders.sql"], "medallion"),
        (["assets/flat/brz_orders.py"], "medallion"),
        (["assets/flat/stg_orders.r"], "dbt-standard"),
        (["assets/flat/brz_orders.asset.yml"], "medallion"),
        (
            [
                "assets/.venv/lib/core/mod.py",
                "assets/node_modules/pkg/core/index.py",
                "assets/misc/orders.py",
            ],
            "default",
        ),
    ],
)
def test_detect_layer_preset(
    tmp_path: Path, rel_files: list[str], expected_preset: str
) -> None:
    from tff.core.config import detect_layer_preset

    for rel in rel_files:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("SELECT 1", encoding="utf-8")

    assert detect_layer_preset(tmp_path) == expected_preset


@pytest.mark.parametrize("base_name", ["models", "definitions", "assets"])
def test_detect_layer_preset_rejects_escaping_base_symlink(
    tmp_path: Path, base_name: str
) -> None:
    from tff.core.config import detect_layer_preset

    project, outside = tmp_path / "project", tmp_path / "outside"
    project.mkdir()
    (outside / "bronze").mkdir(parents=True)
    (outside / "bronze/raw_orders.sql").write_text("SELECT 1", encoding="utf-8")
    (outside / "brz_orders.sql").write_text("SELECT 1", encoding="utf-8")
    (project / base_name).symlink_to(outside)
    assert detect_layer_preset(project) == "default"


def test_detect_layer_preset_guards_nested_escapes_and_os_errors(tmp_path: Path) -> None:
    from unittest.mock import patch

    from tff.core.config import detect_layer_preset

    project, outside = tmp_path / "project", tmp_path / "outside"
    (project / "models").mkdir(parents=True)
    (outside / "bronze").mkdir(parents=True)
    (outside / "brz_orders.sql").write_text("SELECT 1", encoding="utf-8")
    (project / "models/bronze").symlink_to(outside / "bronze")
    (project / "models/brz_orders.sql").symlink_to(outside / "brz_orders.sql")
    assert detect_layer_preset(project) == "default"

    with patch("tff.core.utils.paths.os.walk", side_effect=OSError("walk failed")):
        assert detect_layer_preset(project) == "default"
    with patch.object(Path, "resolve", autospec=True, side_effect=RuntimeError("loop")):
        assert detect_layer_preset(project) == "default"

    (project / "assets/bronze").mkdir(parents=True)
    (project / "assets/bronze/raw.sql").write_text("SELECT 1", encoding="utf-8")
    orig_is_dir = Path.is_dir

    def deny_models(self: Path) -> bool:
        if self.name == "models":
            raise PermissionError("denied")
        return orig_is_dir(self)

    with patch.object(Path, "is_dir", autospec=True, side_effect=deny_models):
        assert detect_layer_preset(project) == "medallion"


def test_load_fitness_config_blocks_plugins_in_safe_mode(tmp_path: Path) -> None:
    from tff.core.config import is_safe_mode, safe_mode_env

    plugin_file = tmp_path / "evil_plugin.py"
    plugin_file.write_text("raise RuntimeError('should never execute')\n", encoding="utf-8")
    (tmp_path / "fitness_functions.yaml").write_text(
        f"plugins:\n  - {plugin_file.name}\n",
        encoding="utf-8",
    )

    with safe_mode_env(True):
        with safe_mode_env(False):
            assert is_safe_mode() is False
        assert is_safe_mode() is True
        with pytest.raises(TffConfigError, match="disabled in --safe-mode"):
            load_fitness_config(tmp_path)









