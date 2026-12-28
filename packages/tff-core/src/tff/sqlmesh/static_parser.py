"""Zero-dependency static SQLMesh project parser built on PyYAML and SQLGlot."""

from __future__ import annotations

import fnmatch
import importlib.util
import logging
import re
import sys
from collections import Counter, deque
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Sequence

import sqlglot
import sqlglot.expressions as exp
import yaml

from tff.core.ast_cache import (
    get_ast_cache_dir,
    is_cache_enabled,
    parse_sql_with_cache,
)
from tff.core.config import is_safe_mode
from tff.core.exceptions import TffConfigError, TffDependencyError, TffError
from tff.core.model import ColumnRepresentation, ModelRepresentation, read_file_safe
from tff.core.parallel import get_max_workers, get_process_pool_threshold
from tff.core.registry import normalize_check_name
from tff.core.utils.jinja import clean_jinja_for_parsing

if TYPE_CHECKING:
    from tff.core.config import FitnessFunctionsConfig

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

_DEFAULT_IGNORE_PATTERNS: tuple[str, ...] = (".ipynb_checkpoints/*",)

_STRING_FUNCTIONS = (
    exp.Lower,
    exp.Upper,
    exp.Trim,
    exp.Concat,
    exp.ConcatWs,
    exp.Substring,
    exp.DPipe,
    exp.ToChar,
)

_DATE_FUNCTIONS = (
    exp.Date,
    exp.TsOrDsToDate,
    exp.CurrentDate,
)

_TIMESTAMP_FUNCTIONS = (
    exp.DateTrunc,
    exp.TimestampTrunc,
    exp.DatetimeTrunc,
    exp.Timestamp,
    exp.TsOrDsToTimestamp,
    exp.Datetime,
    exp.CurrentTimestamp,
)


@dataclass(frozen=True)
class SqlmeshLinterConfig:
    """Declarative SQLMesh ``linter`` configuration parsed from YAML."""

    configured: bool = False
    enabled: bool = False
    rules: frozenset[str] = frozenset()
    warn_rules: frozenset[str] = frozenset()
    ignored_rules: frozenset[str] = frozenset()

    def rule_mode(
        self, candidate_names: Sequence[str] | set[str]
    ) -> Literal["default", "error", "warning", "skip"]:
        """Return effective static rule mode for ``candidate_names``."""
        if not self.configured:
            return "default"
        if not self.enabled:
            return "skip"
        norm_candidates = {normalize_check_name(n) for n in candidate_names if n}
        if "all" in self.ignored_rules or bool(norm_candidates & self.ignored_rules):
            return "skip"
        if "all" in self.rules or bool(norm_candidates & self.rules):
            return "error"
        if "all" in self.warn_rules or bool(norm_candidates & self.warn_rules):
            return "warning"
        return "skip"


def _parse_rule_name_set(raw: Any) -> frozenset[str]:
    """Normalize a YAML rule list or scalar string into a frozenset of check names."""
    if isinstance(raw, str):
        return frozenset({normalize_check_name(raw)}) if raw.strip() else frozenset()
    if isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset(
            normalize_check_name(str(item)) for item in raw if str(item).strip()
        )
    return frozenset()


def parse_sqlmesh_linter_config(yaml_cfg: dict[str, Any]) -> SqlmeshLinterConfig:
    """Extract declarative ``linter`` settings from parsed SQLMesh YAML config."""
    linter_raw = yaml_cfg.get("linter")
    if not isinstance(linter_raw, dict):
        return SqlmeshLinterConfig()
    return SqlmeshLinterConfig(
        configured=True,
        enabled=bool(linter_raw.get("enabled", False)),
        rules=_parse_rule_name_set(linter_raw.get("rules")),
        warn_rules=_parse_rule_name_set(linter_raw.get("warn_rules")),
        ignored_rules=_parse_rule_name_set(linter_raw.get("ignored_rules")),
    )


def load_sqlmesh_linter_config(root: Path) -> SqlmeshLinterConfig:
    """Load declarative SQLMesh ``linter`` settings from ``root``."""
    return parse_sqlmesh_linter_config(_load_sqlmesh_yaml_config(root))


