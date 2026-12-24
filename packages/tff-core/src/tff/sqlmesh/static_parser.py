"""Zero-dependency static SQLMesh project parser built on PyYAML and SQLGlot."""

from __future__ import annotations

import importlib.util
import logging
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Sequence

import sqlglot
import sqlglot.expressions as exp
import yaml

from tff.core.ast_cache import parse_sql_with_cache
from tff.core.config import is_safe_mode
from tff.core.exceptions import TffConfigError, TffDependencyError, TffError
from tff.core.model import ColumnRepresentation, ModelRepresentation, read_file_safe
from tff.core.parallel import get_max_workers, get_process_pool_threshold
from tff.core.utils.jinja import clean_jinja_for_parsing

logger = logging.getLogger(__name__)

_SQLMESH_YAML_FILES: tuple[str, ...] = (
    "settings.yaml",
    "settings.yml",
    "config.yaml",
    "config.yml",
    "sqlmesh.yaml",
    "sqlmesh.yml",
)

SQLMESH_PYTHON_DIRS: tuple[str, ...] = (
    "macros",
    "models",
    "materializations",
    "signals",
    "linter",
)


def is_sqlmesh_installed() -> bool:
    """Return True if the optional ``sqlmesh`` runtime package can be imported."""
    if "sqlmesh" in sys.modules:
        return sys.modules["sqlmesh"] is not None
    try:
        return importlib.util.find_spec("sqlmesh") is not None
    except Exception:
        return False


def assert_sqlmesh_safe_mode(roots: Sequence[Path]) -> None:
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
        for subdir in SQLMESH_PYTHON_DIRS:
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


def _find_python_runtime_blocker(root: Path) -> Path | None:
    """Return the first Python file requiring the full ``sqlmesh`` runtime, if any."""
    has_yaml = any((root / name).is_file() for name in _SQLMESH_YAML_FILES)
    config_py = root / "config.py"
    if config_py.is_file() and not has_yaml:
        return config_py

    for subdir in SQLMESH_PYTHON_DIRS:
        sub_path = root / subdir
        if not sub_path.is_dir():
            continue
        for py_file in sorted(sub_path.rglob("*.py")):
            if py_file.is_file() and py_file.stat().st_size > 0:
                return py_file
    return None


def assert_static_sqlmesh_supported(roots: Sequence[Path]) -> None:
    """Ensure SQLMesh project roots can be parsed safely without ``sqlmesh`` installed."""
    assert_sqlmesh_safe_mode(roots)
    for root in roots:
        blocker = _find_python_runtime_blocker(root)
        if blocker is not None:
            raise TffDependencyError(
                f"SQLMesh file '{blocker}' requires Python execution, but 'sqlmesh' is not installed.",
                hint='Install SQLMesh support with: pip install "tff-core[sqlmesh]" or uv add "tff-core[sqlmesh]"',
                provider="sqlmesh",
                package_hint="tff-core[sqlmesh]",
            )


def _load_sqlmesh_yaml_config(root: Path) -> dict[str, Any]:
    """Load the first declarative SQLMesh YAML config present in ``root``."""
    for filename in _SQLMESH_YAML_FILES:
        cfg_path = root / filename
        if not cfg_path.is_file():
            continue
        try:
            loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise TffConfigError(
                f"Failed to parse SQLMesh YAML config '{cfg_path}': {exc}",
                path=cfg_path,
            ) from exc
        if isinstance(loaded, dict):
            return loaded
    return {}


def _skip_sql_comment(text: str, i: int) -> int | None:
    """If a SQL line or block comment starts at ``i``, return index right after it."""
    n = len(text)
    if text[i] == "-" and i + 1 < n and text[i + 1] == "-":
        nl = text.find("\n", i)
        return n if nl == -1 else nl + 1
    if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
        end_c = text.find("*/", i + 2)
        return n if end_c == -1 else end_c + 2
    return None


