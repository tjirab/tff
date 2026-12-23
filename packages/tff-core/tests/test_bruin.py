"""Tests for the Bruin pipeline adapter, loader, runner, autofix, and core integrations."""

from __future__ import annotations

from contextlib import nullcontext
import json
from pathlib import Path, PureWindowsPath
from unittest.mock import MagicMock, patch

import pytest

from conftest import _make_finding, _make_model
from tff.bruin.adapter import BruinAdapter
from tff.bruin.manifest import (
    _asset_stem,
    _classify_asset_kind,
    _compile_via_cli,
    _default_asset_name,
    _discover_pipeline_dirs,
    _extract_columns_and_audits,
    _extract_depends_on,
    _load_pipeline_from_sources,
    _load_pipeline_settings,
    _load_yaml_file,
    _merge_models,
    _parse_pipeline_json,
    _parse_yaml_mapping,
    _register_model,
    _resolve_dialect,
    _resolve_materialization,
    load_bruin_models,
    strip_bruin_header,
)
from tff.bruin.runner import run_all_checks
from tff.core.adapter import detect_provider, get_adapter, is_bruin_project
from tff.core.autofix import apply_autofixes, sync_bruin_model_name
from tff.core.checks.connascence_of_value import collect_connascence_of_value_findings
from tff.core.cli import _explain_single_check, _format_provider_status_display, main
from tff.core.config import FitnessFunctionsConfig, load_fitness_config, safe_mode_env
from tff.core.exceptions import TffManifestError, TffManifestNotFoundError, TffProviderError
from tff.core.health import _domain_key, calculate_domain_health, calculate_health_scores
from tff.core.registry import registry
from tff.core.rules.classification_macros import (
    ClassificationMacros,
    strip_model_block as strip_classification_block,
)
from tff.core.rules.environment_agnostic_references import EnvironmentAgnosticReferences
from tff.core.rules.filename_equals_modelname import FilenameEqualsModelname
from tff.core.rules.metadata import (
    NoMissingDescription,
    NoMissingGrain,
    NoMissingNotNull,
    NoMissingOwner,
    NoMissingUniqueValues,
)
from tff.core.rules.sql_complexity import (
    SqlComplexity,
    strip_model_block as strip_complexity_block,
)
from tff.core.utils.jinja import clean_bruin_for_parsing, clean_jinja_for_parsing
from tff.core.utils.paths import (
    get_layer_and_domain,
    get_layer_from_path,
    get_marts_domain_from_path,
    model_path_relative,
)


def _write_file(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("players.asset.yml", "players"),
        ("players.asset.yaml", "players"),
        ("stg_users.sql", "stg_users"),
        ("scoring.py", "scoring"),
    ],
)
def test_asset_stem(filename: str, expected: str) -> None:
    assert _asset_stem(Path(filename)) == expected


def test_strip_and_clean_bruin_sql() -> None:
    raw = """/* @bruin
name: mart.orders
type: bq.sql
@bruin */
SELECT id, '@today' AS lbl, '{{ start_date }}' AS dt FROM staging.stg_orders
"""
    stripped = strip_bruin_header(raw)
    assert "@bruin" not in stripped
    assert "SELECT id" in stripped
    assert clean_bruin_for_parsing(raw) == stripped
    assert strip_classification_block(raw) == stripped
    assert strip_complexity_block(raw) == stripped

    cleaned = clean_jinja_for_parsing(stripped, provider="bruin")
    assert "__sqlmesh_macro__" not in cleaned
    assert "__jinja_var__" in cleaned


@pytest.mark.parametrize(
    ("raw_yaml", "expected"),
    [
        ("name: mart.orders\ntype: bq.sql\n", {"name": "mart.orders", "type": "bq.sql"}),
        ("- list_only\n", {}),
        ("invalid: [\n", {}),
    ],
)
def test_parse_yaml_mapping_variants(raw_yaml: str, expected: dict) -> None:
    assert _parse_yaml_mapping(raw_yaml) == expected


def test_load_yaml_file_missing(tmp_path: Path) -> None:
    assert _load_yaml_file(tmp_path / "does_not_exist.yml") == {}


def test_bruin_detection_edge_cases(tmp_path: Path) -> None:
    # Invalid YAML in pipeline.yml does not crash detection
    p_yml = _write_file(tmp_path / "pipeline.yml", "invalid: [\n")
    assert is_bruin_project(tmp_path) is False
    p_yml.unlink()

    # Directory named *.sql inside assets/ is ignored; OSError on rglob is handled gracefully
    (tmp_path / "assets" / "dir.sql").mkdir(parents=True)
    with pytest.raises(TffProviderError):
        detect_provider(tmp_path)

    with patch.object(Path, "rglob", side_effect=OSError("perm denied")):
        with pytest.raises(TffProviderError):
            detect_provider(tmp_path)


@pytest.mark.parametrize(
    ("explicit", "asset_type", "connections", "expected"),
    [
        ("snowflake", "bq.sql", {"duckdb": "local"}, "snowflake"),
        (None, "bq.sql", {}, "bigquery"),
        (None, "sf.sql", {}, "snowflake"),
        (None, "pg.sql", {}, "postgres"),
        (None, "python", {"google_cloud_platform": "prod"}, "bigquery"),
        (None, "python", {}, "duckdb"),
    ],
)
def test_resolve_dialect(
    explicit: str | None,
    asset_type: str,
    connections: dict,
    expected: str,
) -> None:
    assert _resolve_dialect(explicit, asset_type, {"default_connections": connections}) == expected


@pytest.mark.parametrize(
    ("asset_type", "suffix", "expected"),
    [
        ("ingestr", ".yml", (False, True, True)),
        ("seed", ".yml", (False, True, True)),
        ("empty", ".yml", (False, True, True)),
        ("bq.sensor.table", ".yml", (False, True, True)),
        ("bq.sql", ".sql", (True, False, False)),
        ("python", ".py", (False, False, False)),
        ("", ".sql", (True, False, False)),
        ("", ".py", (False, False, False)),
        ("", ".yml", (False, True, True)),
    ],
)
def test_classify_asset_kind(
    asset_type: str, suffix: str, expected: tuple[bool, bool, bool]
) -> None:
    assert _classify_asset_kind(asset_type, suffix) == expected


@pytest.mark.parametrize(
    ("mat_cfg", "expected"),
    [
        (None, "table"),
        ({"type": "view"}, "view"),
        ({"type": "table", "strategy": "delete+insert"}, "incremental"),
        ({"type": "incremental"}, "incremental"),
        ({"type": "table"}, "table"),
    ],
)
def test_resolve_materialization(mat_cfg: dict | None, expected: str) -> None:
    assert _resolve_materialization(mat_cfg) == expected


