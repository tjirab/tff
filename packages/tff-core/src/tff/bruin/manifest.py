"""Manifest and project loader for Bruin pipelines."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

import yaml

from tff.core.config import SKIP_DIRS as _SKIP_DIRS
from tff.core.model import ColumnRepresentation, ModelRepresentation, read_file_safe
from tff.core.utils.jinja import BRUIN_SQL_HEADER_RE, clean_bruin_for_parsing

if TYPE_CHECKING:
    from tff.core.config import FitnessFunctionsConfig

logger = logging.getLogger(__name__)

_PY_HEADER_RE = re.compile(
    r'(?:"""|\'\'\')\s*@bruin\b(.*?)@bruin\s*(?:"""|\'\'\')',
    re.DOTALL,
)
_R_HEADER_RE = re.compile(r'(["\'])\s*@bruin\b(.*?)@bruin\s*\1', re.DOTALL)

BRUIN_ASSET_TYPE_TO_DIALECT: dict[str, str] = {
    "bq.sql": "bigquery",
    "sf.sql": "snowflake",
    "duckdb.sql": "duckdb",
    "pg.sql": "postgres",
    "rs.sql": "redshift",
    "ms.sql": "tsql",
    "mssql.sql": "tsql",
    "synapse.sql": "tsql",
    "athena.sql": "athena",
    "trino.sql": "trino",
    "clickhouse.sql": "clickhouse",
    "databricks.sql": "databricks",
    "oracle.sql": "oracle",
    "mysql.sql": "mysql",
    "sqlite.sql": "sqlite",
    "spark.sql": "spark",
}

_CONNECTION_TO_DIALECT: dict[str, str] = {
    "google_cloud_platform": "bigquery",
    "bigquery": "bigquery",
    "snowflake": "snowflake",
    "duckdb": "duckdb",
    "postgres": "postgres",
    "postgresql": "postgres",
    "redshift": "redshift",
    "mssql": "tsql",
    "synapse": "tsql",
    "athena": "athena",
    "trino": "trino",
    "clickhouse": "clickhouse",
    "databricks": "databricks",
    "oracle": "oracle",
    "mysql": "mysql",
    "sqlite": "sqlite",
    "spark": "spark",
}

_INCREMENTAL_STRATEGIES = frozenset(
    {"append", "delete+insert", "merge", "time_interval", "scd2_by_time", "scd2_by_column"}
)

_EXTERNAL_SYMBOLIC_TYPES = frozenset({"ingestr", "seed", "empty"})


def _asset_stem(path: Path) -> str:
    """Return canonical asset file stem, stripping double extensions like '.asset.yml'."""
    name = path.name
    for suffix in (".asset.yml", ".asset.yaml"):
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return path.stem


def _resolve_assets_base_dir(
    resolved_pipeline_dir: Path,
    *,
    display_pipeline_dir: Path | None = None,
) -> Path | None:
    """Resolve a pipeline's assets base directory once (assets/ if present, else pipeline dir)."""
    assets_dir = resolved_pipeline_dir / "assets"
    if assets_dir.is_dir() or assets_dir.is_symlink():
        return _resolve_path_safe(
            assets_dir,
            subject=f"Bruin assets directory '{(display_pipeline_dir or resolved_pipeline_dir) / 'assets'}'",
        )
    return resolved_pipeline_dir


def _default_asset_name(
    file_path: Path,
    pipeline_dir: Path | None = None,
    *,
    resolved_file: Path | None = None,
    resolved_pipeline_dir: Path | None = None,
    resolved_assets_dir: Path | None = None,
) -> str:
    """Derive Bruin's path-based default asset name (e.g. 'schema.table') when name is omitted."""
    stem = _asset_stem(file_path)
    if resolved_assets_dir is not None:
        resolved_base: Path | None = resolved_assets_dir
    else:
        root_dir = (
            resolved_pipeline_dir
            if resolved_pipeline_dir is not None
            else (pipeline_dir.resolve() if pipeline_dir is not None else None)
        )
        resolved_base = _resolve_assets_base_dir(root_dir) if root_dir is not None else None
    if resolved_base is not None:
        try:
            target = resolved_file if resolved_file is not None else file_path.resolve()
            rel = target.relative_to(resolved_base)
            dir_parts = [p for p in rel.parent.parts if p and p != "."]
            if dir_parts:
                return ".".join([*dir_parts, stem])
        except ValueError:
            pass
    return stem