def _sanitize_ignore_pattern(pattern: str) -> str | None:
    """Validate and normalize a relative YAML ignore pattern, rejecting traversal and absolute paths."""
    normalized = pattern.strip().replace("\\", "/")
    if not normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return None
    parts = [part for part in normalized.split("/") if part and part != "."]
    if not parts or any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def _parse_ignore_patterns(yaml_cfg: dict[str, Any]) -> list[str]:
    """Parse and sanitize ``ignore_patterns`` from SQLMesh YAML config with default fallback."""
    raw = yaml_cfg.get("ignore_patterns")
    if isinstance(raw, str):
        sanitized = _sanitize_ignore_pattern(raw)
        return [sanitized] if sanitized else []
    if isinstance(raw, list):
        return [
            sanitized
            for item in raw
            if isinstance(item, str) and (sanitized := _sanitize_ignore_pattern(item))
        ]
    return list(_DEFAULT_IGNORE_PATTERNS)


def _match_glob_segments(
    path_parts: tuple[str, ...], pattern_parts: tuple[str, ...]
) -> bool:
    """Match relative path segments against glob segments with ``**`` support."""
    n = len(path_parts)
    m = len(pattern_parts)
    dp = [[False] * (m + 1) for _ in range(n + 1)]
    dp[n][m] = True
    for j in range(m - 1, -1, -1):
        if pattern_parts[j] == "**":
            dp[n][j] = dp[n][j + 1]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            pat = pattern_parts[j]
            if pat == "**":
                dp[i][j] = dp[i][j + 1] or dp[i + 1][j]
            elif fnmatch.fnmatchcase(path_parts[i], pat):
                dp[i][j] = dp[i + 1][j + 1]
    return dp[0][0]


def _is_path_ignored(
    filepath: Path, resolved_root: Path, ignore_patterns: Sequence[str]
) -> bool:
    """Return True if ``filepath`` escapes ``resolved_root`` or matches any safe ignore pattern."""
    resolved_file = filepath.resolve()
    if not resolved_file.is_relative_to(resolved_root):
        return True
    if not ignore_patterns:
        return False
    rel_parts = resolved_file.relative_to(resolved_root).parts
    for pattern in ignore_patterns:
        pat_parts = tuple(pattern.split("/"))
        if any(
            _match_glob_segments(rel_parts[start:], pat_parts)
            for start in range(len(rel_parts))
        ):
            return True
    return False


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


def _find_closing_delimiter(
    text: str, open_idx: int, opener: str, closer: str
) -> int | None:
    """Return index of the matching ``closer`` for ``text[open_idx]``, skipping SQL quotes/comments."""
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
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _find_closing_paren(text: str, open_idx: int) -> int | None:
    """Return index of the matching ``)`` for ``text[open_idx]``, skipping SQL quotes/comments."""
    return _find_closing_delimiter(text, open_idx, "(", ")")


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
    if len(val) >= 2 and val[0] in ("'", '"') and val[-1] == val[0]:
        quote = val[0]
        i = 1
        end = len(val) - 1
        while i < end:
            if val[i] == quote:
                if i + 1 < end and val[i + 1] == quote:
                    i += 2
                    continue
                return val
            i += 1
        return val[1:-1]
    return val


def _parse_identifier_list(raw: str) -> list[str]:
    """Parse ``x``, ``(x, y)``, or ``[x, y]`` into a list of clean identifier strings."""
    cleaned = raw.strip()
    if (
        cleaned.startswith("(")
        and _find_closing_delimiter(cleaned, 0, "(", ")") == len(cleaned) - 1
    ) or (
        cleaned.startswith("[")
        and _find_closing_delimiter(cleaned, 0, "[", "]") == len(cleaned) - 1
    ):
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


def _lookup_upstream_schema(
    table: exp.Table,
    upstream_schemas: dict[str, dict[str, str]],
) -> dict[str, str]:
    """Find the best matching upstream column schema map for ``table``."""
    name = table.name.lower() if table.name else ""
    db = table.db.lower() if table.db else ""
    cat = table.catalog.lower() if table.catalog else ""
    candidates: list[str] = []
    if cat and db:
        candidates.append(f"{cat}.{db}.{name}")
    if db:
        candidates.append(f"{db}.{name}")
    elif name:
        candidates.append(name)
    for candidate in candidates:
        if candidate in upstream_schemas:
            return upstream_schemas[candidate]
    return {}