def test_extract_columns_audits_and_depends() -> None:
    meta = {
        "columns": [
            "ignored_non_dict",
            {"name": "", "type": "int"},
            {
                "name": "order_id",
                "type": "INTEGER",
                "description": "Primary key",
                "primary_key": True,
                "tags": ["pk"],
                "checks": [
                    "ignored_non_dict",
                    {"name": ""},
                    {"name": "not_null"},
                    {"name": "unique"},
                    {"name": "positive", "blocking": True},
                ],
            },
        ],
        "custom_checks": [{"name": "freshness", "query": "SELECT 1"}],
        "depends": ["staging.stg_orders", {"value": "raw.orders"}],
    }
    cols_to_types, cols, grains, audits = _extract_columns_and_audits(meta)
    assert cols_to_types == {"order_id": "integer"}
    assert cols["order_id"].meta["primary_key"] is True
    assert grains == ["order_id"]
    assert ("not_null", {"columns": ["order_id"]}) in audits
    assert ("unique_values", {"columns": ["order_id"]}) in audits
    assert ("positive", {"columns": ["order_id"], "blocking": True}) in audits
    assert ("custom_check", {"name": "freshness", "query": "SELECT 1"}) in audits
    assert _extract_depends_on(meta) == {"staging.stg_orders", "raw.orders"}


def test_paths_and_health_with_assets_dir() -> None:
    stg_path = "my_pipeline/assets/staging/stg_users.sql"
    mart_sql = "my_pipeline/assets/marts/marketing/marketing_customers.sql"
    mart_py = "my_pipeline/assets/marts/scoring/scoring_churn.py"
    ingestr_yml = "my_pipeline/assets/sources/players.asset.yml"

    assert get_layer_from_path(stg_path) == "staging"
    assert get_layer_from_path(ingestr_yml) == "sources"
    assert get_layer_and_domain(mart_sql) == ("marts", "marketing")
    assert get_layer_and_domain(mart_py) == ("marts", "scoring")
    assert get_layer_and_domain("assets/marts/orders.asset.yml") == ("marts", "orders")
    assert get_marts_domain_from_path(mart_sql) == "marketing"
    assert model_path_relative(_make_model(path=mart_sql)) == "assets/marts/marketing/marketing_customers.sql"

    assert _domain_key(stg_path) == "assets/staging"
    assert _domain_key(mart_py) == "assets/marts/scoring"

    findings = [_make_finding(check="banselectstar", model="m1", path=mart_py, severity="error")]
    scores = calculate_health_scores(
        findings,
        models_checked=1,
        config=FitnessFunctionsConfig(),
        provider="bruin",
    )
    by_domain = calculate_domain_health(scores)
    assert "assets/marts/scoring" in by_domain
    assert by_domain["assets/marts/scoring"]["label"] == "marts/scoring"


@pytest.mark.parametrize(
    ("setup_kind", "expected"),
    [
        ("dot_bruin", "bruin"),
        ("pipeline_with_assets", "bruin"),
        ("pipeline_keys_only", "bruin"),
        ("multi_pipeline_subdirs", "bruin"),
        ("assets_header_only", "bruin"),
        ("assets_yml_only", "bruin"),
        ("assets_yaml_only", "bruin"),
        ("assets_py_header", "bruin"),
        ("assets_r_header", "bruin"),
    ],
)
def test_detect_provider_bruin(tmp_path: Path, setup_kind: str, expected: str) -> None:
    if setup_kind == "dot_bruin":
        _write_file(tmp_path / ".bruin.yml", "environments:\n  default:\n    connections: {}\n")
    elif setup_kind == "pipeline_with_assets":
        _write_file(tmp_path / "pipeline.yaml", "name: demo\n")
        (tmp_path / "assets").mkdir()
    elif setup_kind == "pipeline_keys_only":
        _write_file(tmp_path / "pipeline.yml", "name: demo\ndefault_connections:\n  duckdb: local\n")
    elif setup_kind == "multi_pipeline_subdirs":
        _write_file(tmp_path / "p1" / "pipeline.yml", "name: p1\n")
        (tmp_path / "p1" / "assets").mkdir()
    elif setup_kind == "assets_header_only":
        _write_file(
            tmp_path / "assets" / "staging" / "stg.sql",
            "/* @bruin\nname: staging.stg\n@bruin */\nSELECT 1 AS id\n",
        )
    elif setup_kind == "assets_yml_only":
        _write_file(
            tmp_path / "assets" / "sources" / "raw.asset.yml",
            "name: raw.users\ntype: ingestr\n",
        )
    elif setup_kind == "assets_yaml_only":
        _write_file(
            tmp_path / "assets" / "sources" / "raw.asset.yaml",
            "name: raw.users\ntype: ingestr\n",
        )
    elif setup_kind == "assets_py_header":
        _write_file(
            tmp_path / "assets" / "etl" / "load.py",
            '"""@bruin\nname: etl.load\n@bruin"""\nprint(1)\n',
        )
    elif setup_kind == "assets_r_header":
        _write_file(
            tmp_path / "assets" / "analytics" / "metrics.r",
            '"@bruin\nname: analytics.metrics\ntype: r\n@bruin"\ncat(1)\n',
        )

    assert detect_provider(tmp_path) == expected
    assert isinstance(get_adapter("bruin"), BruinAdapter)
    assert BruinAdapter().is_applicable(tmp_path) is True


def test_detect_provider_bruin_conflict_with_dbt(tmp_path: Path) -> None:
    _write_file(tmp_path / "dbt_project.yml", "name: demo\n")
    _write_file(tmp_path / ".bruin.yml", "environments: {}\n")
    with pytest.raises(TffProviderError, match="Multiple pipeline configuration files"):
        detect_provider(tmp_path)


def test_bruin_adapter_diagnostics(tmp_path: Path) -> None:
    adapter = BruinAdapter()
    missing_rows = dict(adapter.get_diagnostic_files(tmp_path))
    assert any("missing" in v for v in missing_rows.values())

    _write_file(tmp_path / ".bruin.yml", "environments: {}\n")
    _write_file(tmp_path / "p1" / "pipeline.yml", "name: p1\n")
    _write_file(tmp_path / "p2" / "pipeline.yaml", "name: p2\n")
    p_dirs = _discover_pipeline_dirs(tmp_path)
    assert len(p_dirs) == 2

    rows = adapter.get_diagnostic_files([tmp_path / "p1", tmp_path / "p2"])
    assert any("pipeline.yml" in lbl and "found" in val for lbl, val in rows)
    assert any("pipeline.yaml" in lbl and "found" in val for lbl, val in rows)