def _register_model(
    mapped: dict[str, ModelRepresentation],
    model: ModelRepresentation,
    file_path: Path,
    base_dir: Path | None = None,
    *,
    resolved_file: Path | None = None,
    resolved_base_dir: Path | None = None,
) -> None:
    """Insert a model into mapped, disambiguating duplicate asset names instead of overwriting."""
    key = model.name
    if key not in mapped:
        mapped[key] = model
        return

    effective_base = (
        resolved_base_dir
        if resolved_base_dir is not None
        else (base_dir.resolve() if base_dir is not None else None)
    )
    try:
        rel = (
            (
                resolved_file if resolved_file is not None else file_path.resolve()
            )
            .relative_to(effective_base)
            .as_posix()
            if effective_base is not None
            else str(file_path)
        )
    except ValueError:
        rel = file_path.name
    base_candidate = f"{key} ({rel})"
    candidate = base_candidate
    suffix = 2
    while candidate in mapped:
        candidate = f"{base_candidate} #{suffix}"
        suffix += 1
    logger.warning(
        "Duplicate Bruin asset name '%s' at '%s'; disambiguating key to avoid dropping asset.",
        model.name,
        rel,
    )
    mapped[candidate] = model


def _merge_models(
    target: dict[str, ModelRepresentation],
    incoming: dict[str, ModelRepresentation],
    *,
    base_dir: Path | None = None,
    resolved_base_dir: Path | None = None,
) -> None:
    """Merge incoming model mapping into target, disambiguating colliding keys via _register_model."""
    for key, model in incoming.items():
        if key not in target:
            target[key] = model
            continue
        file_path = Path(model.path) if model.path else Path(key)
        _register_model(
            target,
            model,
            file_path,
            base_dir=base_dir,
            resolved_base_dir=resolved_base_dir,
        )


def strip_bruin_header(sql: str) -> str:
    """Remove /* @bruin ... @bruin */ metadata comment blocks from a SQL asset."""
    return clean_bruin_for_parsing(sql)


def _parse_yaml_mapping(raw_yaml: str) -> dict[str, Any]:
    """Parse a YAML string into a dictionary, returning {} on invalid or non-dict input."""
    try:
        parsed = yaml.safe_load(raw_yaml)
        return parsed if isinstance(parsed, dict) else {}
    except Exception as exc:
        logger.debug("Failed to parse Bruin YAML block: %s", exc)
        return {}


def _load_yaml_file(path: Path) -> dict[str, Any]:
    """Read and parse a YAML file into a dictionary safely."""
    try:
        return _parse_yaml_mapping(path.read_text(encoding="utf-8"))
    except OSError as exc:
        logger.debug("Failed to read %s: %s", path, exc)
        return {}