def _infer_expr_type(
    node: exp.Expr,
    source_schemas: dict[str, dict[str, str]],
) -> str | None:
    """Infer coarse SQL column data type from literal, cast, function, or column AST nodes."""
    inner = node.this if isinstance(node, exp.Alias) else node
    while isinstance(inner, exp.Paren) and inner.this is not None:
        inner = inner.this
    if isinstance(inner, exp.Cast):
        return inner.to.sql().lower()
    if isinstance(inner, exp.Literal):
        return "varchar" if inner.is_string else ("double" if "." in str(inner.this) else "int")
    if isinstance(inner, exp.Boolean):
        return "boolean"
    if isinstance(inner, _STRING_FUNCTIONS):
        return "varchar"
    if isinstance(inner, _DATE_FUNCTIONS):
        return "date"
    if isinstance(inner, _TIMESTAMP_FUNCTIONS):
        return "timestamp"
    if isinstance(inner, exp.Coalesce):
        args = [inner.this] if inner.this is not None else []
        args.extend(inner.expressions)
        for arg in args:
            inferred = _infer_expr_type(arg, source_schemas)
            if inferred:
                return inferred
        return None
    if isinstance(inner, exp.Column):
        col_name = inner.name.lower()
        if inner.table:
            return source_schemas.get(inner.table.lower(), {}).get(col_name)
        for schema in source_schemas.values():
            if col_name in schema:
                return schema[col_name]
    return None


def _copy_star_columns(
    target: list[tuple[str | None, str | None]],
    src_schema: dict[str, str],
    except_cols: set[str],
) -> None:
    """Append non-excluded column types from ``src_schema`` into ``target`` without duplicating existing typed names."""
    existing = {name for name, dtype in target if name and dtype}
    for col_name, dtype in src_schema.items():
        if col_name not in except_cols and col_name not in existing:
            target.append((col_name, dtype))
            existing.add(col_name)


def _merge_set_operation_columns(
    left_cols: list[tuple[str | None, str | None]],
    right_cols: list[tuple[str | None, str | None]],
    *,
    by_name: bool,
) -> list[tuple[str | None, str | None]]:
    """Merge inferred column schemas for a SQL set operation, preserving left-branch column names."""
    if not right_cols:
        return left_cols

    if by_name:
        right_by_name = {name: dtype for name, dtype in right_cols if name and dtype}
        merged = [
            (name, dtype or (right_by_name.get(name) if name else None))
            for name, dtype in left_cols
        ]
        left_names = {name for name, _ in left_cols if name}
        for name, dtype in right_cols:
            if name and name not in left_names:
                merged.append((name, dtype))
                left_names.add(name)
        return merged

    if len(left_cols) != len(right_cols):
        return left_cols

    return [
        (name, dtype or right_dtype)
        for (name, dtype), (_, right_dtype) in zip(left_cols, right_cols, strict=True)
    ]