def test_bruin_static_loading_all_asset_types_and_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", "1")
    _write_file(tmp_path / ".bruin.yml", "environments: {}\n")
    _write_file(
        tmp_path / "pipeline.yml",
        "name: analytics\ndefault:\n  type: bq.sql\ndefault_connections:\n  google_cloud_platform: prod\n",
    )
    _write_file(
        tmp_path / "assets" / "sources" / "raw_users.asset.yml",
        "name: raw.users\ntype: ingestr\nparameters:\n  source_table: users\n",
    )
    _write_file(
        tmp_path / "assets" / "sources" / "empty.asset.yaml",
        "# empty yaml\n",
    )
    _write_file(
        tmp_path / "assets" / "staging" / "stg_users.sql",
        """/* @bruin
name: staging.stg_users
owner: data-eng
description: Staged users
meta:
  tier: silver
materialization:
  type: view
depends:
  - raw.users
columns:
  - name: user_id
    type: INTEGER
    primary_key: true
    checks:
      - name: not_null
      - name: unique
  - name: email
    type: STRING
@bruin */
SELECT user_id, email FROM raw.users
""",
    )
    _write_file(
        tmp_path / "assets" / "staging" / "unannotated.sql",
        "SELECT 1 AS x\n",
    )
    _write_file(
        tmp_path / "assets" / "marts" / "finance" / "finance_ltv.py",
        '''""" @bruin
name: marts.finance_ltv
type: python
owner: fin-team
description: Customer LTV model
depends:
  - stg_users
columns:
  - name: user_id
    type: INTEGER
    primary_key: true
    checks:
      - name: not_null
      - name: unique
@bruin """

def materialize():
    return None
''',
    )
    _write_file(
        tmp_path / "assets" / "marts" / "finance" / "helper.py",
        "def helper():\n    return 1\n",
    )
    _write_file(
        tmp_path / "fitness_functions.yaml",
        """version: 1
layers:
  order: [sources, staging, marts]
checks:
  layer_integrity:
    enabled: true
  dependency_graph:
    enabled: true
rules:
  ban_select_star:
    enabled: true
  sql_complexity:
    enabled: true
  classification_macros:
    enabled: true
    columns:
      segment: "@segment"
  environment_agnostic_references:
    enabled: true
  metadata:
    owner: true
    description: true
    grain: true
    not_null: true
    unique_values: true
""",
    )

    models = BruinAdapter().load_models(tmp_path)
    assert set(models) == {"raw.users", "staging.stg_users", "staging.unannotated", "marts.finance_ltv"}
    assert models["raw.users"].is_external is True
    assert models["raw.users"].is_symbolic is True
    assert models["staging.stg_users"].dialect == "bigquery"
    assert models["staging.stg_users"].materialized == "view"
    assert models["marts.finance_ltv"].is_external is False
    assert models["marts.finance_ltv"].is_symbolic is False
    assert models["marts.finance_ltv"].depends_on == {"staging.stg_users"}
    assert models["marts.finance_ltv"].ast is None

    # Non-SQL python asset must be skipped cleanly by SQL-only rules while evaluated by metadata rules
    cfg = load_fitness_config(tmp_path)
    for rule_cls in (
        SqlComplexity,
        ClassificationMacros,
        EnvironmentAgnosticReferences,
        NoMissingOwner,
        NoMissingDescription,
        NoMissingGrain,
        NoMissingNotNull,
        NoMissingUniqueValues,
    ):
        assert rule_cls(cfg).check_model(models["marts.finance_ltv"]) is None

    findings, count, selected = BruinAdapter().run_checks(
        [tmp_path],
        cfg,
        scoped_models={"staging.stg_users", "marts.finance_ltv"},
        chunk_size=2,
    )
    assert count == 2
    assert "layer_integrity" in selected
    assert not any(f.model == "marts.finance_ltv" and f.check == "rule_execution_error" for f in findings)

    # Full run counts non-external, non-symbolic models (3: stg_users, staging.unannotated, finance_ltv)
    full_findings, full_count, _ = run_all_checks(project_root=tmp_path)
    assert full_count == 3
    assert any(f.model == "staging.unannotated" and f.check == "nomissingowner" for f in full_findings)


def test_bruin_manifest_tier1_and_errors(tmp_path: Path) -> None:
    manifest_data = {
        "name": "demo",
        "default_connections": {"duckdb": "local"},
        "assets": [
            {
                "name": "mart.orders",
                "type": "duckdb.sql",
                "owner": "analytics",
                "description": "Orders mart",
                "definition_file": {"path": "assets/marts/orders.sql"},
                "executable_file": {
                    "path": "assets/marts/orders.sql",
                    "content": "/* @bruin\nname: mart.orders\n@bruin */\nSELECT 1 AS order_id\n",
                },
                "upstreams": [{"value": "raw.orders"}],
            },
            {
                "name": "mart.fallback",
                "type": "duckdb.sql",
            },
        ],
    }
    _write_file(tmp_path / "parsed.json", json.dumps(manifest_data))
    models = load_bruin_models(tmp_path, manifest_path="parsed.json")
    assert "mart.orders" in models
    assert models["mart.orders"].depends_on == {"raw.orders"}
    assert "mart.fallback" in models

    # List of pipelines + non-list assets + disk SQL fallback
    sql_file = _write_file(
        tmp_path / "assets" / "marts" / "disk_model.sql",
        "/* @bruin\nname: mart.disk\n@bruin */\nSELECT 2 AS id\n",
    )
    list_models = _parse_pipeline_json(
        [
            "ignored",
            {"assets": "not_a_list"},
            {
                "assets": [
                    "ignored",
                    {
                        "name": "mart.disk",
                        "type": "duckdb.sql",
                        "definition_file": {"path": str(sql_file)},
                    },
                ]
            },
        ],
        tmp_path,
    )
    assert "mart.disk" in list_models
    assert "SELECT 2 AS id" in (list_models["mart.disk"].query or "")

    # Error branches for explicit --manifest
    with pytest.raises(TffManifestNotFoundError):
        load_bruin_models(tmp_path, manifest_path=tmp_path / "missing.json")
    dir_path = tmp_path / "adir"
    dir_path.mkdir()
    with pytest.raises(TffManifestError):
        load_bruin_models(tmp_path, manifest_path=dir_path)
    bad_json = _write_file(tmp_path / "bad.json", "{not-json")
    with pytest.raises(TffManifestError):
        load_bruin_models(tmp_path, manifest_path=bad_json)
    with patch.object(Path, "read_text", side_effect=OSError("read error")):
        with pytest.raises(TffManifestError):
            load_bruin_models(tmp_path, manifest_path=bad_json)
    with patch("tff.bruin.manifest._parse_pipeline_json", side_effect=TffManifestError("boom", provider="bruin")):
        with pytest.raises(TffManifestError, match="boom"):
            load_bruin_models(tmp_path, manifest_path="parsed.json")


