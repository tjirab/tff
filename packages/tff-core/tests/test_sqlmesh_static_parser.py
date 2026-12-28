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
from tff.core.config import ColumnTypeRuleEntry, FitnessFunctionsConfig, safe_mode_env
from tff.core.exceptions import TffConfigError, TffDependencyError, TffFileError
from tff.sqlmesh.adapter import SQLMeshAdapter
from tff.sqlmesh.static_parser import (
    _canonicalize_model_name,
    _extract_query_ast_and_deps,
    _find_closing_paren,
    _infer_query_column_types,
    _is_path_ignored,
    _load_sqlmesh_yaml_config,
    _lookup_upstream_schema,
    _normalize_dependency_references,
    _parse_audits,
    _parse_column_descriptions_prop,
    _parse_columns_prop,
    _parse_identifier_list,
    _parse_ignore_patterns,
    _parse_single_model_file,
    _propagate_column_types,
    _register_upstream_schema,
    _split_top_level_commas,
    _strip_quotes,
    _topological_model_order,
    assert_sqlmesh_safe_mode,
    assert_static_sqlmesh_supported,
    extract_model_block,
    is_sqlmesh_installed,
    load_sqlmesh_models_static,
    parse_sqlmesh_linter_config,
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
    assert _parse_identifier_list("[]") == []
    assert _parse_identifier_list("[cat].[db].[src]") == ["[cat].[db].[src]"]
    assert _parse_identifier_list("[[cat].[db].[src], [db].[other]]") == [
        "[cat].[db].[src]",
        "[db].[other]",
    ]
    assert _parse_identifier_list("([cat].[db].[src], [db].[other])") == [
        "[cat].[db].[src]",
        "[db].[other]",
    ]
    assert _parse_identifier_list("`cat`.`db`.`src`") == ["`cat`.`db`.`src`"]
    assert _strip_quotes('"db"."src"') == '"db"."src"'
    assert _strip_quotes("'rev''ops'") == "rev''ops"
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
    assert cols_multi == {"a": "int", "id": "text", "amt": "double", "lbl": "varchar"}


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

    tsql_file = tmp_path / "tsql_deps.sql"
    tsql_file.write_text(
        "MODEL (name [cat].[db].[m], depends_on [raw].[external_tbl]); SELECT 1 AS id;",
        encoding="utf-8",
    )
    tsql_rep = _parse_single_model_file(tsql_file, "tsql")
    assert tsql_rep is not None and tsql_rep.depends_on == {"[raw].[external_tbl]"}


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


@pytest.mark.parametrize(
    "yaml_cfg,candidate,expected",
    [
        ({}, ["banselectstar"], "default"),
        ({"linter": {"enabled": False, "rules": ["banselectstar"]}}, ["banselectstar"], "skip"),
        ({"linter": {"enabled": True, "rules": "ban_select_star"}}, ["banselectstar"], "error"),
        ({"linter": {"enabled": True, "rules": ["  "]}}, ["banselectstar"], "skip"),
        ({"linter": {"enabled": True, "rules": 123}}, ["banselectstar"], "skip"),
        ({"linter": {"enabled": True, "rules": ["all"]}}, ["nomissingowner"], "error"),
        ({"linter": {"enabled": True, "warn_rules": ["nomissingowner"]}}, ["nomissingowner"], "warning"),
        ({"linter": {"enabled": True, "rules": ["all"], "ignored_rules": ["sqlcomplexity"]}}, ["sqlcomplexity"], "skip"),
        ({"linter": {"enabled": True, "rules": ["banselectstar"], "ignored_rules": ["all"]}}, ["banselectstar"], "skip"),
    ],
)
def test_sqlmesh_linter_config_rule_mode(
    yaml_cfg: dict[str, object], candidate: list[str], expected: str
) -> None:
    assert parse_sqlmesh_linter_config(yaml_cfg).rule_mode(candidate) == expected


@pytest.mark.parametrize(
    "yaml_cfg,expected",
    [
        ({}, [".ipynb_checkpoints/*"]),
        ({"ignore_patterns": "models/draft/*.sql"}, ["models/draft/*.sql"]),
        ({"ignore_patterns": "   "}, []),
        ({"ignore_patterns": "/**"}, []),
        ({"ignore_patterns": "/etc/*"}, []),
        ({"ignore_patterns": "C:\\Windows\\**"}, []),
        ({"ignore_patterns": "C:/secret/*"}, []),
        ({"ignore_patterns": "../../**"}, []),
        ({"ignore_patterns": "models/../secret/*.sql"}, []),
        ({"ignore_patterns": ".."}, []),
        (
            {
                "ignore_patterns": [
                    "/etc/*",
                    "../../**",
                    "models/tmp/**",
                    " *_wip.sql ",
                    "./models/a/*.sql",
                ]
            },
            ["models/tmp/**", "*_wip.sql", "models/a/*.sql"],
        ),
        ({"ignore_patterns": []}, []),
    ],
)
def test_parse_ignore_patterns(yaml_cfg: dict[str, object], expected: list[str]) -> None:
    assert _parse_ignore_patterns(yaml_cfg) == expected


def test_load_sqlmesh_models_static_ignore_patterns(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    (models_dir / ".ipynb_checkpoints").mkdir(parents=True)
    (models_dir / "ignored" / "nested" / "deep").mkdir(parents=True)
    (models_dir / "a" / "b").mkdir(parents=True)
    (models_dir / "ok.sql").write_text("MODEL (name db.ok); SELECT 1 AS id;", encoding="utf-8")
    (models_dir / "ok_draft.sql").write_text("MODEL (name db.draft); SELECT 1 AS id;", encoding="utf-8")
    (models_dir / "ignored" / "nested" / "deep" / "skip.sql").write_text(
        "MODEL (name db.skip); SELECT 1 AS id;", encoding="utf-8"
    )
    (models_dir / "a" / "b" / "sub_skip.sql").write_text(
        "MODEL (name db.sub_skip); SELECT 1 AS id;", encoding="utf-8"
    )
    (models_dir / ".ipynb_checkpoints" / "cp.sql").write_text(
        "MODEL (name db.cp); SELECT 1 AS id;", encoding="utf-8"
    )

    (tmp_path / "config.yaml").write_text(
        "ignore_patterns:\n"
        "  - models/ignored/**\n"
        "  - models/**/sub_*.sql\n"
        "  - '*_draft.sql'\n"
        "  - .ipynb_checkpoints/*\n"
        "  - '/**'\n"
        "  - '/etc/*'\n"
        "  - '../../**'\n"
        "  - '../models/*.sql'\n",
        encoding="utf-8",
    )
    with safe_mode_env(True):
        assert set(load_sqlmesh_models_static(tmp_path)) == {"db.ok"}

    assert _is_path_ignored(tmp_path.parent / "outside.sql", tmp_path.resolve(), []) is True

    (tmp_path / "config.yaml").write_text("ignore_patterns: []\n", encoding="utf-8")
    assert set(load_sqlmesh_models_static(tmp_path)) == {
        "db.ok",
        "db.draft",
        "db.skip",
        "db.sub_skip",
        "db.cp",
    }


def test_column_type_propagation_and_cycles() -> None:
    import sqlglot
    from sqlglot import exp

    upstream = {"cat.db.src": {"id": "varchar", "amt": "double"}}
    q = sqlglot.parse_one(
        "WITH c AS (SELECT s.id, (true) AS ok, LOWER(s.id) AS lbl, CURRENT_DATE AS dt, "
        "CURRENT_TIMESTAMP AS ts, COALESCE(NULL, s.amt) AS c_amt, COALESCE(NULL, NULL) AS unk, "
        "TRY_CAST(1 AS BIGINT) AS big, x.missing AS m "
        "FROM cat.db.src s JOIN (SELECT 1 AS sub_id) sub ON 1=1) "
        "SELECT c.* EXCLUDE (m), sub.sub_id, id, CASE WHEN true THEN 1 END FROM c CROSS JOIN (SELECT 1 AS sub_id) sub",
        read="duckdb",
    )
    inferred = _infer_query_column_types(q, upstream)
    assert inferred["id"] == "varchar"
    assert inferred["ok"] == "boolean"
    assert inferred["lbl"] == "varchar"
    assert inferred["dt"] == "date"
    assert inferred["ts"] == "timestamp"
    assert inferred["c_amt"] == "double"
    assert inferred["big"] == "bigint"
    assert inferred["sub_id"] == "int"
    assert "unk" not in inferred and "m" not in inferred

    sub_ast = exp.Subquery(this=sqlglot.parse_one("SELECT 'a' AS s UNION ALL SELECT 'b' AS s", read="duckdb"))
    assert _infer_query_column_types(sub_ast, {}) == {"s": "varchar"}

    a = _make_model(
        name="a",
        dialect="duckdb",
        depends_on={"b"},
        columns_to_types={"id": "varchar", "note": "unknown"},
        query="SELECT 1 AS id, 'hi' AS note, 2 AS extra",
        expression=sqlglot.parse_one("SELECT 1 AS id, 'hi' AS note, 2 AS extra", read="duckdb"),
    )
    a.columns["note"].description = "kept"
    b = _make_model(
        name="b",
        dialect="duckdb",
        depends_on={"a"},
        columns_to_types={},
        query="SELECT * FROM a",
        expression=sqlglot.parse_one("SELECT * FROM a", read="duckdb"),
    )
    c = _make_model(name="c", dialect="duckdb", depends_on=set(), columns_to_types={})
    assert set(_topological_model_order({"a": a, "b": b, "c": c})) == {"a", "b", "c"}
    _propagate_column_types({"a": a, "b": b, "c": c})
    assert a.columns_to_types == {"id": "varchar", "note": "varchar", "extra": "int"}
    assert a.columns["note"].description == "kept"
    assert b.columns_to_types == {"id": "varchar", "note": "varchar", "extra": "int"}


def test_propagate_column_types_excludes_unknown_sentinel(tmp_path: Path) -> None:
    import sqlglot

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (tmp_path / "config.yaml").write_text("model_defaults:\n  dialect: duckdb\n", encoding="utf-8")
    (models_dir / "upstream.sql").write_text(
        "MODEL (\n"
        "  name db.upstream,\n"
        "  column_descriptions (described_col = 'Described only')\n"
        ");\n"
        "SELECT 1 AS id, described_col FROM raw.src;\n",
        encoding="utf-8",
    )
    (models_dir / "downstream_coalesce.sql").write_text(
        "MODEL (name db.downstream_coalesce);\n"
        "SELECT COALESCE(a.described_col, a.id) AS col_fallback, a.id FROM db.upstream AS a;\n",
        encoding="utf-8",
    )
    (models_dir / "downstream_star.sql").write_text(
        "MODEL (name db.downstream_star);\n"
        "SELECT * FROM db.upstream;\n",
        encoding="utf-8",
    )

    models = load_sqlmesh_models_static(tmp_path)
    assert models["db.upstream"].columns_to_types == {"id": "int", "described_col": "unknown"}
    assert models["db.downstream_coalesce"].columns_to_types == {"col_fallback": "int", "id": "int"}
    assert models["db.downstream_star"].columns_to_types == {"id": "int"}
    assert "described_col" not in models["db.downstream_star"].columns

    up = _make_model(
        name="up",
        dialect="duckdb",
        depends_on=set(),
        columns_to_types={"id": "int", "upper_unk": "UNKNOWN", "empty_type": ""},
    )
    down = _make_model(
        name="down",
        dialect="duckdb",
        depends_on={"up"},
        columns_to_types={},
        expression=sqlglot.parse_one(
            "SELECT *, COALESCE(up.upper_unk, 1) AS lit_fallback, "
            "COALESCE(up.empty_type, up.id) AS col_fallback FROM up",
            read="duckdb",
        ),
    )
    _propagate_column_types({"up": up, "down": down})
    assert down.columns_to_types == {"id": "int", "lit_fallback": "int", "col_fallback": "int"}


@pytest.mark.parametrize(
    "table_sql,dialect,expected",
    [
        ("cat.staging.users", "duckdb", {"id": "int"}),
        ("staging.users", "duckdb", {"id": "int"}),
        ("users", "duckdb", {"id": "int"}),
        ("raw.users", "duckdb", {}),
        ("other.raw.users", "duckdb", {}),
        ("other_cat.staging.users", "duckdb", {}),
        ('"OTHER_CAT"."STAGING"."USERS"', "duckdb", {}),
        ("other_cat..users", "tsql", {}),
    ],
)
def test_lookup_upstream_schema_isolation(
    table_sql: str, dialect: str, expected: dict[str, str]
) -> None:
    import sqlglot
    from sqlglot import exp

    upstream = {"cat.staging.users": {"id": "int"}, "staging.users": {"id": "int"}, "users": {"id": "int"}}
    tbl = sqlglot.parse_one(f"SELECT * FROM {table_sql}", read=dialect).find(exp.Table)
    assert tbl is not None
    assert _lookup_upstream_schema(tbl, upstream) == expected


@pytest.mark.parametrize(
    "raw_name,expected",
    [
        ('"cat"."db"."src"', "cat.db.src"),
        ("`cat`.`db`.`src`", "cat.db.src"),
        ("`cat.db.src`", "cat.db.src"),
        ("[cat].[db].[src]", "cat.db.src"),
        ("[DB].[SRC]", "db.src"),
        ("`DB`.`SRC`", "db.src"),
        (" [Cat] . [DB] . [Src] ", "cat.db.src"),
        ("CAT.DB.SRC", "cat.db.src"),
    ],
)
def test_canonicalize_model_name_quotes(raw_name: str, expected: str) -> None:
    assert _canonicalize_model_name(raw_name) == expected


@pytest.mark.parametrize(
    "model_name,expected_keys",
    [
        ('"cat"."db"."src"', {"cat.db.src", "db.src", "src"}),
        ("`cat`.`db`.`src`", {"cat.db.src", "db.src", "src"}),
        ("`cat.db.src`", {"cat.db.src", "db.src", "src"}),
        ("[cat].[db].[src]", {"cat.db.src", "db.src", "src"}),
        ("[db].[src]", {"db.src", "src"}),
    ],
)
def test_register_upstream_schema_quoted_identifiers(
    model_name: str, expected_keys: set[str]
) -> None:
    upstream_schemas: dict[str, dict[str, str]] = {}
    schema = {"id": "int"}
    _register_upstream_schema(upstream_schemas, model_name, schema)
    assert set(upstream_schemas) == expected_keys
    assert all(upstream_schemas[k] is schema for k in expected_keys)


@pytest.mark.parametrize(
    "model_keys,raw_deps,expected_deps",
    [
        (["cat.db.src"], {"DB.SRC"}, {"cat.db.src"}),
        (['"cat"."db"."src"'], {'"db"."src"'}, {'"cat"."db"."src"'}),
        (['"db"."src"'], {"db.src"}, {'"db"."src"'}),
        (["`cat`.`db`.`src`"], {"cat.db.src"}, {"`cat`.`db`.`src`"}),
        (["`cat`.`db`.`src`"], {"db.src"}, {"`cat`.`db`.`src`"}),
        (["`cat.db.src`"], {"cat.db.src"}, {"`cat.db.src`"}),
        (["[cat].[db].[src]"], {"cat.db.src"}, {"[cat].[db].[src]"}),
        (["[cat].[db].[src]"], {"db.src"}, {"[cat].[db].[src]"}),
        (["[cat].[db].[src]"], {"[db].[src]"}, {"[cat].[db].[src]"}),
        (["[db].[src]"], {"db.src"}, {"[db].[src]"}),
        (["[db].[src]"], {"src"}, {"[db].[src]"}),
        (["db.src"], {"SRC"}, {"db.src"}),
        (["cat.db.src"], {'"src"'}, {"cat.db.src"}),
        (["db1.src", "db2.src"], {"src"}, {"src"}),
        (["src", "db.src"], {"src"}, {"src"}),
        (["db.src"], {"raw.src"}, {"raw.src"}),
        (["cat1.db.src", "cat2.db.src"], {"db.src"}, {"db.src"}),
        (["db.src", "cat.db.src"], {"db.src"}, {"db.src"}),
        (["cat.db.src"], {"raw.other"}, {"raw.other"}),
    ],
)
def test_normalize_dependency_references_multipart(
    model_keys: list[str], raw_deps: set[str], expected_deps: set[str]
) -> None:
    models = {k: _make_model(name=k, dialect="duckdb") for k in model_keys}
    models["downstream"] = _make_model(name="downstream", dialect="duckdb", depends_on=set(raw_deps))
    _normalize_dependency_references(models)
    assert models["downstream"].depends_on == expected_deps


@pytest.mark.parametrize(
    "upstream_specs,downstream_sql,expected_cols",
    [
        # Ambiguous short name across 2-part models
        ({"db1.src": {"id": "int"}, "db2.src": {"id": "varchar"}}, "SELECT id FROM src", {}),
        ({"db1.src": {"id": "int"}, "db2.src": {"id": "varchar"}}, "SELECT id FROM db1.src", {"id": "int"}),
        ({"db1.src": {"id": "int"}, "db2.src": {"id": "varchar"}}, "SELECT id FROM db2.src", {"id": "varchar"}),
        # Ambiguous 2-part and short name across 3-part models
        ({"cat1.db.src": {"id": "int"}, "cat2.db.src": {"id": "varchar"}}, "SELECT id FROM db.src", {}),
        ({"cat1.db.src": {"id": "int"}, "cat2.db.src": {"id": "varchar"}}, "SELECT id FROM src", {}),
        ({"cat1.db.src": {"id": "int"}, "cat2.db.src": {"id": "varchar"}}, "SELECT id FROM cat1.db.src", {"id": "int"}),
        ({"cat1.db.src": {"id": "int"}, "cat2.db.src": {"id": "varchar"}}, "SELECT id FROM cat2.db.src", {"id": "varchar"}),
        # Quoted/case-variant colliding 3-part models
        ({'"Cat1"."DB"."src"': {"id": "int"}, "`cat2`.`db`.`src`": {"id": "varchar"}}, "SELECT id FROM db.src", {}),
        ({'"Cat1"."DB"."src"': {"id": "int"}, "`cat2`.`db`.`src`": {"id": "varchar"}}, "SELECT id FROM src", {}),
        # Distinct 2-part but ambiguous short across 3-part models
        ({"cat1.db1.src": {"id": "int"}, "cat2.db2.src": {"id": "varchar"}}, "SELECT id FROM db1.src", {"id": "int"}),
        ({"cat1.db1.src": {"id": "int"}, "cat2.db2.src": {"id": "varchar"}}, "SELECT id FROM db2.src", {"id": "varchar"}),
        ({"cat1.db1.src": {"id": "int"}, "cat2.db2.src": {"id": "varchar"}}, "SELECT id FROM src", {}),
        # Mixed depth with untyped lower-depth model
        ({"cat.db.src": {"id": "int"}, "db.src": {}}, "SELECT id FROM db.src", {}),
        ({"cat.db.src": {"id": "int"}, "db.src": {}}, "SELECT id FROM cat.db.src", {"id": "int"}),
        ({"db.src": {"id": "int"}, "src": {}}, "SELECT id FROM src", {}),
        ({"db.src": {"id": "int"}, "src": {}}, "SELECT id FROM db.src", {"id": "int"}),
        # Mixed depth where both 3-part and 2-part models are typed
        ({"cat.db.src": {"id": "int"}, "db.src": {"id": "varchar"}}, "SELECT id FROM db.src", {"id": "varchar"}),
        ({"cat.db.src": {"id": "int"}, "db.src": {"id": "varchar"}}, "SELECT id FROM src", {}),
        # Unambiguous single 3-part model
        ({"cat.db.src": {"id": "bigint"}}, "SELECT id FROM db.src", {"id": "bigint"}),
        ({"cat.db.src": {"id": "bigint"}}, "SELECT id FROM src", {"id": "bigint"}),
        # Cross-catalog isolation for explicit 3-part references
        ({"cat.staging.users": {"id": "bigint"}}, "SELECT id FROM other_cat.staging.users", {}),
        ({"staging.users": {"id": "int"}}, "SELECT id FROM other_cat.staging.users", {}),
        ({"cat1.db1.src": {"id": "int"}, "cat2.db2.src": {"id": "varchar"}}, "SELECT id FROM other_cat.db1.src", {}),
        ({"cat.db.src": {"id": "int"}, "db.src": {"id": "varchar"}}, "SELECT id FROM other_cat.db.src", {}),
    ],
)
def test_propagate_column_types_skips_ambiguous_partial_aliases(
    upstream_specs: dict[str, dict[str, str]],
    downstream_sql: str,
    expected_cols: dict[str, str],
) -> None:
    import sqlglot

    models = {
        name: _make_model(name=name, dialect="duckdb", columns_to_types=dict(cols))
        for name, cols in upstream_specs.items()
    }
    models["analytics.downstream"] = _make_model(
        name="analytics.downstream",
        dialect="duckdb",
        columns_to_types={},
        expression=sqlglot.parse_one(downstream_sql, read="duckdb"),
    )
    _propagate_column_types(models)
    assert models["analytics.downstream"].columns_to_types == expected_cols


@pytest.mark.parametrize(
    "model_key,raw_deps,expected_deps",
    [
        ("analytics.orders", {"orders"}, {"orders"}),
        ("cat.db.orders", {"db.orders"}, {"db.orders"}),
    ],
)
def test_normalize_dependency_references_skips_partial_self_resolution(
    model_key: str, raw_deps: set[str], expected_deps: set[str]
) -> None:
    models = {model_key: _make_model(name=model_key, dialect="duckdb", depends_on=set(raw_deps))}
    _normalize_dependency_references(models)
    assert models[model_key].depends_on == expected_deps


@pytest.mark.parametrize(
    "dialect,upstream_name,from_ref,expected_key",
    [
        ("duckdb", '"db"."src"', "db.src", '"db"."src"'),
        ("duckdb", '"db"."src"', "src", '"db"."src"'),
        ("bigquery", "`cat`.`db`.`src`", "`cat`.`db`.`src`", "`cat`.`db`.`src`"),
        ("bigquery", "`cat`.`db`.`src`", "`db`.`src`", "`cat`.`db`.`src`"),
        ("bigquery", "`cat.db.src`", "`cat.db.src`", "`cat.db.src`"),
        ("mysql", "`db`.`src`", "`db`.`src`", "`db`.`src`"),
        ("spark", "`cat`.`db`.`src`", "`db`.`src`", "`cat`.`db`.`src`"),
        ("tsql", "[cat].[db].[src]", "[cat].[db].[src]", "[cat].[db].[src]"),
        ("tsql", "[cat].[db].[src]", "[db].[src]", "[cat].[db].[src]"),
        ("tsql", "[db].[src]", "[src]", "[db].[src]"),
    ],
)
def test_static_load_quoted_and_partial_deps_topological(
    tmp_path: Path, dialect: str, upstream_name: str, from_ref: str, expected_key: str
) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (tmp_path / "config.yaml").write_text(
        f"model_defaults:\n  dialect: {dialect}\n", encoding="utf-8"
    )
    (models_dir / "a_downstream.sql").write_text(
        f"MODEL (name analytics.a_downstream);\nSELECT id FROM {from_ref};\n",
        encoding="utf-8",
    )
    (models_dir / "z_upstream.sql").write_text(
        f"MODEL (name {upstream_name});\nSELECT 1 AS id;\n",
        encoding="utf-8",
    )
    models = load_sqlmesh_models_static(tmp_path)
    assert models["analytics.a_downstream"].depends_on == {expected_key}
    assert models["analytics.a_downstream"].columns_to_types == {"id": "int"}


def test_static_load_3part_to_2part_topological_and_cross_schema(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (tmp_path / "config.yaml").write_text("model_defaults:\n  dialect: duckdb\n", encoding="utf-8")
    (models_dir / "a_downstream.sql").write_text(
        "MODEL (name analytics.a_downstream);\n"
        "SELECT u.id, r.id AS ext_id, o.id AS other_cat_id, COALESCE(u.note, 1) AS fallback_int "
        "FROM db.src u LEFT JOIN raw.src r ON u.id = r.id LEFT JOIN other_cat.db.src o ON u.id = o.id;\n",
        encoding="utf-8",
    )
    (models_dir / "z_upstream.sql").write_text(
        "MODEL (name cat.db.src, column_descriptions (note = 'untyped note'));\n"
        "SELECT CAST(1 AS BIGINT) AS id, note FROM raw.seed;\n",
        encoding="utf-8",
    )
    models = load_sqlmesh_models_static(tmp_path)
    assert models["analytics.a_downstream"].depends_on == {"cat.db.src", "raw.src", "other_cat.db.src"}
    assert models["analytics.a_downstream"].columns_to_types == {"id": "bigint", "fallback_int": "int"}


@pytest.mark.parametrize("set_op", ["UNION", "UNION ALL", "EXCEPT", "INTERSECT"])
def test_infer_query_column_types_set_operations_with_cte(set_op: str) -> None:
    import sqlglot

    query = sqlglot.parse_one(
        f"WITH c AS (SELECT id, 'x' AS label FROM raw.src) "
        f"SELECT id, label FROM c {set_op} SELECT 2 AS id, 'y' AS label",
        read="duckdb",
    )
    assert _infer_query_column_types(query, {"raw.src": {"id": "bigint"}}) == {
        "id": "bigint",
        "label": "varchar",
    }


@pytest.mark.parametrize(
    "sql,expected",
    [
        ("SELECT NULL AS id, 'x' AS label UNION SELECT 1 AS other_id, 'y' AS label", {"id": "int", "label": "varchar"}),
        ("SELECT NULL AS id, 'x' AS label UNION ALL SELECT 1 AS other_id, 'y' AS label", {"id": "int", "label": "varchar"}),
        ("SELECT NULL AS id, 'x' AS label EXCEPT SELECT 1 AS other_id, 'y' AS label", {"id": "int", "label": "varchar"}),
        ("SELECT NULL AS id, 'x' AS label INTERSECT SELECT 1 AS other_id, 'y' AS label", {"id": "int", "label": "varchar"}),
        (
            "SELECT u.unknown_col, CASE WHEN true THEN 1 END AS flag FROM raw.unknown u "
            "UNION ALL SELECT 1 AS id, true AS ok",
            {"unknown_col": "int", "flag": "boolean"},
        ),
        ("SELECT NULL AS a, NULL AS b UNION ALL SELECT NULL AS x, 'hello' AS y", {"b": "varchar"}),
        ("SELECT 1 AS id, 'x' AS label UNION ALL SELECT 'str' AS id, 2 AS label", {"id": "int", "label": "varchar"}),
        (
            "SELECT NULL AS id, NULL AS label UNION ALL SELECT NULL AS id, NULL AS label "
            "UNION ALL SELECT 1 AS id, 'z' AS label",
            {"id": "int", "label": "varchar"},
        ),
        (
            "WITH c AS (SELECT 1 AS id) "
            "SELECT NULL AS id, 'x' AS label UNION ALL SELECT id, 'y' AS label FROM c",
            {"id": "int", "label": "varchar"},
        ),
        ("SELECT NULL AS id, 'x' AS label UNION BY NAME SELECT 'y' AS label, 1 AS id, 2.5 AS extra", {"id": "int", "label": "varchar", "extra": "double"}),
        ("SELECT NULL AS id, 'x' AS label UNION ALL BY NAME SELECT 'y' AS label, 1 AS id, 2.5 AS extra", {"id": "int", "label": "varchar", "extra": "double"}),
        ("SELECT NULL AS id, 'x' AS label UNION ALL VALUES (1, 'y')", {"label": "varchar"}),
        ("SELECT *, NULL AS extra FROM raw.unknown UNION ALL SELECT 1 AS id, 'y' AS label, 2.5 AS extra", {}),
        (
            "WITH u AS (SELECT NULL AS id, 'x' AS label UNION ALL SELECT 1 AS id, 'y' AS label) "
            "SELECT * FROM u",
            {"id": "int", "label": "varchar"},
        ),
    ],
)
def test_infer_query_column_types_set_op_right_branch_fallback(
    sql: str, expected: dict[str, str]
) -> None:
    import sqlglot

    query = sqlglot.parse_one(sql, read="duckdb")
    assert _infer_query_column_types(query, {}) == expected


def test_static_runner_linter_config_and_multi_root(tmp_path: Path) -> None:
    from tff.sqlmesh.runner import _group_models_by_linter_config, _run_static_model_rules, run_all_checks

    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    (proj_a / "models").mkdir(parents=True)
    (proj_b / "models").mkdir(parents=True)
    (proj_a / "settings.yaml").write_text(
        "model_defaults:\n  dialect: duckdb\n"
        "linter:\n  enabled: true\n  rules: [nopositionalgroupbyororderby]\n  warn_rules: [banselectstar]\n",
        encoding="utf-8",
    )
    (proj_a / "models" / "a.sql").write_text(
        "MODEL (name db.a); SELECT * FROM raw.t GROUP BY 1 ORDER BY 1;", encoding="utf-8"
    )
    (proj_b / "settings.yaml").write_text(
        "model_defaults:\n  dialect: duckdb\nlinter:\n  enabled: false\n  rules: [banselectstar]\n",
        encoding="utf-8",
    )
    (proj_b / "models" / "b.sql").write_text(
        "MODEL (name db.b); SELECT * FROM raw.t;", encoding="utf-8"
    )

    cfg = FitnessFunctionsConfig()
    cfg.rules.ban_select_star.enabled = True
    cfg.rules.no_positional_group_by_or_order_by.enabled = True
    cfg.rules.no_positional_group_by.enabled = True
    cfg.rules.no_positional_order_by.enabled = True
    cfg.rules.column_types.enabled = True
    cfg.rules.column_types.rules = [ColumnTypeRuleEntry(name="id_int", pattern="_id$", data_type="int")]
    (proj_a / "models" / "src.sql").write_text(
        "MODEL (name db.src); SELECT CAST(1 AS VARCHAR) AS user_id;", encoding="utf-8"
    )
    (proj_a / "models" / "downstream.sql").write_text(
        "MODEL (name db.downstream); WITH cte AS (SELECT user_id FROM db.src) SELECT * FROM cte;",
        encoding="utf-8",
    )

    with (
        patch("tff.sqlmesh.static_parser.is_sqlmesh_installed", return_value=False),
        patch("tff.sqlmesh.runner.is_sqlmesh_installed", return_value=False),
    ):
        findings, _, _ = run_all_checks(project_root=[proj_a, proj_b], config=cfg)

    a_checks = {(f.check, f.severity) for f in findings if f.model == "db.a"}
    assert ("banselectstar", "warning") in a_checks
    assert ("nopositionalgroupby", "error") in a_checks
    assert ("nopositionalorderby", "error") in a_checks
    assert not [f for f in findings if f.model == "db.b" and f.check == "banselectstar"]

    orphan = _make_model(name="orphan", path="/outside/root/orphan.sql", dialect="duckdb")
    grouped = _group_models_by_linter_config({"orphan": orphan}, None)
    assert len(grouped) == 1 and not grouped[0][0].configured
    assert any(f.model == "orphan" for f in _run_static_model_rules({"orphan": orphan}, cfg, None, None))
    from tff.sqlmesh.runner import _load_root_linter_configs
    multi_grouped = _group_models_by_linter_config({"orphan": orphan}, _load_root_linter_configs([proj_a, proj_b]))
    assert len(multi_grouped) == 1 and multi_grouped[0][0].enabled is True

    models_a = load_sqlmesh_models_static(proj_a)
    assert models_a["db.downstream"].columns_to_types == {"user_id": "text"}
    cfg_types = FitnessFunctionsConfig()
    cfg_types.rules.column_types.enabled = True
    cfg_types.rules.column_types.rules = [ColumnTypeRuleEntry(name="id_int", pattern="_id$", data_type="int")]
    type_findings = _run_static_model_rules(models_a, cfg_types, None, None, checks=["column_types"])
    assert any(f.check == "columntypes" and f.model == "db.downstream" for f in type_findings)


def test_minimal_sqlmesh_example_static_parity() -> None:
    from collections import Counter
    from tff.sqlmesh.runner import run_all_checks

    example_root = Path(__file__).resolve().parents[3] / "examples" / "minimal-sqlmesh-project"
    with (
        patch("tff.sqlmesh.static_parser.is_sqlmesh_installed", return_value=False),
        patch("tff.sqlmesh.runner.is_sqlmesh_installed", return_value=False),
        safe_mode_env(False),
    ):
        findings, checked, _ = run_all_checks(project_root=example_root)

    assert checked == 6
    assert len(findings) == 8
    counts = Counter(f.check for f in findings)
    assert counts == {
        "banselectstar": 1,
        "nomissingowner": 1,
        "join_type_parity": 1,
        "layer_integrity": 1,
        "duplicate_ctes": 4,
    }
    assert any(
        f.check == "join_type_parity" and f.model == "sqlmesh_example.marketing_type_violation"
        for f in findings
    )


def _create_static_project(root: Path, count: int = 3, marker: str = "1") -> Path:
    models_dir = root / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    (root / "config.yaml").write_text("model_defaults:\n  dialect: duckdb\n", encoding="utf-8")
    for i in range(count):
        (models_dir / f"m_{i}.sql").write_text(
            f"MODEL (name db.m_{i}); SELECT {i} AS id, '{marker}_{i}' AS tag;",
            encoding="utf-8",
        )
    return root


def test_load_sqlmesh_models_static_honors_config_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ProcessPoolExecutor as RealPool

    monkeypatch.delenv("TFF_WORKERS", raising=False)
    monkeypatch.delenv("TFF_MAX_WORKERS", raising=False)
    proj = _create_static_project(tmp_path / "proj", marker="workers")

    seen_workers: list[int | None] = []

    def tracking_pool(*args: object, max_workers: int | None = None, **kwargs: object) -> RealPool:
        seen_workers.append(max_workers)
        return RealPool(*args, max_workers=max_workers, **kwargs)  # type: ignore[arg-type]

    with patch("tff.sqlmesh.static_parser.ProcessPoolExecutor", side_effect=tracking_pool):
        load_sqlmesh_models_static(proj, config=FitnessFunctionsConfig(workers=1), pool_threshold=2)
        assert seen_workers == []

        load_sqlmesh_models_static(proj, config=FitnessFunctionsConfig(workers=2), pool_threshold=2)
        assert seen_workers == [2]


@pytest.mark.parametrize("checks", [None, ["sqlmesh"]])
def test_run_all_checks_forwards_config_and_workers_to_static_parser(
    tmp_path: Path, checks: list[str] | None
) -> None:
    from tff.sqlmesh.runner import run_all_checks

    proj = _create_static_project(tmp_path / "proj", count=1, marker="fwd")
    cfg = FitnessFunctionsConfig(workers=3, cache_dir=".runner_cache")
    with (
        patch("tff.sqlmesh.runner.is_sqlmesh_installed", return_value=False),
        patch("tff.sqlmesh.runner.load_sqlmesh_models_static", return_value={}) as mock_load,
    ):
        run_all_checks(project_root=proj, config=cfg, checks=checks, dialect="duckdb")

    mock_load.assert_called_once_with(
        [proj],
        dialect="duckdb",
        config=cfg,
        max_workers=3,
    )


@pytest.mark.parametrize(
    "case,workers,cfg_cache_dir,cache_ast,use_override,pool_threshold,expected_rel",
    [
        ("default", 1, None, True, False, None, ".tff_cache/ast"),
        ("custom_parallel", 2, ".custom_cache", True, False, 2, ".custom_cache/ast"),
        ("override", 1, ".ignored_cache", True, True, None, "OVERRIDE"),
        ("disabled", 1, ".disabled_cache", False, False, None, None),
    ],
)
def test_load_sqlmesh_models_static_honors_cache_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    workers: int,
    cfg_cache_dir: str | None,
    cache_ast: bool,
    use_override: bool,
    pool_threshold: int | None,
    expected_rel: str | None,
) -> None:
    for var in ("TFF_CACHE_DIR", "TFF_NO_CACHE", "TFF_DISABLE_CACHE", "TFF_WORKERS", "TFF_MAX_WORKERS"):
        monkeypatch.delenv(var, raising=False)

    unrelated_cwd = tmp_path / "cwd"
    unrelated_cwd.mkdir()
    monkeypatch.chdir(unrelated_cwd)

    proj = _create_static_project(tmp_path / f"proj_{case}", marker=case)
    cfg = FitnessFunctionsConfig(workers=workers, cache_ast=cache_ast)
    if cfg_cache_dir is not None:
        cfg.cache_dir = cfg_cache_dir
    override_dir = tmp_path / f"override_{case}" if use_override else None

    models = load_sqlmesh_models_static(
        proj,
        config=cfg if case != "default" else None,
        max_workers=1 if case == "default" else None,
        pool_threshold=pool_threshold,
        cache_dir=override_dir,
    )
    assert len(models) == 3 and all(m.expression is not None for m in models.values())
    assert not (unrelated_cwd / ".tff_cache").exists()

    if expected_rel is None:
        assert not (proj / ".disabled_cache").exists()
    else:
        expected_dir = (override_dir / "ast") if expected_rel == "OVERRIDE" and override_dir else (proj / expected_rel)
        assert list(expected_dir.rglob("*.ast")), f"Expected .ast cache files under {expected_dir}"


def test_run_all_checks_static_writes_cache_to_config_cache_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tff.sqlmesh.runner import run_all_checks

    for var in ("TFF_CACHE_DIR", "TFF_NO_CACHE", "TFF_DISABLE_CACHE", "TFF_WORKERS", "TFF_MAX_WORKERS"):
        monkeypatch.delenv(var, raising=False)
    unrelated_cwd = tmp_path / "cwd"
    unrelated_cwd.mkdir()
    monkeypatch.chdir(unrelated_cwd)

    proj = _create_static_project(tmp_path / "proj", marker="runner_cache")
    cfg = FitnessFunctionsConfig(workers=2, cache_dir=".runner_cache")
    with (
        patch("tff.sqlmesh.static_parser.is_sqlmesh_installed", return_value=False),
        patch("tff.sqlmesh.runner.is_sqlmesh_installed", return_value=False),
    ):
        run_all_checks(project_root=proj, config=cfg)

    assert list((proj / ".runner_cache" / "ast").rglob("*.ast"))
    assert not (unrelated_cwd / ".tff_cache").exists()


@pytest.mark.parametrize(
    "prop,expected",
    [
        (", ignored_rules (banselectstar, no_subqueries)", {"banselectstar", "nosubqueries"}),
        (", ignored_rules [BanSelectStar, 'no_missing_owner']", {"banselectstar", "nomissingowner"}),
        (", ignored_rules all", {"all"}),
        (", ignored_rules ()", set()),
        ("", set()),
    ],
)
def test_parse_single_model_file_ignored_rules(tmp_path: Path, prop: str, expected: set[str]) -> None:
    sql_file = tmp_path / "m.sql"
    sql_file.write_text(f"MODEL (name db.m{prop}); SELECT 1 AS id;", encoding="utf-8")
    rep = _parse_single_model_file(sql_file, "duckdb")
    assert rep is not None and rep.ignored_rules == expected


@pytest.mark.parametrize(
    "linter_yaml,checks,sev_override,single_ignored,expected",
    [
        (
            "enabled: true\n  rules: [nomissingowner]\n  warn_rules: [banselectstar]\n  ignored_rules: [nosubqueries]",
            None,
            None,
            False,
            [
                ("banselectstar", "warning", "db.m_plain"),
                ("nomissingowner", "error", "db.m_ignore_star"),
                ("nomissingowner", "error", "db.m_plain"),
            ],
        ),
        (
            "enabled: true\n  rules: [nomissingowner]\n  warn_rules: [banselectstar]\n  ignored_rules: [nosubqueries]",
            ["ban_select_star"],
            None,
            False,
            [("banselectstar", "warning", "db.m_plain")],
        ),
        (
            "enabled: true\n  rules: [nomissingowner]\n  warn_rules: [banselectstar]\n  ignored_rules: [nosubqueries]",
            ["no_missing_owner"],
            None,
            False,
            [
                ("nomissingowner", "error", "db.m_ignore_star"),
                ("nomissingowner", "error", "db.m_plain"),
            ],
        ),
        (
            "enabled: true\n  rules: [nomissingowner]\n  warn_rules: [banselectstar]\n  ignored_rules: [nosubqueries]",
            ["no_subqueries"],
            None,
            False,
            [],
        ),
        (
            "enabled: true\n  rules: [nomissingowner]\n  warn_rules: [banselectstar]\n  ignored_rules: [nosubqueries]",
            ["sql_complexity"],
            None,
            False,
            [],
        ),
        (
            "enabled: true\n  rules: [nomissingowner]\n  warn_rules: [banselectstar]\n  ignored_rules: [nosubqueries]",
            ["ban_select_star"],
            "error",
            False,
            [("banselectstar", "error", "db.m_plain")],
        ),
        (
            "enabled: false\n  rules: [banselectstar]",
            ["ban_select_star"],
            None,
            False,
            [],
        ),
        (
            "enabled: true\n  rules: [banselectstar]",
            ["ban_select_star"],
            None,
            True,
            [],
        ),
    ],
)
def test_static_vs_runtime_parity_explicit_checks_and_ignored_rules(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    linter_yaml: str,
    checks: list[str] | None,
    sev_override: str | None,
    single_ignored: bool,
    expected: list[tuple[str, str, str]],
) -> None:
    from tff.sqlmesh.runner import run_all_checks

    monkeypatch.setattr("sqlmesh.core.constants.SQLMESH_PATH", tmp_path / ".sqlmesh")
    proj = tmp_path / "proj"
    models_dir = proj / "models"
    models_dir.mkdir(parents=True)
    (proj / "config.yaml").write_text(
        "gateways:\n  local:\n    connection:\n      type: duckdb\n"
        f"model_defaults:\n  dialect: duckdb\nlinter:\n  {linter_yaml}\n",
        encoding="utf-8",
    )
    if single_ignored:
        (models_dir / "m_only.sql").write_text(
            "MODEL (name db.m_only, ignored_rules (banselectstar)); SELECT * FROM (SELECT 1 AS id);",
            encoding="utf-8",
        )
    else:
        (models_dir / "m_plain.sql").write_text(
            "MODEL (name db.m_plain); SELECT * FROM (SELECT 1 AS id);", encoding="utf-8"
        )
        (models_dir / "m_ignore_star.sql").write_text(
            "MODEL (name db.m_ignore_star, ignored_rules (banselectstar)); SELECT * FROM (SELECT 1 AS id);",
            encoding="utf-8",
        )
        (models_dir / "m_ignore_all.sql").write_text(
            "MODEL (name db.m_ignore_all, ignored_rules all); SELECT * FROM (SELECT 1 AS id);",
            encoding="utf-8",
        )

    cfg = FitnessFunctionsConfig()
    cfg.rules.ban_select_star.enabled = True
    cfg.rules.no_subqueries.enabled = True
    cfg.rules.metadata.enabled = True
    if sev_override is not None:
        cfg.rules.ban_select_star.severity = sev_override

    def _summarize(findings: list[object]) -> list[tuple[str, str, str]]:
        return sorted(
            (f.check, f.severity, f.model)  # type: ignore[attr-defined]
            for f in findings
            if f.check in {"banselectstar", "nomissingowner", "nosubqueries", "sqlcomplexity"}  # type: ignore[attr-defined]
        )

    runtime_findings, _, _ = run_all_checks(project_root=proj, config=cfg, checks=checks)
    with (
        patch("tff.sqlmesh.static_parser.is_sqlmesh_installed", return_value=False),
        patch("tff.sqlmesh.runner.is_sqlmesh_installed", return_value=False),
    ):
        static_findings, _, _ = run_all_checks(project_root=proj, config=cfg, checks=checks)

    assert _summarize(runtime_findings) == expected
    assert _summarize(static_findings) == expected