def _infer_query_columns(
    query: exp.Query,
    upstream_schemas: dict[str, dict[str, str]],
    cte_schemas: dict[str, dict[str, str]] | None = None,
) -> list[tuple[str | None, str | None]]:
    """Propagate ordered inferred ``(name, type)`` columns across CTEs, subqueries, set operations, and ``SELECT *``."""
    if isinstance(query, exp.Subquery):
        return (
            _infer_query_columns(query.this, upstream_schemas, cte_schemas)
            if isinstance(query.this, exp.Query)
            else []
        )

    local_ctes = dict(cte_schemas or {})
    with_ = query.args.get("with_")
    if with_ is not None:
        for cte in with_.expressions:
            if cte.alias_or_name and isinstance(cte.this, exp.Query):
                local_ctes[cte.alias_or_name.lower()] = _infer_query_column_types(
                    cte.this, upstream_schemas, local_ctes
                )

    if isinstance(query, exp.SetOperation):
        left_cols = (
            _infer_query_columns(query.this, upstream_schemas, local_ctes)
            if isinstance(query.this, exp.Query)
            else []
        )
        right_cols = (
            _infer_query_columns(query.expression, upstream_schemas, local_ctes)
            if isinstance(query.expression, exp.Query)
            else []
        )
        return _merge_set_operation_columns(
            left_cols,
            right_cols,
            by_name=bool(query.args.get("by_name")),
        )

    sources: list[exp.Expr] = []
    from_ = query.args.get("from_")
    if from_ is not None and from_.this is not None:
        sources.append(from_.this)
    for join in query.args.get("joins") or []:
        if join.this is not None:
            sources.append(join.this)

    source_schemas: dict[str, dict[str, str]] = {}
    for idx, src in enumerate(sources):
        if isinstance(src, exp.Subquery) and isinstance(src.this, exp.Query):
            alias = src.alias.lower() if src.alias else f"__subquery_{idx}"
            source_schemas[alias] = _infer_query_column_types(
                src.this, upstream_schemas, local_ctes
            )
        elif isinstance(src, exp.Table):
            alias = src.alias.lower() if src.alias else src.name.lower()
            if not src.db and src.name.lower() in local_ctes:
                source_schemas[alias] = local_ctes[src.name.lower()]
            else:
                source_schemas[alias] = _lookup_upstream_schema(src, upstream_schemas)

    inferred: list[tuple[str | None, str | None]] = []
    for sel in query.selects:
        if isinstance(sel, exp.Star):
            except_cols = {
                c.name.lower() for c in (sel.args.get("except_") or []) if c.name
            }
            for src_schema in source_schemas.values():
                _copy_star_columns(inferred, src_schema, except_cols)
            continue
        if isinstance(sel, exp.Column) and isinstance(sel.this, exp.Star):
            except_cols = {
                c.name.lower() for c in (sel.this.args.get("except_") or []) if c.name
            }
            _copy_star_columns(
                inferred,
                source_schemas.get(sel.table.lower(), {}),
                except_cols,
            )
            continue
        raw_name = sel.alias_or_name
        col_name = raw_name.lower() if raw_name and raw_name != "*" else None
        inferred.append((col_name, _infer_expr_type(sel, source_schemas)))

    return inferred


def _infer_query_column_types(
    query: exp.Query,
    upstream_schemas: dict[str, dict[str, str]],
    cte_schemas: dict[str, dict[str, str]] | None = None,
) -> dict[str, str]:
    """Propagate inferred column types across CTEs, subqueries, set operations, ``SELECT *``, and upstream models."""
    return {
        col_name: dtype
        for col_name, dtype in _infer_query_columns(query, upstream_schemas, cte_schemas)
        if col_name and dtype
    }


def _extract_query_ast_and_deps(
    sql_body: str,
    dialect: str,
    *,
    cache_dir: Path | None = None,
    cache_enabled: bool = True,
) -> tuple[exp.Expr | None, set[str], dict[str, str]]:
    """Parse SQL body into primary query AST, upstream table dependencies, and inferred types."""
    if not sql_body.strip():
        return None, set(), {}

    cleaned = clean_jinja_for_parsing(sql_body, provider="sqlmesh")
    parsed_ast = parse_sql_with_cache(
        cleaned,
        dialect=dialect,
        cache_dir=cache_dir,
        enabled=cache_enabled,
    )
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

    inferred_cols = (
        _infer_query_column_types(parsed_ast, {})
        if isinstance(parsed_ast, exp.Query)
        else {}
    )

    return parsed_ast, depends_on, inferred_cols


def _parse_single_model_file(
    sql_file: Path,
    default_dialect: str,
    *,
    cache_dir: Path | None = None,
    cache_enabled: bool = True,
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
    ignored_rules = (
        {
            normalize_check_name(rule)
            for rule in _parse_identifier_list(props["ignored_rules"])
            if rule.strip()
        }
        if "ignored_rules" in props
        else set()
    )

    parsed_ast, depends_on, inferred_cols = _extract_query_ast_and_deps(
        sql_body,
        dialect,
        cache_dir=cache_dir,
        cache_enabled=cache_enabled,
    )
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
        ignored_rules=ignored_rules,
        provider="sqlmesh",
    )