def _find_closing_paren(text: str, open_idx: int) -> int | None:
    """Return index of the matching ``)`` for ``text[open_idx]``, skipping SQL quotes/comments."""
    depth = 0
    in_single = False
    in_double = False
    n = len(text)
    i = open_idx
    while i < n:
        ch = text[i]
        if in_single:
            if ch == "'" and i + 1 < n and text[i + 1] == "'":
                i += 2
                continue
            if ch == "'":
                in_single = False
        elif in_double:
            if ch == '"':
                in_double = False
        elif (comment_end := _skip_sql_comment(text, i)) is not None:
            i = comment_end
            continue
        elif ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _split_top_level_commas(text: str) -> list[str]:
    """Split ``text`` on commas at parenthesis/bracket depth 0, respecting quotes and comments."""
    parts: list[str] = []
    current: list[str] = []
    paren_depth = 0
    bracket_depth = 0
    in_single = False
    in_double = False
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if in_single:
            current.append(ch)
            if ch == "'" and i + 1 < n and text[i + 1] == "'":
                current.append(text[i + 1])
                i += 2
                continue
            if ch == "'":
                in_single = False
        elif in_double:
            current.append(ch)
            if ch == '"':
                in_double = False
        elif (comment_end := _skip_sql_comment(text, i)) is not None:
            current.append(" ")
            i = comment_end
            continue
        elif ch == "'":
            in_single = True
            current.append(ch)
        elif ch == '"':
            in_double = True
            current.append(ch)
        elif ch == "(":
            paren_depth += 1
            current.append(ch)
        elif ch == ")":
            paren_depth = max(0, paren_depth - 1)
            current.append(ch)
        elif ch == "[":
            bracket_depth += 1
            current.append(ch)
        elif ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            current.append(ch)
        elif ch == "," and paren_depth == 0 and bracket_depth == 0:
            part = "".join(current).strip()
            if part:
                parts.append(part)
            current = []
        else:
            current.append(ch)
        i += 1

    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _strip_quotes(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and ((val[0] == "'" and val[-1] == "'") or (val[0] == '"' and val[-1] == '"')):
        return val[1:-1]
    return val


def _parse_identifier_list(raw: str) -> list[str]:
    """Parse ``x``, ``(x, y)``, or ``[x, y]`` into a list of clean identifier strings."""
    cleaned = raw.strip()
    if cleaned.startswith(("(", "[")) and cleaned.endswith((")", "]")):
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        return []
    return [_strip_quotes(item.strip()) for item in _split_top_level_commas(cleaned) if item.strip()]


def _parse_audits(raw: str) -> list[tuple[str, dict[str, Any]]]:
    """Extract ``[(audit_name, {})]`` tuples from a SQLMesh ``audits (...)`` clause."""
    cleaned = raw.strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = cleaned[1:-1].strip()
    audits: list[tuple[str, dict[str, Any]]] = []
    for item in _split_top_level_commas(cleaned):
        match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)", item.strip())
        if match:
            audits.append((match.group(1), {}))
    return audits


def _parse_columns_prop(raw: str) -> dict[str, str]:
    """Parse ``columns (id INT, user_name VARCHAR)`` into ``{col_name: type_str}``."""
    cleaned = raw.strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = cleaned[1:-1].strip()
    cols: dict[str, str] = {}
    for item in _split_top_level_commas(cleaned):
        tokens = item.strip().split(None, 1)
        if len(tokens) == 2:
            cols[_strip_quotes(tokens[0]).lower()] = tokens[1].strip().lower()
    return cols


def _parse_column_descriptions_prop(raw: str) -> dict[str, str]:
    """Parse ``column_descriptions (id = 'Primary key', ...)`` into ``{col_name: desc}``."""
    cleaned = raw.strip()
    if cleaned.startswith(("(", "[")) and cleaned.endswith((")", "]")):
        cleaned = cleaned[1:-1].strip()
    descriptions: dict[str, str] = {}
    for item in _split_top_level_commas(cleaned):
        match = re.match(
            r"^\s*(?:[`\"']([^`\"']+)[`\"']|([A-Za-z_][A-Za-z0-9_]*))\s*(?:=|:|\s)\s*(.+?)\s*$",
            item,
            flags=re.DOTALL,
        )
        if match:
            col_name = (match.group(1) or match.group(2)).strip().lower()
            descriptions[col_name] = _strip_quotes(match.group(3))
    return descriptions