def test_bruin_no_pipeline_yml_skips_unannotated_sql(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", "1")
    _write_file(tmp_path / "assets" / "plain.sql", "SELECT 1 AS x\n")
    _write_file(
        tmp_path / "assets" / "annotated.sql",
        "/* @bruin\nname: annotated\n@bruin */\nSELECT 2 AS y\n",
    )
    _write_file(tmp_path / "assets" / "script.py", "print(1)\n")
    models = load_bruin_models(tmp_path)
    assert set(models) == {"annotated"}

    with patch("tff.bruin.manifest.read_file_safe", return_value=None):
        assert load_bruin_models(tmp_path) == {}


def test_bruin_tier2_cli_compilation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", raising=False)
    _write_file(tmp_path / "pipeline.yml", "name: cli_demo\n")

    cli_payload = {
        "name": "cli_demo",
        "assets": [
            {
                "name": "staging.stg_cli",
                "type": "duckdb.sql",
                "executable_file": {
                    "path": "assets/staging/stg_cli.sql",
                    "content": "SELECT 1 AS id",
                },
            }
        ],
    }

    with patch("shutil.which", return_value="/usr/local/bin/bruin"), patch(
        "subprocess.run",
        return_value=MagicMock(returncode=0, stdout=json.dumps(cli_payload)),
    ):
        models = load_bruin_models(tmp_path)
        assert "staging.stg_cli" in models

    # CLI parse error falls back to Tier 3 gracefully
    _write_file(
        tmp_path / "assets" / "staging" / "stg_local.sql",
        "/* @bruin\nname: staging.stg_local\n@bruin */\nSELECT 1 AS id\n",
    )
    with patch("shutil.which", return_value="/usr/local/bin/bruin"), patch(
        "subprocess.run",
        return_value=MagicMock(returncode=0, stdout=json.dumps(cli_payload)),
    ), patch("tff.bruin.manifest._parse_pipeline_json", side_effect=ValueError("bad shape")):
        fallback_models = load_bruin_models(tmp_path)
        assert "staging.stg_local" in fallback_models

    # CLI failure falls back to Tier 3 gracefully
    with patch("shutil.which", return_value="/usr/local/bin/bruin"), patch(
        "subprocess.run", side_effect=RuntimeError("boom")
    ):
        assert _compile_via_cli(tmp_path) is None

    with patch("shutil.which", return_value=None):
        assert _compile_via_cli(tmp_path) is None


@pytest.mark.parametrize(
    ("mode", "expected_cli_called"),
    [
        ("safe_mode_pin", False),
        ("env_1", False),
        ("env_true", False),
        ("disable_env", False),
        ("env_0", True),
    ],
)
def test_bruin_safe_mode_blocks_cli_and_falls_back_to_static(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    expected_cli_called: bool,
) -> None:
    monkeypatch.delenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", raising=False)
    monkeypatch.delenv("TFF_SAFE_MODE", raising=False)
    _write_file(tmp_path / "pipeline.yml", "name: safe_demo\n")
    _write_file(
        tmp_path / "assets" / "staging" / "stg_local.sql",
        "/* @bruin\nname: staging.stg_local\n@bruin */\nSELECT 1 AS id\n",
    )

    cli_payload = {
        "name": "safe_demo",
        "assets": [
            {
                "name": "staging.stg_cli",
                "type": "duckdb.sql",
                "executable_file": {
                    "path": "assets/staging/stg_cli.sql",
                    "content": "SELECT 1 AS id",
                },
            }
        ],
    }

    ctx = nullcontext()
    if mode == "safe_mode_pin":
        ctx = safe_mode_env(True)
    elif mode == "env_1":
        monkeypatch.setenv("TFF_SAFE_MODE", "1")
    elif mode == "env_true":
        monkeypatch.setenv("TFF_SAFE_MODE", "true")
    elif mode == "disable_env":
        monkeypatch.setenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", "1")
    elif mode == "env_0":
        monkeypatch.setenv("TFF_SAFE_MODE", "0")

    with (
        ctx,
        patch("tff.bruin.manifest.shutil.which", return_value="/usr/local/bin/bruin"),
        patch(
            "tff.bruin.manifest.subprocess.run",
            return_value=MagicMock(returncode=0, stdout=json.dumps(cli_payload)),
        ) as mock_run,
    ):
        models = load_bruin_models(tmp_path)
        if expected_cli_called:
            mock_run.assert_called_once()
            assert "staging.stg_cli" in models
        else:
            mock_run.assert_not_called()
            assert _compile_via_cli(tmp_path) is None
            assert "staging.stg_local" in models
            assert "staging.stg_cli" not in models


def test_bruin_multi_project_loading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", "1")
    p1 = tmp_path / "p1"
    p2 = tmp_path / "p2"
    _write_file(p1 / "pipeline.yml", "name: p1\n")
    _write_file(p2 / "pipeline.yml", "name: p2\n")
    _write_file(
        p1 / "assets" / "staging" / "stg_a.sql",
        "/* @bruin\nname: staging.stg_a\n@bruin */\nSELECT 1 AS id\n",
    )
    _write_file(
        p2 / "assets" / "marts" / "fct_b.sql",
        "/* @bruin\nname: marts.fct_b\ndepends:\n  - stg_a\n@bruin */\nSELECT 1 AS id\n",
    )

    single_seq = load_bruin_models([p1])
    assert set(single_seq) == {"staging.stg_a"}

    merged = load_bruin_models([p1, p2])
    assert set(merged) == {"staging.stg_a", "marts.fct_b"}
    assert merged["marts.fct_b"].depends_on == {"staging.stg_a"}


@pytest.mark.parametrize(
    "mode",
    ["multi_pipeline_static", "multi_pipeline_cli", "multi_root"],
)
def test_bruin_cross_pipeline_collision_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    p1 = tmp_path / "p1"
    p2 = tmp_path / "p2"
    _write_file(p1 / "pipeline.yml", "name: p1\n")
    _write_file(p2 / "pipeline.yml", "name: p2\n")
    _write_file(p1 / "assets" / "users.sql", "SELECT 1\n")
    _write_file(p2 / "assets" / "users.sql", "SELECT 2\n")

    if mode == "multi_pipeline_static":
        monkeypatch.setenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", "1")
        models = load_bruin_models(tmp_path)
        assert set(models) == {"users", "users (p2/assets/users.sql)"}
    elif mode == "multi_pipeline_cli":
        monkeypatch.delenv("TFF_SAFE_MODE", raising=False)
        monkeypatch.delenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", raising=False)

        def _fake_run(_cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs["cwd"]))
            sql = "SELECT 1" if cwd == p1 else "SELECT 2"
            payload = {
                "assets": [
                    {
                        "name": "users",
                        "type": "duckdb.sql",
                        "definition_file": {"path": "assets/users.sql"},
                        "executable_file": {"path": "assets/users.sql", "content": sql},
                    }
                ]
            }
            return MagicMock(returncode=0, stdout=json.dumps(payload))

        with (
            patch("tff.bruin.manifest.shutil.which", return_value="/usr/local/bin/bruin"),
            patch("tff.bruin.manifest.subprocess.run", side_effect=_fake_run),
        ):
            models = load_bruin_models(tmp_path)
        assert set(models) == {"users", "users (p2/assets/users.sql)"}
    else:
        monkeypatch.setenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", "1")
        models = load_bruin_models([p1, p2])
        assert set(models) == {"users", f"users ({(p2 / 'assets' / 'users.sql').resolve()})"}

    assert {m.query for m in models.values()} == {"SELECT 1", "SELECT 2"}