def _canonicalize_model_name(name: str) -> str:
    """Return a lowercase, quote-stripped dot-separated identifier for matching."""
    parts = [part.strip().strip('"`[]') for part in name.strip().split(".")]
    return ".".join(part for part in parts if part).lower()


def _normalize_dependency_references(models: dict[str, ModelRepresentation]) -> None:
    """Resolve model ``depends_on`` references to canonical loaded model keys when unambiguous."""
    lower_to_key: dict[str, str] = {}
    two_part_matches: dict[str, list[str]] = {}
    short_matches: dict[str, list[str]] = {}
    for key in models:
        clean = _canonicalize_model_name(key)
        lower_to_key[clean] = key
        parts = clean.split(".")
        if len(parts) > 2:
            two_part_matches.setdefault(".".join(parts[-2:]), []).append(key)
        if len(parts) > 1:
            short_matches.setdefault(parts[-1], []).append(key)

    unique_two_part = {
        alias: keys[0]
        for alias, keys in two_part_matches.items()
        if len(keys) == 1
    }
    unique_short = {
        alias: keys[0]
        for alias, keys in short_matches.items()
        if len(keys) == 1
    }

    for model_key, model in models.items():
        resolved: set[str] = set()
        for dep in model.depends_on:
            clean_dep = _canonicalize_model_name(dep)
            if clean_dep in lower_to_key:
                resolved.add(lower_to_key[clean_dep])
            elif clean_dep in unique_two_part and unique_two_part[clean_dep] != model_key:
                resolved.add(unique_two_part[clean_dep])
            elif clean_dep in unique_short and unique_short[clean_dep] != model_key:
                resolved.add(unique_short[clean_dep])
            else:
                resolved.add(dep)
        model.depends_on = resolved


def _topological_model_order(models: dict[str, ModelRepresentation]) -> list[str]:
    """Return model keys in topological upstream-first order, tolerating cycles."""
    in_degree: dict[str, int] = {name: 0 for name in models}
    dependents: dict[str, list[str]] = {name: [] for name in models}

    for name, model in models.items():
        for dep in model.depends_on:
            if dep in models and dep != name:
                in_degree[name] += 1
                dependents[dep].append(name)

    queue = deque(name for name, deg in in_degree.items() if deg == 0)
    ordered: list[str] = []
    while queue:
        current = queue.popleft()
        ordered.append(current)
        for nxt in dependents[current]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if len(ordered) < len(models):
        seen = set(ordered)
        ordered.extend(name for name in models if name not in seen)
    return ordered


def _collect_ambiguous_partial_aliases(
    model_names: Iterable[str],
) -> tuple[set[str], set[str]]:
    """Return canonical 2-part and short aliases shared by multiple loaded models."""
    two_part_counts: Counter[str] = Counter()
    short_counts: Counter[str] = Counter()
    for name in model_names:
        clean = _canonicalize_model_name(name)
        parts = clean.split(".")
        if len(parts) >= 2:
            two_part_counts[".".join(parts[-2:])] += 1
        short_counts[parts[-1]] += 1
    ambiguous_two_part = {
        alias for alias, count in two_part_counts.items() if count > 1
    }
    ambiguous_short = {
        alias for alias, count in short_counts.items() if count > 1
    }
    return ambiguous_two_part, ambiguous_short


def _register_upstream_schema(
    upstream_schemas: dict[str, dict[str, str]],
    model_name: str,
    col_types: dict[str, str],
    *,
    ambiguous_two_part: set[str] | frozenset[str] = frozenset(),
    ambiguous_short: set[str] | frozenset[str] = frozenset(),
) -> None:
    """Register canonical and unambiguous db-qualified/short table aliases for ``col_types``."""
    if not col_types:
        return
    clean = _canonicalize_model_name(model_name)
    upstream_schemas[clean] = col_types
    parts = clean.split(".")
    if len(parts) > 2:
        two_part = ".".join(parts[-2:])
        if two_part not in ambiguous_two_part:
            upstream_schemas.setdefault(two_part, col_types)
    if len(parts) > 1:
        short = parts[-1]
        if short not in ambiguous_short:
            upstream_schemas.setdefault(short, col_types)