def _discover_pipeline_dirs(project_root: Path) -> list[Path]:
    """Discover Bruin pipeline directories under project_root."""
    for name in ("pipeline.yml", "pipeline.yaml"):
        if (project_root / name).is_file():
            return [project_root]

    discovered: list[Path] = []
    for root, dirs, files in os.walk(project_root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        if "pipeline.yml" in files or "pipeline.yaml" in files:
            discovered.append(Path(root))
            dirs[:] = []
    return discovered


def _resolve_path_safe(path: Path, *, subject: str) -> Path | None:
    """Resolve path, logging a warning and returning None on symlink loops or OS errors."""
    try:
        resolved = path.resolve()
        # Python 3.13+ Path.resolve(strict=False) silently returns unresolved symlink loops
        # instead of raising RuntimeError; stat() forces the OS to detect ELOOP while
        # still permitting non-existent paths (e.g. inline manifest assets).
        try:
            resolved.stat()
        except FileNotFoundError:
            pass
        return resolved
    except (RuntimeError, OSError) as exc:
        logger.warning("Skipping %s: failed to resolve path: %s", subject, exc)
        return None


def _resolve_bounded_path(
    path: Path,
    resolved_root: Path,
    *,
    kind: str,
    display_root: Path,
) -> Path | None:
    """Resolve path and verify it stays within resolved_root, logging and returning None otherwise."""
    resolved = _resolve_path_safe(path, subject=f"{kind} '{path}'")
    if resolved is None:
        return None
    if not resolved.is_relative_to(resolved_root):
        logger.warning(
            "Skipping %s '%s': path resolves outside pipeline directory '%s'.",
            kind,
            path,
            display_root,
        )
        return None
    return resolved


def _load_pipeline_config(
    pipeline_dir: Path,
    *,
    resolved_pipeline_dir: Path | None = None,
) -> tuple[dict[str, Any], bool]:
    """Load pipeline.yml or pipeline.yaml and report whether a valid bounded config exists."""
    resolved_dir = (
        resolved_pipeline_dir
        if resolved_pipeline_dir is not None
        else pipeline_dir.resolve()
    )
    for name in ("pipeline.yml", "pipeline.yaml"):
        p = pipeline_dir / name
        is_file = p.is_file()
        if is_file or p.is_symlink():
            resolved_p = _resolve_bounded_path(
                p,
                resolved_dir,
                kind="Bruin pipeline config",
                display_root=pipeline_dir,
            )
            if resolved_p is None or not is_file:
                return {}, False
            return _load_yaml_file(resolved_p), True
    return {}, False


def _load_pipeline_settings(
    pipeline_dir: Path,
    *,
    resolved_pipeline_dir: Path | None = None,
) -> dict[str, Any]:
    """Load pipeline.yml or pipeline.yaml from a pipeline directory."""
    settings, _ = _load_pipeline_config(
        pipeline_dir,
        resolved_pipeline_dir=resolved_pipeline_dir,
    )
    return settings


def _resolve_dialect(
    explicit_dialect: str | None,
    asset_type: str,
    pipeline_settings: dict[str, Any],
) -> str:
    """Resolve SQLGlot dialect from explicit override, asset type, or pipeline default connections."""
    if explicit_dialect:
        return explicit_dialect.lower()

    norm_type = asset_type.strip().lower()
    if norm_type in BRUIN_ASSET_TYPE_TO_DIALECT:
        return BRUIN_ASSET_TYPE_TO_DIALECT[norm_type]

    default_conns = pipeline_settings.get("default_connections") or {}
    if isinstance(default_conns, dict):
        for conn_key in default_conns:
            mapped = _CONNECTION_TO_DIALECT.get(str(conn_key).strip().lower())
            if mapped:
                return mapped

    return "duckdb"


def _classify_asset_kind(asset_type: str, file_suffix: str) -> tuple[bool, bool, bool]:
    """Return (is_sql, is_external, is_symbolic) for a Bruin asset."""
    norm_type = asset_type.strip().lower()
    if norm_type in _EXTERNAL_SYMBOLIC_TYPES or norm_type.startswith("ingestr") or ".sensor." in norm_type:
        return False, True, True
    if norm_type.endswith(".sql") or norm_type == "sql":
        return True, False, False
    if norm_type in ("python", "r"):
        return False, False, False
    if file_suffix == ".sql":
        return True, False, False
    if file_suffix in (".py", ".r"):
        return False, False, False
    return False, True, True


def _resolve_materialization(mat_cfg: Any) -> str:
    """Map Bruin materialization config to tff materialized category."""
    if not isinstance(mat_cfg, dict):
        return "table"
    mat_type = str(mat_cfg.get("type") or "").lower()
    mat_strategy = str(mat_cfg.get("strategy") or "").lower()
    if mat_type == "view":
        return "view"
    if mat_strategy in _INCREMENTAL_STRATEGIES or "incremental" in mat_type:
        return "incremental"
    return "table"


def _extract_columns_and_audits(
    asset_meta: dict[str, Any],
) -> tuple[dict[str, str], dict[str, ColumnRepresentation], list[str], list[tuple[str, dict[str, Any]]]]:
    """Extract columns, types, primary-key grains, and column/custom checks as tff audits."""
    columns_to_types: dict[str, str] = {}
    columns: dict[str, ColumnRepresentation] = {}
    grains: list[str] = []
    audits: list[tuple[str, dict[str, Any]]] = []

    raw_cols = asset_meta.get("columns") or []
    if isinstance(raw_cols, list):
        for col in raw_cols:
            if not isinstance(col, dict):
                continue
            col_name = str(col.get("name") or "").strip()
            if not col_name:
                continue
            col_name_norm = col_name.lower()
            col_type = str(col.get("type") or "unknown").lower()
            col_tags = [str(t) for t in (col.get("tags") or [])]
            col_meta = dict(col.get("meta") or {})
            if col.get("primary_key"):
                grains.append(col_name)
                col_meta.setdefault("primary_key", True)

            columns_to_types[col_name_norm] = col_type
            columns[col_name_norm] = ColumnRepresentation(
                name=col_name,
                data_type=col_type,
                description=col.get("description"),
                tags=col_tags,
                meta=col_meta,
            )

            for chk in col.get("checks") or []:
                if not isinstance(chk, dict):
                    continue
                chk_name = str(chk.get("name") or "").strip().lower()
                if not chk_name:
                    continue
                extra = {k: v for k, v in chk.items() if k != "name"}
                payload = {"columns": [col_name], **extra}
                if chk_name == "not_null":
                    audits.append(("not_null", payload))
                elif chk_name == "unique":
                    audits.append(("unique_values", payload))
                else:
                    audits.append((chk_name, payload))

    for custom in asset_meta.get("custom_checks") or []:
        if isinstance(custom, dict):
            audits.append(
                (
                    "custom_check",
                    {
                        "name": str(custom.get("name") or ""),
                        "query": str(custom.get("query") or ""),
                    },
                )
            )

    return columns_to_types, columns, grains, audits


def _extract_depends_on(asset_meta: dict[str, Any]) -> set[str]:
    """Extract upstream asset dependency identifiers from Bruin asset metadata."""
    deps: set[str] = set()
    raw_deps = asset_meta.get("depends") or asset_meta.get("upstreams") or []
    if isinstance(raw_deps, list):
        for dep in raw_deps:
            if isinstance(dep, str) and dep.strip():
                deps.add(dep.strip())
            elif isinstance(dep, dict):
                val = dep.get("value") or dep.get("name")
                if isinstance(val, str) and val.strip():
                    deps.add(val.strip())
    return deps


def _resolve_dependencies_keys(models: dict[str, ModelRepresentation]) -> None:
    """Normalize model.depends_on entries so unprefixed names match canonical keys when unambiguous."""
    short_to_keys: dict[str, list[str]] = {}
    for key, model in models.items():
        short_name = model.name.split(".")[-1]
        short_to_keys.setdefault(model.name, []).append(key)
        if short_name != model.name:
            short_to_keys.setdefault(short_name, []).append(key)

    for model in models.values():
        normalized: set[str] = set()
        for dep in model.depends_on:
            if dep in models:
                normalized.add(dep)
            elif dep in short_to_keys and len(short_to_keys[dep]) == 1:
                normalized.add(short_to_keys[dep][0])
            else:
                normalized.add(dep)
        model.depends_on = normalized


def _build_model_representation(
    asset_meta: dict[str, Any],
    *,
    file_path: Path,
    sql_body: str | None,
    pipeline_settings: dict[str, Any],
    dialect: str | None,
    pipeline_dir: Path | None = None,
    resolved_file: Path | None = None,
    resolved_pipeline_dir: Path | None = None,
    resolved_assets_dir: Path | None = None,
) -> ModelRepresentation:
    """Build a ModelRepresentation from parsed Bruin asset metadata and optional SQL body."""
    default_cfg = pipeline_settings.get("default") or {}
    raw_type = asset_meta.get("type") or (
        default_cfg.get("type") if isinstance(default_cfg, dict) else None
    ) or ""
    asset_type = str(raw_type).strip()
    is_sql, is_external, is_symbolic = _classify_asset_kind(
        asset_type, file_path.suffix.lower()
    )

    resolved_path = resolved_file if resolved_file is not None else file_path.resolve()
    effective_pipeline_dir = (
        resolved_pipeline_dir
        if resolved_pipeline_dir is not None
        else (pipeline_dir.resolve() if pipeline_dir is not None else None)
    )
    name = str(
        asset_meta.get("name")
        or _default_asset_name(
            file_path,
            pipeline_dir,
            resolved_file=resolved_path,
            resolved_pipeline_dir=effective_pipeline_dir,
            resolved_assets_dir=resolved_assets_dir,
        )
    )
    resolved_dialect = _resolve_dialect(dialect, asset_type, pipeline_settings)
    materialized = _resolve_materialization(asset_meta.get("materialization"))
    columns_to_types, columns, grains, audits = _extract_columns_and_audits(asset_meta)
    depends_on = _extract_depends_on(asset_meta)

    tags = [str(t) for t in (asset_meta.get("tags") or [])]
    extra_meta: dict[str, Any] = {}
    if isinstance(asset_meta.get("meta"), dict):
        extra_meta.update(asset_meta["meta"])
    if asset_type:
        extra_meta["bruin_type"] = asset_type
    if isinstance(asset_meta.get("parameters"), dict):
        extra_meta["parameters"] = asset_meta["parameters"]

    query_text = sql_body if is_sql and sql_body is not None else ""
    if effective_pipeline_dir is not None and not resolved_path.is_relative_to(effective_pipeline_dir):
        model_path = ""
    else:
        model_path = str(resolved_path)
    return ModelRepresentation(
        name=name,
        path=model_path,
        dialect=resolved_dialect,
        is_symbolic=is_symbolic,
        is_external=is_external,
        columns_to_types=columns_to_types,
        columns=columns,
        depends_on=depends_on,
        description=asset_meta.get("description"),
        owner=asset_meta.get("owner"),
        grains=grains,
        audits=audits,
        query=query_text,
        raw_code=query_text,
        materialized=materialized,
        expression=None,
        tags=tags,
        meta=extra_meta,
        provider="bruin",
    )


def _find_manifest_file(
    manifest_path: Path | str | None, project_root: Path
) -> Path | None:
    """Validate and resolve an explicit Bruin manifest JSON path if provided."""
    if not manifest_path:
        return None
    p = Path(manifest_path)
    if not p.is_absolute():
        p = project_root / p
    if p.is_dir():
        import errno
        from tff.core.exceptions import normalize_os_error

        raise normalize_os_error(
            IsADirectoryError(errno.EISDIR, "Is a directory", str(p)),
            path=p,
            operation="read",
            expected_type="Bruin manifest file",
            provider="bruin",
            hint=f"Expected '{p}' to be a JSON file, but found a directory.",
        )
    if p.is_file():
        return p

    from tff.core.exceptions import TffManifestNotFoundError

    raise TffManifestNotFoundError(
        f"Specified Bruin manifest not found at: '{p}'",
        provider="bruin",
        path=p,
        hint="Verify that the manifest JSON file exists and the path is correctly specified.",
    )


def _compile_via_cli(pipeline_dir: Path) -> dict[str, Any] | None:
    """Attempt to parse a Bruin pipeline using `bruin internal parse-pipeline`."""
    from tff.core.config import is_safe_mode

    if is_safe_mode() or os.environ.get("TFF_DISABLE_BRUIN_CLI_COMPILATION") in ("1", "true", "True"):
        return None

    bruin_bin = shutil.which("bruin")
    if not bruin_bin:
        return None

    try:
        proc = subprocess.run(
            [bruin_bin, "internal", "parse-pipeline", str(pipeline_dir)],
            cwd=str(pipeline_dir),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = json.loads(proc.stdout)
            if isinstance(parsed, dict):
                return parsed
    except Exception as exc:
        logger.debug("Bruin CLI invocation failed for %s: %s", pipeline_dir, exc)
    return None


def _parse_pipeline_json(
    data: dict[str, Any] | list[Any],
    project_root: Path,
    dialect: str | None = None,
) -> dict[str, ModelRepresentation]:
    """Parse JSON output from `bruin internal parse-pipeline` into ModelRepresentation objects."""
    pipelines = data if isinstance(data, list) else [data]
    mapped: dict[str, ModelRepresentation] = {}
    resolved_root = project_root.resolve()
    resolved_assets_dir = (
        _resolve_assets_base_dir(resolved_root, display_pipeline_dir=project_root)
        or resolved_root
    )

    for pipeline in pipelines:
        if not isinstance(pipeline, dict):
            continue
        assets = pipeline.get("assets") or []
        if not isinstance(assets, list):
            continue

        pipeline_settings = {
            "default": pipeline.get("default") or {},
            "default_connections": pipeline.get("default_connections") or {},
        }

        for asset in assets:
            if not isinstance(asset, dict):
                continue
            def_file = asset.get("definition_file") or {}
            exec_file = asset.get("executable_file") or {}
            raw_path = (
                (def_file.get("path") if isinstance(def_file, dict) else None)
                or (exec_file.get("path") if isinstance(exec_file, dict) else None)
                or asset.get("path")
                or ""
            )
            file_path = Path(raw_path)
            if raw_path and not file_path.is_absolute():
                file_path = project_root / file_path
            if not raw_path:
                file_path = project_root / "assets" / f"{asset.get('name', 'asset')}.sql"
            resolved_file = _resolve_path_safe(
                file_path,
                subject=f"Bruin asset '{asset.get('name') or raw_path or 'asset'}' (path '{file_path}')",
            )
            if resolved_file is None:
                continue

            sql_body: str | None = None
            content = exec_file.get("content") if isinstance(exec_file, dict) else None
            if isinstance(content, str) and file_path.suffix.lower() == ".sql":
                sql_body = strip_bruin_header(content)
            elif file_path.suffix.lower() == ".sql":
                if not resolved_file.is_relative_to(resolved_root):
                    logger.warning(
                        "Skipping disk read for Bruin asset '%s': path '%s' is outside project root '%s'.",
                        asset.get("name") or raw_path or "asset",
                        file_path,
                        project_root,
                    )
                elif resolved_file.is_file():
                    disk_content = read_file_safe(resolved_file)
                    sql_body = strip_bruin_header(disk_content) if disk_content is not None else ""

            model = _build_model_representation(
                asset,
                file_path=file_path,
                sql_body=sql_body,
                pipeline_settings=pipeline_settings,
                dialect=dialect,
                pipeline_dir=project_root,
                resolved_file=resolved_file,
                resolved_pipeline_dir=resolved_root,
                resolved_assets_dir=resolved_assets_dir,
            )
            _register_model(
                mapped,
                model,
                file_path,
                base_dir=project_root,
                resolved_file=resolved_file,
                resolved_base_dir=resolved_root,
            )

    _resolve_dependencies_keys(mapped)
    return mapped


def _iter_asset_files(
    pipeline_dir: Path,
    *,
    resolved_pipeline_dir: Path,
    resolved_assets_dir: Path | None,
) -> list[tuple[Path, Path]]:
    """Collect (asset_path, resolved_asset_path) pairs inside a pipeline directory."""
    if resolved_assets_dir is None:
        return []
    if not resolved_assets_dir.is_relative_to(resolved_pipeline_dir):
        logger.warning(
            "Skipping Bruin assets directory '%s': path resolves outside pipeline directory '%s'.",
            pipeline_dir / "assets",
            pipeline_dir,
        )
        return []
    files: list[tuple[Path, Path]] = []
    for root, dirs, filenames in os.walk(resolved_assets_dir):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for fname in sorted(filenames):
            lower = fname.lower()
            if lower.endswith((".sql", ".py", ".r", ".asset.yml", ".asset.yaml")):
                candidate = Path(root) / fname
                resolved_candidate = _resolve_bounded_path(
                    candidate,
                    resolved_pipeline_dir,
                    kind="Bruin asset",
                    display_root=pipeline_dir,
                )
                if resolved_candidate is None:
                    continue
                files.append((candidate, resolved_candidate))
    return files


def _load_pipeline_from_sources(
    pipeline_dir: Path,
    dialect: str | None = None,
) -> dict[str, ModelRepresentation]:
    """Parse a Bruin pipeline directly from pipeline.yml and assets/ without CLI."""
    resolved_pipeline_dir = pipeline_dir.resolve()
    pipeline_settings, has_pipeline_config = _load_pipeline_config(
        pipeline_dir,
        resolved_pipeline_dir=resolved_pipeline_dir,
    )
    resolved_assets_dir = _resolve_assets_base_dir(
        resolved_pipeline_dir,
        display_pipeline_dir=pipeline_dir,
    )
    mapped: dict[str, ModelRepresentation] = {}

    for asset_path, resolved_asset_path in _iter_asset_files(
        pipeline_dir,
        resolved_pipeline_dir=resolved_pipeline_dir,
        resolved_assets_dir=resolved_assets_dir,
    ):
        lower_name = asset_path.name.lower()
        asset_meta: dict[str, Any] = {}
        sql_body: str | None = None

        if lower_name.endswith((".asset.yml", ".asset.yaml")):
            asset_meta = _load_yaml_file(resolved_asset_path)
            if not asset_meta:
                continue
        elif lower_name.endswith(".sql"):
            content = read_file_safe(resolved_asset_path)
            if content is None:
                continue
            match = BRUIN_SQL_HEADER_RE.search(content)
            if match:
                asset_meta = _parse_yaml_mapping(match.group(1))
            elif not has_pipeline_config:
                continue
            sql_body = strip_bruin_header(content)
        elif lower_name.endswith((".py", ".r")):
            content = read_file_safe(resolved_asset_path)
            if content is None:
                continue
            match = _PY_HEADER_RE.search(content)
            if not match and lower_name.endswith(".r"):
                r_match = _R_HEADER_RE.search(content)
                if not r_match:
                    continue
                asset_meta = _parse_yaml_mapping(r_match.group(2))
            elif match:
                asset_meta = _parse_yaml_mapping(match.group(1))
            else:
                continue
        else:  # pragma: no cover
            continue

        model = _build_model_representation(
            asset_meta,
            file_path=asset_path,
            sql_body=sql_body,
            pipeline_settings=pipeline_settings,
            dialect=dialect,
            pipeline_dir=pipeline_dir,
            resolved_file=resolved_asset_path,
            resolved_pipeline_dir=resolved_pipeline_dir,
            resolved_assets_dir=resolved_assets_dir,
        )
        _register_model(
            mapped,
            model,
            asset_path,
            base_dir=pipeline_dir,
            resolved_file=resolved_asset_path,
            resolved_base_dir=resolved_pipeline_dir,
        )

    return mapped


def load_bruin_models(
    project_root: Path | Sequence[Path],
    manifest_path: Path | str | None = None,
    dialect: str | None = None,
    max_workers: int | None = None,
    config: FitnessFunctionsConfig | None = None,
) -> dict[str, ModelRepresentation]:
    """Load Bruin assets via precompiled JSON, local CLI parsing, or static source parsing."""
    from tff.core.adapter import normalize_project_roots
    from tff.core.parallel import precompute_model_asts

    roots = normalize_project_roots(project_root)
    if len(roots) > 1:
        merged: dict[str, ModelRepresentation] = {}
        for root in roots:
            _merge_models(
                merged,
                load_bruin_models(
                    root,
                    manifest_path=manifest_path,
                    dialect=dialect,
                    max_workers=max_workers,
                    config=config,
                ),
            )
        _resolve_dependencies_keys(merged)
        return merged

    root_path = roots[0]

    # Tier 1: Explicit precompiled JSON manifest
    manifest_file = _find_manifest_file(manifest_path, root_path)
    if manifest_file:
        try:
            data = json.loads(manifest_file.read_text(encoding="utf-8"))
            models = _parse_pipeline_json(data, root_path, dialect=dialect)
            precompute_model_asts(
                models,
                project_root=root_path,
                config=config,
                max_workers=max_workers,
            )
            return models
        except Exception as exc:
            from tff.core.exceptions import TffError, TffManifestError, normalize_os_error

            if isinstance(exc, TffError):
                raise exc
            if isinstance(exc, OSError):
                raise normalize_os_error(
                    exc,
                    path=manifest_file,
                    operation="read",
                    expected_type="Bruin manifest file",
                    provider="bruin",
                ) from exc
            raise TffManifestError(
                f"Failed to parse Bruin manifest '{manifest_file}': {exc}",
                provider="bruin",
                path=manifest_file,
                hint="Ensure the manifest contains valid JSON from 'bruin internal parse-pipeline'.",
                original_error=exc,
            ) from exc

    # Discover pipeline directories (single pipeline at root or multi-pipeline repo)
    pipeline_dirs = _discover_pipeline_dirs(root_path)
    if not pipeline_dirs:
        pipeline_dirs = [root_path]

    resolved_root = root_path.resolve()
    models: dict[str, ModelRepresentation] = {}
    for p_dir in pipeline_dirs:
        # Tier 2: Local `bruin internal parse-pipeline` CLI
        cli_data = _compile_via_cli(p_dir)
        if cli_data:
            try:
                _merge_models(
                    models,
                    _parse_pipeline_json(cli_data, p_dir, dialect=dialect),
                    base_dir=root_path,
                    resolved_base_dir=resolved_root,
                )
                continue
            except Exception as exc:
                logger.debug("Failed to parse Bruin CLI output for %s: %s", p_dir, exc)

        # Tier 3: Static source parsing
        _merge_models(
            models,
            _load_pipeline_from_sources(p_dir, dialect=dialect),
            base_dir=root_path,
            resolved_base_dir=resolved_root,
        )

    _resolve_dependencies_keys(models)
    precompute_model_asts(
        models,
        project_root=root_path,
        config=config,
        max_workers=max_workers,
    )
    return models