@pytest.mark.parametrize(
    ("case", "expected_keys", "expected_queries"),
    [
        ("empty_model_path", {"dup", "dup (dup)", "dup (dup) #2", "dup (dup) #3"}, {"SELECT 1", "SELECT 2", "SELECT 3", "SELECT 4"}),
        ("out_of_root_same_basename", {"dup", "dup (shared.sql)", "dup (shared.sql) #2", "dup (shared.sql) #3"}, {"SELECT 1", "SELECT 2", "SELECT 3", "SELECT 4"}),
        ("parse_pipeline_json_out_of_root", {"dup", "dup (dup.sql)", "dup (dup.sql) #2"}, {"SELECT 1", "SELECT 2", "SELECT 3"}),
        ("windows_rel_posix_sep", {"dup", "dup (assets/sub/dup.sql)", "dup (assets/sub/dup.sql) #2"}, {"SELECT 1", "SELECT 2", "SELECT 3"}),
    ],
)
def test_bruin_repeated_disambiguated_key_collisions(
    tmp_path: Path,
    case: str,
    expected_keys: set[str],
    expected_queries: set[str],
) -> None:
    project_root = tmp_path / "project"
    models: dict = {}
    if case == "empty_model_path":
        for idx in range(1, 5):
            _merge_models(models, {"dup": _make_model(name="dup", path="", query=f"SELECT {idx}")}, base_dir=project_root)
    elif case == "out_of_root_same_basename":
        for idx in range(1, 5):
            _register_model(models, _make_model(name="dup", query=f"SELECT {idx}"), tmp_path / f"ext_{idx}" / "shared.sql", base_dir=project_root)
    elif case == "parse_pipeline_json_out_of_root":
        assets = [
            {"name": "dup", "type": "duckdb.sql", "executable_file": {"path": f"../ext_{idx}/dup.sql", "content": f"SELECT {idx}"}}
            for idx in range(1, 4)
        ]
        models = _parse_pipeline_json({"assets": assets}, project_root)
    else:
        for idx in range(1, 4):
            _register_model(
                models,
                _make_model(name="dup", query=f"SELECT {idx}"),
                PureWindowsPath(r"C:\proj\assets\sub\dup.sql"),  # type: ignore[arg-type]
                resolved_file=PureWindowsPath(r"C:\proj\assets\sub\dup.sql"),  # type: ignore[arg-type]
                resolved_base_dir=PureWindowsPath(r"C:\proj"),  # type: ignore[arg-type]
            )
    assert set(models) == expected_keys
    assert {m.query for m in models.values()} == expected_queries


@pytest.mark.parametrize(
    ("content", "new_stem", "expected_snippet"),
    [
        (
            "/* @bruin\nname: marts.old_orders\ntype: duckdb.sql\n@bruin */\nSELECT 1\n",
            "orders",
            "name: marts.orders",
        ),
        (
            '""" @bruin\nname: marts.old_py\ntype: python\n@bruin """\npass\n',
            "new_py",
            "name: marts.new_py",
        ),
        (
            "''' @bruin\nname: old_py\n@bruin '''\npass\n",
            "new_py",
            "name: new_py",
        ),
        (
            '"@bruin\nname: analytics.old_r\ntype: r\n@bruin"\ncat(1)\n',
            "new_r",
            "name: analytics.new_r",
        ),
        (
            "'@bruin\nname: old_r\ntype: r\n@bruin'\ncat(1)\n",
            "new_r",
            "name: new_r",
        ),
        (
            "name: raw.old_ingestr\ntype: ingestr\n",
            "players",
            "name: raw.players",
        ),
        (
            "/* @bruin\nname: marts.same_name\n@bruin */\nSELECT 1\n",
            "same_name",
            "name: marts.same_name",
        ),
        (
            "/* @bruin\ntype: duckdb.sql\n@bruin */\nSELECT 1\n",
            "no_name",
            "type: duckdb.sql",
        ),
    ],
)
def test_sync_bruin_model_name(
    content: str, new_stem: str, expected_snippet: str
) -> None:
    updated = sync_bruin_model_name(content, new_stem)
    assert expected_snippet in updated


def test_bruin_filename_rule_and_autofix(tmp_path: Path) -> None:
    sql_path = _write_file(
        tmp_path / "assets" / "marts" / "orders.sql",
        "/* @bruin\nname: marts.wrong_orders\ntype: duckdb.sql\n@bruin */\nSELECT 1 AS id\n",
    )
    yml_path = _write_file(
        tmp_path / "assets" / "sources" / "players.asset.yml",
        "name: raw.wrong_players\ntype: ingestr\n",
    )
    cfg = FitnessFunctionsConfig()
    rule = FilenameEqualsModelname(cfg)

    sql_model = _make_model(name="marts.wrong_orders", path=str(sql_path), provider="bruin")
    yml_model = _make_model(
        name="raw.wrong_players", path=str(yml_path), provider="bruin", is_symbolic=False
    )
    assert rule.check_model(sql_model) is not None
    assert rule.check_model(yml_model) is not None

    findings = [
        _make_finding(check="filenameequalsmodelname", model="marts.wrong_orders", path=str(sql_path)),
        _make_finding(check="filenameequalsmodelname", model="raw.wrong_players", path=str(yml_path)),
    ]
    logs = apply_autofixes(
        tmp_path,
        provider="bruin",
        findings=findings,
        models={"marts.wrong_orders": sql_model, "raw.wrong_players": yml_model},
        config=cfg,
    )
    assert len(logs) == 2
    assert "name: marts.orders" in sql_path.read_text(encoding="utf-8")
    assert "name: raw.players" in yml_path.read_text(encoding="utf-8")