def extract_model_block(sql_text: str) -> tuple[dict[str, str], str]:
    """Extract raw ``MODEL (...)`` property map and remaining SQL query text."""
    match = re.search(r"\bMODEL\s*\(", sql_text, flags=re.IGNORECASE)
    if not match:
        return {}, sql_text.strip()

    open_idx = match.end() - 1
    close_idx = _find_closing_paren(sql_text, open_idx)
    if close_idx is None:
        return {}, sql_text.strip()

    block_body = sql_text[open_idx + 1 : close_idx]
    rest = sql_text[close_idx + 1 :].lstrip()
    if rest.startswith(";"):
        rest = rest[1:].strip()

    props: dict[str, str] = {}
    for entry in _split_top_level_commas(block_body):
        prop_match = re.match(
            r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|:)?\s*(.+?)\s*$",
            entry,
            flags=re.DOTALL,
        )
        if prop_match:
            props[prop_match.group(1).lower()] = prop_match.group(2).strip()
    return props, rest


def _infer_projection_type(node: exp.Expr) -> str | None:
    """Infer coarse SQL column data type from literal/cast AST nodes."""
    inner = node.this if isinstance(node, exp.Alias) else node
    if isinstance(inner, exp.Cast):
        return inner.to.sql().lower()
    if isinstance(inner, exp.Literal):
        return "varchar" if inner.is_string else ("double" if "." in str(inner.this) else "int")
    return None


def _extract_query_ast_and_deps(
    sql_body: str,
    dialect: str,
) -> tuple[exp.Expr | None, set[str], dict[str, str]]:
    """Parse SQL body into primary query AST, upstream table dependencies, and inferred types."""
    if not sql_body.strip():
        return None, set(), {}

    cleaned = clean_jinja_for_parsing(sql_body, provider="sqlmesh")
    parsed_ast = parse_sql_with_cache(cleaned, dialect=dialect)
    if parsed_ast is None or not isinstance(parsed_ast, exp.Query):
        try:
            statements = [s for s in sqlglot.parse(cleaned, read=dialect) if s is not None]
            query_stmt = next((s for s in reversed(statements) if isinstance(s, exp.Query)), None)
            parsed_ast = query_stmt or (statements[-1] if statements else parsed_ast)
        except Exception:
            parsed_ast = None

    if parsed_ast is None:
        return None, set(), {}

    cte_names = {cte.alias_or_name.lower() for cte in parsed_ast.find_all(exp.CTE) if cte.alias_or_name}
    depends_on: set[str] = set()
    for tbl in parsed_ast.find_all(exp.Table):
        if not tbl.db and tbl.name.lower() in cte_names:
            continue
        table_parts = [p for p in (tbl.catalog, tbl.db, tbl.name) if p]
        if table_parts:
            depends_on.add(".".join(table_parts))

    inferred_cols: dict[str, str] = {}
    if isinstance(parsed_ast, exp.Query):
        for sel in parsed_ast.selects:
            col_name = sel.alias_or_name
            if not col_name or col_name == "*":
                continue
            inferred_type = _infer_projection_type(sel)
            if inferred_type:
                inferred_cols[col_name.lower()] = inferred_type

    return parsed_ast, depends_on, inferred_cols


def _parse_single_model_file(
    sql_file: Path,
    default_dialect: str,
) -> ModelRepresentation | None:
    """Parse one SQLMesh ``.sql`` model file statically into ``ModelRepresentation``."""
    raw_text = (
        read_file_safe(
            sql_file,
            raise_on_error=True,
            expected_type="SQL file",
        )
        or ""
    )
    props, sql_body = extract_model_block(raw_text)
    if not props and not sql_body:
        return None

    name_raw = props.get("name")
    model_name = _strip_quotes(name_raw) if name_raw else sql_file.stem
    dialect = _strip_quotes(props["dialect"]).lower() if "dialect" in props else default_dialect

    kind_raw = props.get("kind", "FULL").upper()
    kind_prefix = kind_raw.split("(", 1)[0].strip()
    kind_head = kind_prefix.split()[0] if kind_prefix else "FULL"
    is_symbolic = kind_head in ("EMBEDDED", "EXTERNAL")
    is_external = kind_head == "EXTERNAL"
    materialized = "view" if kind_head == "VIEW" else "table"

    owner = _strip_quotes(props["owner"]) if "owner" in props else None
    description = _strip_quotes(props["description"]) if "description" in props else None
    grains = _parse_identifier_list(props["grain"]) if "grain" in props else (
        _parse_identifier_list(props["grains"]) if "grains" in props else []
    )
    tags = _parse_identifier_list(props["tags"]) if "tags" in props else []
    audits = _parse_audits(props["audits"]) if "audits" in props else []

    parsed_ast, depends_on, inferred_cols = _extract_query_ast_and_deps(sql_body, dialect)
    if "depends_on" in props:
        depends_on.update(_parse_identifier_list(props["depends_on"]))

    explicit_cols = _parse_columns_prop(props["columns"]) if "columns" in props else {}
    col_descriptions = (
        _parse_column_descriptions_prop(props["column_descriptions"])
        if "column_descriptions" in props
        else {}
    )
    merged_cols = {**inferred_cols, **explicit_cols}
    for col_name in col_descriptions:
        merged_cols.setdefault(col_name, "unknown")
    columns = {
        col_name: ColumnRepresentation(
            name=col_name,
            data_type=dtype,
            description=col_descriptions.get(col_name),
        )
        for col_name, dtype in merged_cols.items()
    }

    return ModelRepresentation(
        name=model_name,
        path=str(sql_file.resolve()),
        dialect=dialect,
        is_symbolic=is_symbolic,
        is_external=is_external,
        columns_to_types=dict(merged_cols),
        columns=columns,
        depends_on=depends_on,
        description=description,
        owner=owner,
        grains=grains,
        audits=audits,
        materialized=materialized,
        query=sql_body.rstrip(";").strip() or None,
        raw_code=raw_text,
        expression=parsed_ast,
        tags=tags,
        meta={},
        provider="sqlmesh",
    )


