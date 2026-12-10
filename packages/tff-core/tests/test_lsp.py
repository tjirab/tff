"""Tests for AST line/col spans, LSP JSON-RPC server, and tff lsp CLI command."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import sqlglot
from conftest import _make_finding, _make_model

from tff.core.checks.duplicate_ctes import collect_duplicate_cte_findings
from tff.core.checks.join_type_parity import collect_join_type_parity_findings
from tff.core.cli import main
from tff.core.config import FitnessFunctionsConfig, is_safe_mode
from tff.core.rules.ban_select_star import BanSelectStar
from tff.core.rules.base import extract_ast_span
from tff.lsp.server import (
    TffLanguageServer,
    finding_to_lsp_diagnostic,
    group_findings_by_uri,
    read_lsp_message,
    serve_stdio,
    uri_to_path,
    write_lsp_message,
)


def test_extract_ast_span_and_rule_check_spans() -> None:
    assert extract_ast_span(None) == (None, None, None, None)

    class _DummyMeta:
        meta = {"line": 3, "col": 7, "start": 10, "end": 12}

    assert extract_ast_span(_DummyMeta()) == (3, 5, 3, 8)
    assert extract_ast_span(object()) == (None, None, None, None)

    cfg = FitnessFunctionsConfig()
    star_model = _make_model(
        name="mart_orders",
        path="models/marts/mart_orders.sql",
        dialect="duckdb",
        expression=sqlglot.parse_one("SELECT\n  *\nFROM raw_orders", read="duckdb"),
    )
    violation = BanSelectStar(config=cfg).check_model(star_model)
    assert violation is not None
    assert violation.line == 2
    assert violation.col == 3
    assert violation.end_line == 2
    assert violation.end_col == 4

    left = _make_model(
        name="stg_a",
        path="models/staging/stg_a.sql",
        dialect="duckdb",
        columns_to_types={"user_id": "int", "acct_id": "varchar"},
    )
    right = _make_model(
        name="stg_b",
        path="models/staging/stg_b.sql",
        dialect="duckdb",
        columns_to_types={"user_id": "varchar", "acct_id": "int"},
    )
    join_model = _make_model(
        name="mart_join",
        path="models/marts/mart_join.sql",
        dialect="duckdb",
        expression=sqlglot.parse_one(
            "SELECT a.user_id\nFROM stg_a a\nJOIN stg_b b\n  ON a.user_id = b.user_id",
            read="duckdb",
        ),
    )
    using_model = _make_model(
        name="mart_using",
        path="models/marts/mart_using.sql",
        dialect="duckdb",
        expression=sqlglot.parse_one(
            "SELECT user_id\nFROM stg_a\nJOIN stg_b\n  USING (user_id)",
            read="duckdb",
        ),
    )
    join_findings = collect_join_type_parity_findings(
        {"stg_a": left, "stg_b": right, "mart_join": join_model, "mart_using": using_model},
        cfg,
    )
    assert len(join_findings) == 2
    by_model = {f.model: f for f in join_findings}
    assert (by_model["mart_join"].line, by_model["mart_join"].col, by_model["mart_join"].end_line, by_model["mart_join"].end_col) == (4, 6, 4, 27)
    assert (by_model["mart_using"].line, by_model["mart_using"].col, by_model["mart_using"].end_line, by_model["mart_using"].end_col) == (4, 10, 4, 17)

    cte_sql_a = (
        "WITH shared_cte AS (\n"
        "  SELECT a.id, a.val FROM stg_a a JOIN stg_b b ON a.id = b.id WHERE a.val > 10 GROUP BY a.id, a.val\n"
        ")\nSELECT * FROM shared_cte"
    )
    cte_sql_b = (
        "\nWITH other_cte AS (\n"
        "  SELECT a.id, a.val FROM stg_a a JOIN stg_b b ON a.id = b.id WHERE a.val > 10 GROUP BY a.id, a.val\n"
        ")\nSELECT * FROM other_cte"
    )
    dup_models = {
        "m1": _make_model(
            name="m1",
            path="models/marts/m1.sql",
            dialect="duckdb",
            expression=sqlglot.parse_one(cte_sql_a, read="duckdb"),
        ),
        "m2": _make_model(
            name="m2",
            path="models/marts/m2.sql",
            dialect="duckdb",
            expression=sqlglot.parse_one(cte_sql_b, read="duckdb"),
        ),
    }
    dup_findings = collect_duplicate_cte_findings(dup_models, cfg)
    assert len(dup_findings) == 2
    dup_spans = {f.model: (f.line, f.col, f.end_line, f.end_col) for f in dup_findings}
    assert dup_spans == {"m1": (1, 6, 2, 100), "m2": (2, 6, 3, 100)}


@pytest.mark.parametrize(
    "uri,is_file",
    [
        ("file:///tmp/models/test.sql", True),
        ("file://server/share/test.sql", True),
        ("untitled:Untitled-1", False),
        ("", False),
    ],
)
def test_uri_to_path_variants(uri: str, is_file: bool) -> None:
    resolved = uri_to_path(uri)
    if is_file:
        assert resolved is not None and resolved.name == "test.sql"
    else:
        assert resolved is None


def test_finding_to_lsp_diagnostic_and_grouping(tmp_path: Path) -> None:
    f1 = _make_finding(
        check="banselectstar",
        severity="error",
        message="Avoid SELECT *",
        model="m",
        path="models/m.sql",
        line=2,
        col=3,
        end_line=2,
        end_col=4,
    )
    diag = finding_to_lsp_diagnostic(f1)
    assert diag == {
        "range": {"start": {"line": 1, "character": 2}, "end": {"line": 1, "character": 3}},
        "severity": 1,
        "code": "banselectstar",
        "source": "tff",
        "message": "Avoid SELECT *",
    }

    f2 = _make_finding(
        check="duplicate_ctes",
        severity="warning",
        message="Dup CTE",
        model="m",
        path=None,
    )
    diag2 = finding_to_lsp_diagnostic(f2)
    assert diag2["severity"] == 2
    assert diag2["range"] == {
        "start": {"line": 0, "character": 0},
        "end": {"line": 0, "character": 0},
    }

    grouped = group_findings_by_uri([f1, f2], tmp_path)
    expected_uri = (tmp_path / "models/m.sql").resolve().as_uri()
    assert list(grouped) == [expected_uri]
    assert grouped[expected_uri] == [diag]


def test_lsp_framing_and_lifecycle(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[3]
    dbt_proj = repo_root / "examples" / "minimal-dbt-project"
    target_sql = next(dbt_proj.rglob("*.sql")).resolve()
    target_uri = target_sql.as_uri()

    # 1. Message framing roundtrip & malformed header handling
    buf = io.BytesIO()
    write_lsp_message(buf, {"jsonrpc": "2.0", "method": "exit"})
    buf.seek(0)
    assert read_lsp_message(buf) == {"jsonrpc": "2.0", "method": "exit"}
    assert read_lsp_message(io.BytesIO(b"")) is None
    assert read_lsp_message(io.BytesIO(b"Content-Length: 0\r\n\r\n")) is None
    assert read_lsp_message(io.BytesIO(b"Content-Length: 50\r\n\r\nabc")) is None

    # 2. Full stdio session via serve_stdio on real dbt project + live didChange
    stg_customers = (dbt_proj / "models/staging/stg_customers.sql").resolve()
    dim_customers = (dbt_proj / "models/marts/marketing/dim_customers.sql").resolve()
    standalone = tmp_path / "scratch.sql"
    standalone.write_text("SELECT * FROM raw_table", encoding="utf-8")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"rootUri": dbt_proj.as_uri()}},
        {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": {"uri": target_uri, "text": target_sql.read_text(encoding="utf-8")}}},
        {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {"textDocument": {"uri": dim_customers.as_uri()}, "contentChanges": [{"text": "SELECT * FROM raw_orders"}]}},
        {"jsonrpc": "2.0", "method": "textDocument/didSave", "params": {"textDocument": {"uri": target_uri}}},
        {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": {"uri": (tmp_path / "notes.txt").as_uri(), "text": "ignored"}}},
        {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {"textDocument": {"uri": standalone.as_uri()}, "contentChanges": [{"text": "SELECT * FROM raw_table"}]}},
        {"jsonrpc": "2.0", "method": "textDocument/didClose", "params": {"textDocument": {"uri": standalone.as_uri()}}},
        {"jsonrpc": "2.0", "id": 2, "method": "shutdown"},
        {"jsonrpc": "2.0", "method": "exit"},
    ]
    in_bytes = io.BytesIO()
    for msg in messages:
        write_lsp_message(in_bytes, msg)
    in_bytes.seek(0)
    out_bytes = io.BytesIO()

    exit_code = serve_stdio(stdin=in_bytes, stdout=out_bytes)
    assert exit_code == 0

    out_bytes.seek(0)
    responses: list[dict] = []
    while (item := read_lsp_message(out_bytes)) is not None:
        responses.append(item)

    init_resp = next(r for r in responses if r.get("id") == 1)
    assert init_resp["result"]["capabilities"]["textDocumentSync"] == 1
    assert any(r.get("id") == 2 and r.get("result") is None for r in responses)
    diag_uris = [r["params"]["uri"] for r in responses if r.get("method") == "textDocument/publishDiagnostics"]
    assert target_uri in diag_uris
    dim_change_diags = [
        r["params"]["diagnostics"]
        for r in responses
        if r.get("method") == "textDocument/publishDiagnostics" and r["params"]["uri"] == dim_customers.as_uri()
    ][-1]
    assert {d["code"] for d in dim_change_diags} >= {"banselectstar", "martmodelnamingconvention"}

    # 3. Direct unsaved buffer diagnostics inside dbt project & fallback when adapter fails
    assert serve_stdio(stdin=io.BytesIO(b""), stdout=io.BytesIO()) == 0
    emitted: list[dict] = []
    dbt_server = TffLanguageServer(project_root=dbt_proj, writer=emitted.append)
    stg_diags = dbt_server.diagnose_uri(stg_customers.as_uri(), sql_text="SELECT * FROM raw_orders")
    stg_codes = {d["code"] for d in stg_diags}
    assert {"banselectstar", "nomissingnotnull", "nomissinguniquevalues"} <= stg_codes
    with patch("tff.dbt.adapter.DBTAdapter.load_models", side_effect=RuntimeError("boom")):
        fallback_diags = dbt_server.diagnose_uri(stg_customers.as_uri(), sql_text="SELECT * FROM raw_orders")
        assert any(d["code"] == "banselectstar" for d in fallback_diags)
    with patch(
        "tff.dbt.adapter.DBTAdapter.run_checks",
        return_value=(
            [_make_finding(check="join_type_parity", severity="error", model="stg_customers", path="models/staging/stg_customers.sql", message="type mismatch")],
            1,
            ["join_type_parity"],
        ),
    ):
        merged_diags = dbt_server.diagnose_uri(stg_customers.as_uri(), sql_text="SELECT * FROM raw_orders")
        assert {d["code"] for d in merged_diags} >= {"join_type_parity", "banselectstar"}

    fake_other = (dbt_proj / "models/fake.sql").resolve().as_uri()
    dbt_server._published_uris.add(fake_other)
    dbt_server.diagnose_uri(target_uri, sql_text=None)
    assert any(
        p.get("params", {}).get("uri") == fake_other and p["params"]["diagnostics"] == []
        for p in emitted
    )

    empty_server = TffLanguageServer(project_root=tmp_path, writer=emitted.append)
    empty_diags = empty_server.diagnose_uri(standalone.as_uri(), sql_text="SELECT * FROM tbl")
    assert any(d["code"] == "banselectstar" for d in empty_diags)

    (tmp_path / "fitness_functions.yaml").write_text("broken: [", encoding="utf-8")
    (tmp_path / "dbt_project.yml").write_text("name: broken_proj\n", encoding="utf-8")
    unsaved_diags = empty_server.diagnose_uri(standalone.as_uri(), sql_text="SELECT * FROM tbl")
    assert any(d["code"] == "banselectstar" for d in unsaved_diags)

    with patch("tff.lsp.server.serve_stdio", return_value=0) as mock_serve:
        rc = main(["lsp", "--stdio", "--project", str(tmp_path), "--safe-mode"])
        assert rc == 0
        mock_serve.assert_called_once_with(project_root=tmp_path.resolve(), safe_mode=True)

    with patch.object(sys, "stdout", new_callable=io.StringIO):
        assert main(["help", "lsp"]) == 0


def test_lsp_safe_mode_preserved_for_unsaved_buffers() -> None:
    from tff.dbt.adapter import DBTAdapter

    repo_root = Path(__file__).resolve().parents[3]
    dbt_proj = repo_root / "examples" / "minimal-dbt-project"
    stg_customers = (dbt_proj / "models/staging/stg_customers.sql").resolve()

    observed: list[tuple[str, bool]] = []
    orig_run_checks = DBTAdapter.run_checks
    orig_load_models = DBTAdapter.load_models
    orig_check_model = BanSelectStar.check_model

    def spy_run_checks(self, *args, **kwargs):
        observed.append(("run_checks", is_safe_mode()))
        return orig_run_checks(self, *args, **kwargs)

    def spy_load_models(self, *args, **kwargs):
        observed.append(("load_models", is_safe_mode()))
        return orig_load_models(self, *args, **kwargs)

    def spy_check_model(self, model):
        observed.append(("check_model", is_safe_mode()))
        return orig_check_model(self, model)

    assert is_safe_mode() is False
    server = TffLanguageServer(project_root=dbt_proj, safe_mode=True)
    with (
        patch.object(DBTAdapter, "run_checks", spy_run_checks),
        patch.object(DBTAdapter, "load_models", spy_load_models),
        patch.object(BanSelectStar, "check_model", spy_check_model),
    ):
        diags = server.diagnose_uri(
            stg_customers.as_uri(), sql_text="SELECT * FROM raw_orders"
        )

    assert any(d["code"] == "banselectstar" for d in diags)
    assert ("run_checks", True) in observed
    assert ("load_models", True) in observed
    assert ("check_model", True) in observed
    assert is_safe_mode() is False
