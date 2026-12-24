"""Tests for zero-dependency static SQLMesh parsing and fallback runner execution."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from conftest import _make_model
from tff.core.adapter import get_adapter
from tff.core.config import FitnessFunctionsConfig, safe_mode_env
from tff.core.exceptions import TffConfigError, TffDependencyError, TffFileError
from tff.sqlmesh.adapter import SQLMeshAdapter
from tff.sqlmesh.static_parser import (
    _extract_query_ast_and_deps,
    _find_closing_paren,
    _load_sqlmesh_yaml_config,
    _parse_audits,
    _parse_column_descriptions_prop,
    _parse_columns_prop,
    _parse_identifier_list,
    _parse_single_model_file,
    _split_top_level_commas,
    assert_sqlmesh_safe_mode,
    assert_static_sqlmesh_supported,
    extract_model_block,
    is_sqlmesh_installed,
    load_sqlmesh_models_static,
)


@pytest.mark.parametrize(
    "sys_val,spec_val,raise_exc,expected",
    [
        (None, None, False, False),
        (object(), None, False, True),
        ("MISSING", object(), False, True),
        ("MISSING", None, False, False),
        ("MISSING", None, True, False),
    ],
)
def test_is_sqlmesh_installed(
    monkeypatch: pytest.MonkeyPatch,
    sys_val: object,
    spec_val: object,
    raise_exc: bool,
    expected: bool,
) -> None:
    if sys_val == "MISSING":
        monkeypatch.delitem(sys.modules, "sqlmesh", raising=False)
    else:
        monkeypatch.setitem(sys.modules, "sqlmesh", sys_val)

    def fake_find_spec(_name: str) -> object:
        if raise_exc:
            raise RuntimeError("boom")
        return spec_val

    with patch.object(importlib.util, "find_spec", side_effect=fake_find_spec):
        assert is_sqlmesh_installed() is expected


@pytest.mark.parametrize(
    "filename,content,expected_msg",
    [
        ("config.py", "from sqlmesh import Config\n", "SQLMesh Python configuration"),
        ("macros/helpers.py", "def helper():\n    pass\n", "SQLMesh 'macros/'"),
        ("models/py_model.py", "def model():\n    pass\n", "SQLMesh 'models/'"),
    ],
)
def test_assert_sqlmesh_safe_mode_blocks_python(
    tmp_path: Path, filename: str, content: str, expected_msg: str
) -> None:
    target = tmp_path / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")

    with safe_mode_env(True):
        with pytest.raises(TffConfigError, match=expected_msg):
            assert_sqlmesh_safe_mode([tmp_path])

    with safe_mode_env(False):
        assert_sqlmesh_safe_mode([tmp_path])


@pytest.mark.parametrize(
    "files",
    [
        {"config.py": "config = {}\n"},
        {"config.yaml": "model_defaults:\n  dialect: duckdb\n", "macros/util.py": "x = 1\n"},
        {"config.yaml": "model_defaults:\n  dialect: duckdb\n", "models/py_m.py": "x = 1\n"},
    ],
)
def test_assert_static_sqlmesh_supported_rejects_python_runtime(
    tmp_path: Path, files: dict[str, str]
) -> None:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    with safe_mode_env(False):
        with pytest.raises(TffDependencyError, match="tff-core\\[sqlmesh\\]"):
            assert_static_sqlmesh_supported([tmp_path])


def test_load_sqlmesh_yaml_config_handles_valid_and_invalid_yaml(tmp_path: Path) -> None:
    assert _load_sqlmesh_yaml_config(tmp_path) == {}
    cfg = tmp_path / "config.yaml"
    cfg.write_text("model_defaults:\n  dialect: postgres\n", encoding="utf-8")
    assert _load_sqlmesh_yaml_config(tmp_path) == {"model_defaults": {"dialect": "postgres"}}

    cfg.write_text(":\n  - [\nbad_yaml", encoding="utf-8")
    with pytest.raises(TffConfigError, match="Failed to parse SQLMesh YAML config"):
        _load_sqlmesh_yaml_config(tmp_path)


@pytest.mark.parametrize(
    "sql_text,expected_props,expected_rest_prefix",
    [
        (
            "MODEL (\n"
            "  name analytics.orders,\n"
            "  -- ignore 'quotes', (parens), and commas,\n"
            "  /* block ), 'quote', [bracket] comment */\n"
            "  owner 'rev''ops' -- trailing comment,\n"
            "  , description \"Orders ) -- model\" -- final trailing comment\n"
            ");\n"
            "SELECT 1;",
            {"name": "analytics.orders", "owner": "'rev''ops'", "description": '"Orders ) -- model"'},
            "SELECT 1",
        ),
        (
            "SELECT 1 AS unblocked",
            {},
            "SELECT 1 AS unblocked",
        ),
        (
            "MODEL (name broken",
            {},
            "MODEL (name broken",
        ),
    ],
)
def test_extract_model_block_variants(
    sql_text: str, expected_props: dict[str, str], expected_rest_prefix: str
) -> None:
    props, rest = extract_model_block(sql_text)
    assert props == expected_props
    assert rest.startswith(expected_rest_prefix)


def test_static_parser_micro_helpers() -> None:
    assert _find_closing_paren("(a ('') \"b)\")", 0) == 12
    assert _find_closing_paren("(unclosed", 0) is None
    assert _split_top_level_commas("a, 'b''c,d', \"e,f\", g(1, 2), [h, i]") == [
        "a",
        "'b''c,d'",
        '"e,f"',
        "g(1, 2)",
        "[h, i]",
    ]
    assert _parse_identifier_list("(a, 'b', \"c\")") == ["a", "b", "c"]
    assert _parse_identifier_list("single_col") == ["single_col"]
    assert _parse_identifier_list("()") == []
    assert _parse_audits("(not_null(columns := [id]), unique_values)") == [
        ("not_null", {}),
        ("unique_values", {}),
    ]
    assert _parse_columns_prop("(id INT, score DOUBLE)") == {"id": "int", "score": "double"}
    assert _parse_column_descriptions_prop("(id = 'PK', \"email\": 'Addr', `note` 'Text')") == {
        "id": "PK",
        "email": "Addr",
        "note": "Text",
    }
    assert _extract_query_ast_and_deps("   ", "duckdb") == (None, set(), {})
    assert _extract_query_ast_and_deps("SELECT 1; SELECT * FROM (;", "duckdb")[1] == set()
    ast_multi, deps_multi, cols_multi = _extract_query_ast_and_deps(
        "SET x = 1; WITH c AS (SELECT 1 AS a) SELECT *, CAST(1 AS VARCHAR) AS id, 2.5 AS amt, 'hi' AS lbl FROM c JOIN raw.src ON 1=1;",
        "duckdb",
    )
    assert ast_multi is not None
    assert deps_multi == {"raw.src"}
    assert cols_multi == {"id": "text", "amt": "double", "lbl": "varchar"}


def test_parse_single_model_file_kinds_and_empty(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.sql"
    empty_file.write_text("   ", encoding="utf-8")
    assert _parse_single_model_file(empty_file, "duckdb") is None

    view_file = tmp_path / "my_view.sql"
    view_file.write_text(
        "MODEL (\n"
        "  name analytics.my_view,\n"
        "  kind VIEW,\n"
        "  dialect postgres,\n"
        "  owner 'data_eng',\n"
        "  description 'View model',\n"
        "  grains (id, org_id),\n"
        "  tags [core, marts],\n"
        "  audits (not_null),\n"
        "  columns (id BIGINT),\n"
        "  column_descriptions (id = 'Primary ID', extra_col = 'Extra'),\n"
        "  depends_on (analytics.extra_dep)\n"
        ");\n"
        "SELECT id, 'alice' AS user_name FROM analytics.src_users;",
        encoding="utf-8",
    )
    rep = _parse_single_model_file(view_file, "duckdb")
    assert rep is not None
    assert rep.materialized == "view"
    assert rep.dialect == "postgres"
    assert rep.owner == "data_eng"
    assert rep.grains == ["id", "org_id"]
    assert rep.tags == ["core", "marts"]
    assert rep.audits == [("not_null", {})]
    assert rep.columns_to_types == {"user_name": "varchar", "id": "bigint", "extra_col": "unknown"}
    assert rep.columns["id"].description == "Primary ID"
    assert rep.columns["extra_col"].description == "Extra"
    assert rep.depends_on == {"analytics.src_users", "analytics.extra_dep"}

    ext_file = tmp_path / "src_ext.sql"
    ext_file.write_text("MODEL (name raw.ext, kind EMBEDDED); SELECT 1 AS id;", encoding="utf-8")
    ext_rep = _parse_single_model_file(ext_file, "duckdb")
    assert ext_rep is not None and ext_rep.is_symbolic is True

    empty_kind_file = tmp_path / "empty_kind.sql"
    empty_kind_file.write_text("MODEL (name raw.ek, kind ()); SELECT 1 AS id;", encoding="utf-8")
    ek_rep = _parse_single_model_file(empty_kind_file, "duckdb")
    assert ek_rep is not None and ek_rep.is_symbolic is False and ek_rep.materialized == "table"


def test_static_sqlmesh_adapter_and_runner_end_to_end(tmp_path: Path) -> None:
    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_b.mkdir()
    models_dir = proj_a / "models" / "marts"
    models_dir.mkdir(parents=True)
    (proj_a / "config.yaml").write_text("model_defaults:\n  dialect: duckdb\n", encoding="utf-8")
    (models_dir / "mart_users.sql").write_text(
        "MODEL (\n  name analytics.mart_users,\n  kind FULL\n);\n"
        "WITH cte AS (SELECT id FROM analytics.src_users) SELECT * FROM cte GROUP BY 1 ORDER BY 1;\n",
        encoding="utf-8",
    )
    (proj_a / "models" / "src_users.sql").write_text(
        "MODEL (\n  name analytics.src_users,\n  kind EXTERNAL,\n  owner 'data',\n  description 'src',\n  grain id\n);\n"
        "SELECT * FROM raw.users;\n",
        encoding="utf-8",
    )

    with (
        patch("tff.sqlmesh.static_parser.is_sqlmesh_installed", return_value=False),
        patch("tff.sqlmesh.runner.is_sqlmesh_installed", return_value=False),
        safe_mode_env(True),
    ):
        models = load_sqlmesh_models_static([proj_a, proj_b])
        assert "analytics.mart_users" in models
        assert "analytics.src_users" in models
        assert models["analytics.src_users"].is_external is True
        assert models["analytics.src_users"].is_symbolic is True

        adapter = get_adapter("sqlmesh")
        loaded = adapter.load_models(proj_a, dialect="duckdb")
        assert set(loaded) == set(models)

        cfg = FitnessFunctionsConfig()
        all_findings, checked, _ = adapter.run_checks(proj_a, cfg, dialect="duckdb")
        # EXTERNAL model is symbolic, so only non-symbolic models are checked
        assert checked == 1
        assert any(f.check == "banselectstar" and f.model == "analytics.mart_users" for f in all_findings)
        assert not any(f.check == "banselectstar" and f.model == "analytics.src_users" for f in all_findings)
        finding_checks = [f.check for f in all_findings]
        assert "nopositionalgroupby" in finding_checks
        assert "nopositionalorderby" in finding_checks
        assert "nopositionalgroupbyororderby" not in finding_checks

        sqlmesh_findings, checked_sel, sel_names = adapter.run_checks(
            proj_a, cfg, checks=["sqlmesh"]
        )
        assert sel_names == ["sqlmesh"]
        assert checked_sel == 1
        assert any(f.check == "banselectstar" for f in sqlmesh_findings)

        rule_findings, _, _ = adapter.run_checks(
            proj_a, cfg, checks=["ban_select_star", "dependency_graph"]
        )
        assert any(f.check == "banselectstar" for f in rule_findings)

        scoped_findings, _, _ = adapter.run_checks(
            proj_a, cfg, checks=["ban_select_star"], scoped_models={'"catalog"."analytics"."mart_users"'}
        )
        assert [(f.check, f.model) for f in scoped_findings] == [("banselectstar", "analytics.mart_users")]
        assert adapter.run_checks(proj_a, cfg, checks=["ban_select_star"], scoped_models={"analytics.other"})[0] == []

        comp_findings, _, _ = adapter.run_checks(
            proj_a, cfg, checks=["no_positional_group_by_or_order_by"], scoped_models={"catalog.analytics.mart_users"}
        )
        assert {f.check for f in comp_findings} == {"nopositionalgroupby", "nopositionalorderby"}


@pytest.mark.parametrize("case", ["invalid_utf8", "missing", "directory"])
def test_parse_single_model_file_normalizes_read_errors(tmp_path: Path, case: str) -> None:
    if case == "invalid_utf8":
        target = tmp_path / "bad.sql"
        target.write_bytes(b"\xff\xfe\x00")
    elif case == "missing":
        target = tmp_path / "missing.sql"
    else:
        target = tmp_path / "dir.sql"
        target.mkdir()

    with pytest.raises(TffFileError) as exc_info:
        _parse_single_model_file(target, "duckdb")

    assert exc_info.value.operation == "read"
    if case == "invalid_utf8":
        assert isinstance(exc_info.value.original_error, UnicodeDecodeError)


def test_load_sqlmesh_models_static_parallel_and_fallback(tmp_path: Path) -> None:
    assert load_sqlmesh_models_static(tmp_path) == {}

    proj = tmp_path / "proj"
    models_dir = proj / "models"
    models_dir.mkdir(parents=True)
    (proj / "config.yaml").write_text("model_defaults:\n  dialect: duckdb\n", encoding="utf-8")
    (models_dir / "m_0.sql").write_text("MODEL (name analytics.m_0); SELECT 1 AS id;", encoding="utf-8")
    for i in range(1, 4):
        (models_dir / f"m_{i}.sql").write_text(
            f"MODEL (name analytics.m_{i}); SELECT id FROM ANALYTICS.M_0;", encoding="utf-8"
        )

    seq = load_sqlmesh_models_static(proj, max_workers=1)
    par = load_sqlmesh_models_static(proj, max_workers=2, pool_threshold=2)
    assert list(par.keys()) == list(seq.keys())
    assert all(m.expression is not None for m in par.values())
    assert par["analytics.m_1"].depends_on == seq["analytics.m_1"].depends_on == {"analytics.m_0"}

    with patch("tff.sqlmesh.static_parser.ProcessPoolExecutor", side_effect=RuntimeError("pool unavailable")):
        fallback = load_sqlmesh_models_static(proj, max_workers=2, pool_threshold=2)
    assert set(fallback) == set(seq)

    (models_dir / "z_corrupt.sql").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(TffFileError):
        load_sqlmesh_models_static(proj, max_workers=2, pool_threshold=2)


def test_sqlmesh_adapter_load_models_import_error_fallback_and_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (tmp_path / "config.yaml").write_text("model_defaults:\n  dialect: duckdb\n", encoding="utf-8")
    (models_dir / "stg_ok.sql").write_text("MODEL (name analytics.stg_ok); SELECT 1 AS id;", encoding="utf-8")

    monkeypatch.setitem(sys.modules, "sqlmesh", types.ModuleType("sqlmesh"))
    monkeypatch.setitem(sys.modules, "sqlmesh.core", None)
    monkeypatch.setitem(sys.modules, "sqlmesh.core.context", None)
    models = SQLMeshAdapter().load_models(tmp_path, dialect="duckdb")
    assert "analytics.stg_ok" in models

    import tff.sqlmesh.runner as runner_mod

    ctx_mod = types.ModuleType("sqlmesh.core.context")
    mock_ctx = MagicMock(return_value="ctx")
    ctx_mod.Context = mock_ctx  # type: ignore[attr-defined]
    loader_mod = types.ModuleType("tff.sqlmesh.loader")
    loader_mod.FitnessLoader = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sqlmesh.core", types.ModuleType("sqlmesh.core"))
    monkeypatch.setitem(sys.modules, "sqlmesh.core.context", ctx_mod)
    monkeypatch.setitem(sys.modules, "tff.sqlmesh.loader", loader_mod)
    monkeypatch.setattr(
        runner_mod, "map_sqlmesh_context_models", lambda _ctx: {"stub": _make_model(name="stub")}
    )

    with safe_mode_env(False):
        loaded = SQLMeshAdapter().load_models(tmp_path)
    assert set(loaded) == {"stub"}
    mock_ctx.assert_called_once()