def _propagate_column_types(models: dict[str, ModelRepresentation]) -> None:
    """Propagate inferred column types from upstream models through CTEs and ``SELECT *``."""
    ambiguous_two_part, ambiguous_short = _collect_ambiguous_partial_aliases(models)
    upstream_schemas: dict[str, dict[str, str]] = {}
    for model_name in _topological_model_order(models):
        model = models[model_name]
        if isinstance(model.expression, exp.Query):
            propagated = _infer_query_column_types(model.expression, upstream_schemas)
            for col_name, dtype in propagated.items():
                existing = model.columns_to_types.get(col_name)
                if existing is not None and existing != "unknown":
                    continue
                model.columns_to_types[col_name] = dtype
                if col_name in model.columns:
                    model.columns[col_name].data_type = dtype
                else:
                    model.columns[col_name] = ColumnRepresentation(
                        name=col_name,
                        data_type=dtype,
                    )
        _register_upstream_schema(
            upstream_schemas,
            model_name,
            {
                k.lower(): v
                for k, v in model.columns_to_types.items()
                if v and v.lower() != "unknown"
            },
            ambiguous_two_part=ambiguous_two_part,
            ambiguous_short=ambiguous_short,
        )


def _parse_single_model_file_task(
    task: tuple[Path, str, str | None, bool],
) -> ModelRepresentation | None:
    """Top-level worker entry point for parallel static SQLMesh model parsing."""
    sql_file, default_dialect, cache_dir_str, cache_enabled = task
    cache_dir = Path(cache_dir_str) if cache_dir_str else None
    return _parse_single_model_file(
        sql_file,
        default_dialect=default_dialect,
        cache_dir=cache_dir,
        cache_enabled=cache_enabled,
    )


def _parse_model_tasks(
    tasks: Sequence[tuple[Path, str, str | None, bool]],
    *,
    config: FitnessFunctionsConfig | None = None,
    max_workers: int | None = None,
    pool_threshold: int | None = None,
) -> list[ModelRepresentation]:
    """Parse collected ``(sql_file, dialect, cache_dir, cache_enabled)`` tasks sequentially or via a process pool."""
    if not tasks:
        return []

    workers = get_max_workers(config=config, override=max_workers)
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
    config: FitnessFunctionsConfig | None = None,
    max_workers: int | None = None,
    pool_threshold: int | None = None,
    cache_dir: Path | str | None = None,
) -> dict[str, ModelRepresentation]:
    """Load declarative SQLMesh models via static YAML + SQLGlot parsing."""
    roots = [project_root] if isinstance(project_root, Path) else list(project_root)
    assert_static_sqlmesh_supported(roots)

    primary_root = roots[0] if roots else None
    cache_enabled = is_cache_enabled(config)
    custom_cache = (
        cache_dir
        if cache_dir is not None
        else (getattr(config, "cache_dir", None) if config else None)
    )
    resolved_cache_dir = (
        get_ast_cache_dir(primary_root, custom_dir=custom_cache)
        if cache_enabled
        else None
    )
    cache_dir_str = str(resolved_cache_dir) if resolved_cache_dir is not None else None

    tasks: list[tuple[Path, str, str | None, bool]] = []
    for root in roots:
        yaml_cfg = _load_sqlmesh_yaml_config(root)
        defaults = yaml_cfg.get("model_defaults")
        yaml_dialect = defaults.get("dialect") if isinstance(defaults, dict) else None
        resolved_dialect = str(dialect or yaml_dialect or "duckdb").lower()

        resolved_root = root.resolve()
        ignore_patterns = _parse_ignore_patterns(yaml_cfg)

        models_dir = root / "models"
        if not models_dir.is_dir():
            continue

        for sql_file in sorted(models_dir.rglob("*.sql")):
            if _is_path_ignored(sql_file, resolved_root, ignore_patterns):
                continue
            tasks.append((sql_file, resolved_dialect, cache_dir_str, cache_enabled))

    models = {
        rep.name: rep
        for rep in _parse_model_tasks(
            tasks,
            config=config,
            max_workers=max_workers,
            pool_threshold=pool_threshold,
        )
    }
    _normalize_dependency_references(models)
    _propagate_column_types(models)
    return models