def _normalize_dependency_references(models: dict[str, ModelRepresentation]) -> None:
    """Resolve model ``depends_on`` references to canonical loaded model keys when unambiguous."""
    lower_to_key = {k.lower(): k for k in models}
    for model in models.values():
        resolved: set[str] = set()
        for dep in model.depends_on:
            resolved.add(lower_to_key.get(dep.lower(), dep))
        model.depends_on = resolved


def _parse_single_model_file_task(
    task: tuple[Path, str],
) -> ModelRepresentation | None:
    """Top-level worker entry point for parallel static SQLMesh model parsing."""
    sql_file, default_dialect = task
    return _parse_single_model_file(sql_file, default_dialect=default_dialect)


def _parse_model_tasks(
    tasks: Sequence[tuple[Path, str]],
    *,
    max_workers: int | None = None,
    pool_threshold: int | None = None,
) -> list[ModelRepresentation]:
    """Parse collected ``(sql_file, dialect)`` tasks sequentially or via a process pool."""
    if not tasks:
        return []

    workers = get_max_workers(override=max_workers)
    threshold = get_process_pool_threshold(pool_threshold)

    if workers <= 1 or len(tasks) < threshold:
        parsed = [_parse_single_model_file_task(task) for task in tasks]
    else:
        try:
            pool_size = min(workers, len(tasks))
            chunksize = max(1, len(tasks) // (pool_size * 4))
            with ProcessPoolExecutor(max_workers=pool_size) as executor:
                parsed = list(
                    executor.map(
                        _parse_single_model_file_task,
                        tasks,
                        chunksize=chunksize,
                    )
                )
        except TffError:
            raise
        except Exception as exc:
            logger.debug(
                "ProcessPoolExecutor encountered an issue in static SQLMesh parser (%s), "
                "falling back to sequential parsing",
                exc,
            )
            parsed = [_parse_single_model_file_task(task) for task in tasks]

    return [rep for rep in parsed if rep is not None]


def load_sqlmesh_models_static(
    project_root: Path | Sequence[Path],
    dialect: str | None = None,
    *,
    max_workers: int | None = None,
    pool_threshold: int | None = None,
) -> dict[str, ModelRepresentation]:
    """Load declarative SQLMesh models via static YAML + SQLGlot parsing."""
    roots = [project_root] if isinstance(project_root, Path) else list(project_root)
    assert_static_sqlmesh_supported(roots)

    tasks: list[tuple[Path, str]] = []
    for root in roots:
        yaml_cfg = _load_sqlmesh_yaml_config(root)
        defaults = yaml_cfg.get("model_defaults")
        yaml_dialect = defaults.get("dialect") if isinstance(defaults, dict) else None
        resolved_dialect = str(dialect or yaml_dialect or "duckdb").lower()

        models_dir = root / "models"
        if not models_dir.is_dir():
            continue

        for sql_file in sorted(models_dir.rglob("*.sql")):
            tasks.append((sql_file, resolved_dialect))

    models = {
        rep.name: rep
        for rep in _parse_model_tasks(
            tasks,
            max_workers=max_workers,
            pool_threshold=pool_threshold,
        )
    }
    _normalize_dependency_references(models)
    return models