def test_cli_bruin_info_and_explain(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_file(tmp_path / ".bruin.yml", "environments: {}\n")
    _write_file(tmp_path / "pipeline.yml", "name: info_demo\n")

    assert _format_provider_status_display("bruin") == "bruin [dim](core)[/dim]"

    check_def = registry.get("ban_select_star")
    assert check_def is not None
    _explain_single_check(check_def)
    capsys.readouterr()

    rc = main(["info", "--project", str(tmp_path), "--all-adapters", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["provider"] == "bruin"
    assert payload["adapters"]["bruin"] == "core"


def test_bruin_r_assets_default_names_and_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TFF_DISABLE_BRUIN_CLI_COMPILATION", "1")
    _write_file(tmp_path / "pipeline.yml", "name: r_and_schema_demo\n")
    _write_file(
        tmp_path / "assets" / "basic" / "analysis.r",
        '"@bruin\nname: basic_stats\ntype: r\n@bruin"\ncat(1)\n',
    )
    _write_file(
        tmp_path / "assets" / "basic" / "helper.r",
        "# plain R helper without header\nx <- 1\n",
    )
    _write_file(
        tmp_path / "assets" / "frankfurter_raw" / "currencies.asset.yml",
        "type: ingestr\n",
    )
    _write_file(
        tmp_path / "assets" / "top_level.sql",
        "SELECT 1 AS id\n",
    )
    _write_file(
        tmp_path / "assets" / "staging" / "dup_a.sql",
        "/* @bruin\nname: TODO_DUP\n@bruin */\nSELECT 1 AS a\n",
    )
    _write_file(
        tmp_path / "assets" / "staging" / "dup_b.sql",
        "/* @bruin\nname: TODO_DUP\n@bruin */\nSELECT 2 AS b\n",
    )

    models = load_bruin_models(tmp_path)
    assert "basic_stats" in models
    assert "frankfurter_raw.currencies" in models
    assert "top_level" in models
    assert "TODO_DUP" in models
    assert "TODO_DUP (assets/staging/dup_b.sql)" in models

    assert _default_asset_name(Path("/outside/other.sql"), tmp_path) == "other"
    assert _default_asset_name(Path("/outside/other.sql")) == "other"

    mapped: dict = {}
    m1 = _make_model(name="dup", path=str(tmp_path / "assets" / "a.sql"))
    m2 = _make_model(name="dup", path="/outside/b.sql")
    _register_model(mapped, m1, tmp_path / "assets" / "a.sql", base_dir=tmp_path)
    _register_model(mapped, m2, Path("/outside/b.sql"), base_dir=tmp_path)
    assert set(mapped) == {"dup", "dup (b.sql)"}


@pytest.mark.parametrize(
    ("query", "depends_on", "expect_violation"),
    [
        ("SELECT * FROM staging.stg_orders", {"staging.stg_orders"}, False),
        ("SELECT * FROM prod.raw_orders", {"staging.stg_orders"}, True),
    ],
)
def test_bruin_env_agnostic_allows_declared_deps(
    query: str, depends_on: set[str], expect_violation: bool
) -> None:
    cfg = FitnessFunctionsConfig()
    model = _make_model(
        name="reports.order_summary",
        path="assets/reports/order_summary.sql",
        dialect="duckdb",
        provider="bruin",
        query=query,
        raw_code=query,
        depends_on=depends_on,
    )
    violation = EnvironmentAgnosticReferences(cfg).check_model(model)
    assert (violation is not None) is expect_violation


def test_bruin_filename_skips_asset_entrypoint_and_cov_skips_jinja_placeholder() -> None:
    cfg = FitnessFunctionsConfig()
    rule = FilenameEqualsModelname(cfg)
    entrypoint = _make_model(
        name="myschema.my_python_asset_311",
        path="assets/python311/asset.py",
        provider="bruin",
    )
    assert rule.check_model(entrypoint) is None

    m1 = _make_model(
        name="staging.trips_summary",
        path="assets/staging/trips_summary.sql",
        provider="bruin",
        query=clean_jinja_for_parsing(
            "SELECT * FROM raw.trips WHERE dt >= '{{ start_datetime }}' AND src = 'yellow_cab'",
            provider="bruin",
        ),
    )
    m2 = _make_model(
        name="reports.report_trips_monthly",
        path="assets/reports/report_trips_monthly.sql",
        provider="bruin",
        query=clean_jinja_for_parsing(
            "SELECT * FROM staging.trips_summary WHERE dt >= '{{ end_datetime }}' AND src = 'yellow_cab'",
            provider="bruin",
        ),
    )
    findings = collect_connascence_of_value_findings(
        {m1.name: m1, m2.name: m2},
        cfg,
    )
    messages = [f.message for f in findings]
    assert not any("__jinja_var__" in msg for msg in messages)
    assert any("yellow_cab" in msg for msg in messages)


@pytest.mark.parametrize(
    ("asset_override", "expected_query", "expect_warning", "expect_in_tree_path"),
    [
        ({"definition_file": {"path": "../outside.sql"}}, "", True, False),
        ({"executable_file": {"path": "{outside}"}}, "", True, False),
        ({"path": "assets/link.sql"}, "", True, False),
        ({"name": "../../outside"}, "", True, False),
        ({"path": "assets/inside.sql"}, "SELECT 1 AS ok", False, True),
        ({"executable_file": {"path": "../outside.sql", "content": "SELECT 42"}}, "SELECT 42", False, False),
        ({"type": "python", "definition_file": {"path": "../outside.py"}}, "", False, False),
    ],
)
def test_parse_pipeline_json_bounds_disk_reads(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    asset_override: dict,
    expected_query: str,
    expect_warning: bool,
    expect_in_tree_path: bool,
) -> None:
    project_root = tmp_path / "project"
    outside_sql = _write_file(tmp_path / "outside.sql", "SELECT 99 AS secret\n")
    inside_sql = _write_file(project_root / "assets" / "inside.sql", "SELECT 1 AS ok\n")
    (project_root / "assets" / "link.sql").symlink_to(outside_sql)

    asset = {"name": "mart.test", "type": "duckdb.sql", **asset_override}
    if "executable_file" in asset and asset["executable_file"]["path"] == "{outside}":
        asset["executable_file"] = {"path": str(outside_sql)}

    with caplog.at_level("WARNING", logger="tff.bruin.manifest"):
        models = _parse_pipeline_json({"assets": [asset]}, project_root)

    model = models[asset["name"]]
    assert model.query == expected_query
    assert model.path == (str(inside_sql.resolve()) if expect_in_tree_path else "")
    assert any("outside project root" in r.message for r in caplog.records) is expect_warning


@pytest.mark.parametrize(
    ("case", "ext", "body"),
    [
        ("outside_file", ".sql", "/* @bruin\nname: ext_sql\n@bruin */\nSELECT 99\n"),
        ("outside_file", ".py", '""" @bruin\nname: ext_py\n@bruin """\nprint(1)\n'),
        ("outside_file", ".r", '"@bruin\nname: ext_r\n@bruin"\nprint(1)\n'),
        ("outside_file", ".asset.yml", "name: ext_yml\ntype: ingestr\n"),
        ("outside_file", ".asset.yaml", "name: ext_yaml\ntype: seed\n"),
        ("outside_dir", ".sql", "/* @bruin\nname: ext_dir\n@bruin */\nSELECT 99\n"),
        ("inside_file", ".sql", "/* @bruin\nname: in_link\n@bruin */\nSELECT 1\n"),
    ],
)
def test_load_pipeline_from_sources_bounds_symlinks(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    case: str,
    ext: str,
    body: str,
) -> None:
    pipeline_dir = tmp_path / "pipeline"
    _write_file(pipeline_dir / "pipeline.yml", "name: demo\n")
    outside_dir = tmp_path / "outside"
    if case == "outside_dir":
        _write_file(outside_dir / f"secret{ext}", body)
        (pipeline_dir / "assets").symlink_to(outside_dir)
    elif case == "outside_file":
        target = _write_file(outside_dir / f"secret{ext}", body)
        (pipeline_dir / "assets").mkdir(parents=True)
        (pipeline_dir / "assets" / f"link{ext}").symlink_to(target)
    else:
        target = _write_file(pipeline_dir / "shared" / f"real{ext}", body)
        (pipeline_dir / "assets").mkdir(parents=True)
        (pipeline_dir / "assets" / f"link{ext}").symlink_to(target)

    with caplog.at_level("WARNING", logger="tff.bruin.manifest"):
        models = _load_pipeline_from_sources(pipeline_dir)

    if case == "inside_file":
        assert "in_link" in models
        assert Path(models["in_link"].path).is_relative_to(pipeline_dir.resolve())
        assert not any("outside pipeline directory" in r.message for r in caplog.records)
    else:
        assert models == {}
        assert any("outside pipeline directory" in r.message for r in caplog.records)


def _spy_fs(
    monkeypatch: pytest.MonkeyPatch,
    assets_dir: Path,
) -> tuple[list[Path], list[Path], list[Path | str | None]]:
    import tff.bruin.manifest as manifest_mod

    resolved_calls: list[Path] = []
    assets_is_dir_calls: list[Path] = []
    read_calls: list[Path | str | None] = []
    orig_resolve, orig_is_dir, orig_read = Path.resolve, Path.is_dir, manifest_mod.read_file_safe

    def _resolve(self: Path, strict: bool = False) -> Path:
        resolved_calls.append(self)
        return orig_resolve(self, strict=strict)

    def _is_dir(self: Path) -> bool:
        if self == assets_dir:
            assets_is_dir_calls.append(self)
        return orig_is_dir(self)

    def _read(file_path: str | Path | None, *args: object, **kwargs: object) -> str | None:
        read_calls.append(file_path)
        return orig_read(file_path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "resolve", _resolve)
    monkeypatch.setattr(Path, "is_dir", _is_dir)
    monkeypatch.setattr(manifest_mod, "read_file_safe", _read)
    return resolved_calls, assets_is_dir_calls, read_calls


def _spy_config_is_file(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    config_is_file_calls: list[Path] = []
    orig_is_file = Path.is_file

    def _is_file(self: Path) -> bool:
        if self.name in ("pipeline.yml", "pipeline.yaml"):
            config_is_file_calls.append(self)
        return orig_is_file(self)

    monkeypatch.setattr(Path, "is_file", _is_file)
    return config_is_file_calls


def test_parse_pipeline_json_resolves_once_and_reads_resolved_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = tmp_path / "project"
    inside_sql = _write_file(project_root / "assets" / "inside.sql", "SELECT 1 AS ok\n")
    link_inside = project_root / "assets" / "link_inside.sql"
    link_inside.symlink_to(inside_sql)
    unnamed_a = _write_file(project_root / "assets" / "staging" / "unnamed_a.sql", "SELECT 2 AS a\n")
    unnamed_b = _write_file(project_root / "assets" / "staging" / "unnamed_b.sql", "SELECT 3 AS b\n")
    resolved_root = project_root.resolve()
    resolved_target, resolved_a, resolved_b = inside_sql.resolve(), unnamed_a.resolve(), unnamed_b.resolve()

    resolved_calls, assets_is_dir_calls, read_calls = _spy_fs(monkeypatch, resolved_root / "assets")
    models = _parse_pipeline_json(
        {
            "assets": [
                {"name": "dup", "type": "duckdb.sql", "path": "assets/inside.sql"},
                {"name": "dup", "type": "duckdb.sql", "path": "assets/link_inside.sql"},
                {"type": "duckdb.sql", "path": "assets/staging/unnamed_a.sql"},
                {"type": "duckdb.sql", "path": "assets/staging/unnamed_b.sql"},
            ]
        },
        project_root,
    )

    assert set(models) == {"dup", "dup (assets/inside.sql)", "staging.unnamed_a", "staging.unnamed_b"}
    assert models["dup"].query == "SELECT 1 AS ok" and models["dup"].path == str(resolved_target)
    assert models["dup (assets/inside.sql)"].query == "SELECT 1 AS ok"
    assert models["dup (assets/inside.sql)"].path == str(resolved_target)
    assert models["staging.unnamed_a"].query == "SELECT 2 AS a"
    assert models["staging.unnamed_b"].query == "SELECT 3 AS b"
    assert read_calls == [resolved_target, resolved_target, resolved_a, resolved_b]
    assert assets_is_dir_calls == [resolved_root / "assets"]
    assert resolved_calls == [
        project_root,
        resolved_root / "assets",
        project_root / "assets" / "inside.sql",
        link_inside,
        project_root / "assets" / "staging" / "unnamed_a.sql",
        project_root / "assets" / "staging" / "unnamed_b.sql",
    ]


def test_load_pipeline_from_sources_resolves_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline_dir = tmp_path / "pipeline"
    _write_file(pipeline_dir / "pipeline.yml", "name: demo\n")
    dup_a = _write_file(pipeline_dir / "assets" / "dup_a.sql", "/* @bruin\nname: dup\n@bruin */\nSELECT 1\n")
    (pipeline_dir / "assets" / "dup_link.sql").symlink_to(dup_a)
    unnamed_a = _write_file(pipeline_dir / "assets" / "staging" / "unnamed_a.sql", "SELECT 2\n")
    unnamed_b = _write_file(pipeline_dir / "assets" / "staging" / "unnamed_b.sql", "SELECT 3\n")
    resolved_pipeline = pipeline_dir.resolve()
    resolved_assets = (pipeline_dir / "assets").resolve()
    resolved_dup_a, resolved_a, resolved_b = dup_a.resolve(), unnamed_a.resolve(), unnamed_b.resolve()

    config_is_file_calls = _spy_config_is_file(monkeypatch)
    resolved_calls, assets_is_dir_calls, read_calls = _spy_fs(monkeypatch, resolved_pipeline / "assets")
    models = _load_pipeline_from_sources(pipeline_dir)

    assert set(models) == {"dup", "dup (assets/dup_a.sql)", "staging.unnamed_a", "staging.unnamed_b"}
    assert read_calls == [resolved_dup_a, resolved_dup_a, resolved_a, resolved_b]
    assert assets_is_dir_calls == [resolved_pipeline / "assets"]
    assert config_is_file_calls == [pipeline_dir / "pipeline.yml"]
    assert resolved_calls == [
        pipeline_dir,
        pipeline_dir / "pipeline.yml",
        resolved_pipeline / "assets",
        resolved_assets / "dup_a.sql",
        resolved_assets / "dup_link.sql",
        resolved_assets / "staging" / "unnamed_a.sql",
        resolved_assets / "staging" / "unnamed_b.sql",
    ]


@pytest.mark.parametrize(
    ("config_filename", "expected_models", "expected_checked_names"),
    [
        ("pipeline.yml", {"annotated", "staging.plain_a", "staging.plain_b"}, ["pipeline.yml"]),
        ("pipeline.yaml", {"annotated", "staging.plain_a", "staging.plain_b"}, ["pipeline.yml", "pipeline.yaml"]),
        (None, {"annotated"}, ["pipeline.yml", "pipeline.yaml"]),
    ],
)
def test_load_pipeline_from_sources_checks_pipeline_config_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    config_filename: str | None,
    expected_models: set[str],
    expected_checked_names: list[str],
) -> None:
    pipeline_dir = tmp_path / "pipeline"
    if config_filename is not None:
        _write_file(pipeline_dir / config_filename, "name: demo\n")
    _write_file(
        pipeline_dir / "assets" / "annotated.sql",
        "/* @bruin\nname: annotated\n@bruin */\nSELECT 1\n",
    )
    _write_file(pipeline_dir / "assets" / "staging" / "plain_a.sql", "SELECT 2\n")
    _write_file(pipeline_dir / "assets" / "staging" / "plain_b.sql", "SELECT 3\n")

    config_is_file_calls = _spy_config_is_file(monkeypatch)
    models = _load_pipeline_from_sources(pipeline_dir)

    assert set(models) == expected_models
    assert config_is_file_calls == [pipeline_dir / name for name in expected_checked_names]


@pytest.mark.parametrize(
    ("filename", "mode", "expect_settings", "expect_headerless", "expect_warning_substr"),
    [
        ("pipeline.yml", "outside", False, False, "outside pipeline directory"),
        ("pipeline.yaml", "outside", False, False, "outside pipeline directory"),
        ("pipeline.yml", "loop", False, False, "failed to resolve path"),
        ("pipeline.yml", "broken_inside", False, False, None),
        ("pipeline.yml", "empty", False, True, None),
        ("pipeline.yml", "inside", True, True, None),
        ("pipeline.yaml", "inside", True, True, None),
    ],
)
def test_load_pipeline_settings_bounds_symlinks(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    filename: str,
    mode: str,
    expect_settings: bool,
    expect_headerless: bool,
    expect_warning_substr: str | None,
) -> None:
    pipeline_dir = tmp_path / "pipeline"
    _write_file(pipeline_dir / "assets" / "m.sql", "/* @bruin\nname: m\n@bruin */\nSELECT 1 AS id\n")
    _write_file(pipeline_dir / "assets" / "headerless.sql", "SELECT 2 AS h\n")
    cfg_yaml = "default_connections:\n  google_cloud_platform: prod\n"
    if mode == "outside":
        target = _write_file(tmp_path / "outside.yml", cfg_yaml)
        (pipeline_dir / filename).symlink_to(target)
    elif mode == "loop":
        p_yml = pipeline_dir / "pipeline.yml"
        p_yaml = pipeline_dir / "pipeline.yaml"
        p_yml.symlink_to(p_yaml)
        p_yaml.symlink_to(p_yml)
    elif mode == "broken_inside":
        (pipeline_dir / filename).symlink_to(pipeline_dir / "config" / "missing.yml")
    elif mode == "empty":
        _write_file(pipeline_dir / filename, "")
    else:
        target = _write_file(pipeline_dir / "config" / "real.yml", cfg_yaml)
        (pipeline_dir / filename).symlink_to(target)

    with caplog.at_level("WARNING", logger="tff.bruin.manifest"):
        settings = _load_pipeline_settings(pipeline_dir)
        models = _load_pipeline_from_sources(pipeline_dir)

    expected_settings = {"default_connections": {"google_cloud_platform": "prod"}} if expect_settings else {}
    assert settings == expected_settings
    assert set(models) == ({"m", "headerless"} if expect_headerless else {"m"})
    assert models["m"].dialect == ("bigquery" if expect_settings else "duckdb")
    if expect_warning_substr is None:
        assert not caplog.records
    else:
        assert any(expect_warning_substr in r.message for r in caplog.records)


@pytest.mark.parametrize(
    "case",
    [
        "static_asset_loop",
        "static_assets_dir_loop",
        "json_asset_loop",
        "json_loop_nonraising_resolve",
        "json_oserror",
    ],
)
def test_bruin_symlink_loops_and_oserror_skipped(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    pipeline_dir = tmp_path / "pipeline"
    _write_file(pipeline_dir / "pipeline.yml", "name: demo\n")
    if case != "static_assets_dir_loop":
        _write_file(pipeline_dir / "assets" / "good.sql", "/* @bruin\nname: good\n@bruin */\nSELECT 1 AS id\n")
    if case in ("static_asset_loop", "json_asset_loop", "json_loop_nonraising_resolve"):
        a = pipeline_dir / "assets" / "a.sql"
        b = pipeline_dir / "assets" / "b.sql"
        a.symlink_to(b)
        b.symlink_to(a)
        if case == "json_loop_nonraising_resolve":
            orig_resolve = Path.resolve

            def _nonraising_resolve(self: Path, strict: bool = False) -> Path:
                if self == a:
                    return self
                return orig_resolve(self, strict=strict)

            monkeypatch.setattr(Path, "resolve", _nonraising_resolve)
    elif case == "static_assets_dir_loop":
        a_dir = pipeline_dir / "assets"
        b_dir = pipeline_dir / "assets_loop"
        a_dir.symlink_to(b_dir)
        b_dir.symlink_to(a_dir)
    else:
        bad = _write_file(pipeline_dir / "assets" / "bad.sql", "SELECT 2 AS bad\n")
        orig_resolve = Path.resolve

        def _failing_resolve(self: Path, strict: bool = False) -> Path:
            if self == bad:
                raise OSError("io error")
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _failing_resolve)

    with caplog.at_level("WARNING", logger="tff.bruin.manifest"):
        if case.startswith("static_"):
            models = _load_pipeline_from_sources(pipeline_dir)
        else:
            bad_name = "a.sql" if "loop" in case else "bad.sql"
            models = _parse_pipeline_json(
                {
                    "assets": [
                        {"name": "bad", "type": "duckdb.sql", "path": f"assets/{bad_name}"},
                        {"name": "good", "type": "duckdb.sql", "path": "assets/good.sql"},
                    ]
                },
                pipeline_dir,
            )

    assert set(models) == (set() if case == "static_assets_dir_loop" else {"good"})
    assert any("failed to resolve path" in r.message for r in caplog.records)
