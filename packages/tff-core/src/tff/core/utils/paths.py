"""Path helpers for layer and domain resolution."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator, Sequence

from tff.core.config import DEFAULT_LAYER_ORDER, DEFAULT_LAYER_PREFIXES, SKIP_DIRS


def get_relative_path(
    file_path: str | Path,
    project_root: Path | Sequence[Path] | None = None,
) -> str:
    """Normalize file path to a relative path with forward slashes."""
    path_obj = Path(file_path)
    if project_root is not None:
        roots = [project_root] if isinstance(project_root, Path) else list(project_root)
        for r in roots:
            try:
                if path_obj.is_absolute():
                    rel = path_obj.relative_to(r.resolve())
                else:
                    rel = path_obj
                return str(rel).replace("\\", "/")
            except ValueError:
                pass
    try:
        if path_obj.is_absolute():
            rel = path_obj.relative_to(Path.cwd().resolve())
            return str(rel).replace("\\", "/")
    except ValueError:
        pass
    return str(path_obj).replace("\\", "/")


def is_finding_in_files(
    finding: dict[str, Any] | Any,
    modified_files: set[str],
    project_root: Path | Sequence[Path] | None = None,
    repo_root: Path | None = None,
) -> bool:
    """Check whether a finding belongs to one of the modified files."""
    if not modified_files:
        return False

    if isinstance(finding, dict):
        raw_path = finding.get("path")
        model = finding.get("model")
    else:
        raw_path = getattr(finding, "path", None)
        model = getattr(finding, "model", None)

    path_str = str(raw_path or "").replace("\\", "/")
    roots = (
        [project_root]
        if isinstance(project_root, Path)
        else list(project_root)
        if project_root is not None
        else []
    )
    rel_proj_strs = (
        [get_relative_path(path_str, r) for r in roots]
        if (path_str and roots)
        else ([path_str] if path_str else [])
    )

    for mf in modified_files:
        norm_mf = mf.replace("\\", "/")
        for candidate in (path_str, *rel_proj_strs):
            if candidate and (norm_mf == candidate or norm_mf.endswith(f"/{candidate}")):
                return True
        if model and Path(norm_mf).stem == model:
            return True
    return False



def _find_base_index(parts: tuple[str, ...]) -> int:
    for base in ("models", "definitions", "assets"):
        if base in parts:
            return parts.index(base)
    raise ValueError("None of 'models', 'definitions', or 'assets' found in path")


def get_layer_from_path(path: str, layer_order: list[str] | None = None) -> str | None:
    parts = Path(path).parts
    try:
        models_index = _find_base_index(parts)
        if layer_order is None:
            layer_order = DEFAULT_LAYER_ORDER

        if layer_order:
            for part in parts[models_index + 1:]:
                if part in layer_order:
                    return part

        return parts[models_index + 1]
    except (ValueError, IndexError):
        return None


def get_marts_domain_from_path(path: str, layer_name: str = "marts") -> str | None:
    parts = Path(path).parts
    try:
        models_index = _find_base_index(parts)
        layer_index = None
        for i, part in enumerate(parts[models_index + 1:], start=models_index + 1):
            if part == layer_name:
                layer_index = i
                break

        if layer_index is None:
            return None

        if layer_index == models_index + 1:
            return parts[models_index + 2]
        else:
            return parts[models_index + 1]
    except (ValueError, IndexError):
        return None


def get_layer_and_domain(
    path: str, layer_order: list[str] | None = None
) -> tuple[str | None, str | None]:
    parts = Path(path).parts
    try:
        models_index = _find_base_index(parts)
        if layer_order is None:
            layer_order = DEFAULT_LAYER_ORDER

        layer = None
        layer_index = None
        if layer_order:
            for i, part in enumerate(parts[models_index + 1:], start=models_index + 1):
                if part in layer_order:
                    layer = part
                    layer_index = i
                    break

        if layer is None:
            layer = parts[models_index + 1]
            layer_index = models_index + 1

        if layer_index == models_index + 1:
            if len(parts) > models_index + 2:
                domain = parts[models_index + 2]
            else:
                domain = None
        else:
            domain = parts[models_index + 1]

        if domain:
            for ext in (".asset.yml", ".asset.yaml", ".sql", ".sqlx", ".py", ".r", ".yml", ".yaml"):
                if domain.lower().endswith(ext):
                    domain = domain[:-len(ext)]
                    break

        return layer, domain
    except (ValueError, IndexError):
        return None, None


def model_path_relative(model) -> str | None:
    if isinstance(model, dict):
        path = model.get("path") or model.get("_path")
    elif isinstance(model, (str, Path)):
        path = str(model)
    else:
        path = getattr(model, "path", getattr(model, "_path", None))
    if not path:
        return None
    try:
        parts = Path(path).parts
        idx = _find_base_index(parts)
        return str(Path(*parts[idx:]))
    except ValueError:
        return str(path)


def _infer_layer_from_prefix(
    model: Any,
    layer_order: list[str] | None,
    prefixes: dict[str, str] | None,
) -> str | None:
    """Infer layer from model filename stem or name prefix if mapped layer is in layer_order."""
    if not prefixes:
        return None
    candidates: list[str] = []
    path = getattr(model, "path", getattr(model, "_path", None))
    if path:
        candidates.append(Path(path).stem.lower())
    name = getattr(model, "name", None)
    if name:
        short = str(name).replace('"', "").rsplit(".", 1)[-1].lower()
        if short not in candidates:
            candidates.append(short)
    for prefix, target_layer in sorted(
        prefixes.items(), key=lambda kv: len(kv[0]), reverse=True
    ):
        norm_prefix = prefix.lower()
        if any(c.startswith(norm_prefix) for c in candidates):
            if layer_order is None or target_layer in layer_order:
                return target_layer
    return None


def resolve_layer_and_domain(
    model,
    layer_order: list[str] | None = None,
    marts_layer: str = "marts",
    prefixes: dict[str, str] | None = None,
) -> tuple[str | None, str | None]:
    if layer_order is None:
        layer_order = DEFAULT_LAYER_ORDER
    active_prefixes = DEFAULT_LAYER_PREFIXES if prefixes is None else prefixes

    # 1. Try path first
    layer = None
    domain = None
    inferred_folder_domain = None
    path = getattr(model, "path", getattr(model, "_path", None))
    if path:
        layer, domain = get_layer_and_domain(path, layer_order=layer_order)
        try:
            parts = Path(path).parts
            base_idx = _find_base_index(parts)
            if len(parts) > base_idx + 2 and (
                not layer_order or parts[base_idx + 1] not in layer_order
            ):
                inferred_folder_domain = parts[base_idx + 1]
        except ValueError:
            pass

    # Check if the resolved layer is actually a valid layer in layer_order
    if not layer or (layer_order and layer not in layer_order):
        layer = None
        domain = None

    # 2. Fall back to meta/tags for layer
    meta = getattr(model, "meta", {}) or {}
    tags = getattr(model, "tags", []) or []

    if not layer:
        if "layer" in meta:
            layer = str(meta["layer"])
        if not layer and tags:
            for tag in tags:
                if layer_order and tag in layer_order:
                    layer = tag
                    break

    # 3. Fall back to model naming prefixes (when target layer exists in layer_order)
    if not layer:
        layer = _infer_layer_from_prefix(model, layer_order, active_prefixes)

    # 4. Fall back to meta/tags/folder for domain
    if not domain:
        if "domain" in meta:
            domain = str(meta["domain"])
        if not domain and tags:
            for tag in tags:
                if tag.startswith("domain:"):
                    domain = tag.split(":", 1)[1]
                    break
        if not domain and layer and inferred_folder_domain:
            domain = inferred_folder_domain

    return layer, domain


def should_run_for_model(
    rule_config: Any,
    model: Any,
    layers_config: Any = None,
) -> bool:
    """Evaluate skip_layers / only_layers against both path folders and inferred layers."""
    if not getattr(rule_config, "enabled", True):
        return False
    layer_order = (
        getattr(layers_config, "order", None) if layers_config is not None else None
    )
    prefixes = (
        getattr(layers_config, "prefixes", None) if layers_config is not None else None
    )
    path = getattr(model, "path", getattr(model, "_path", None))
    raw_path_layer = get_layer_from_path(path, layer_order=layer_order) if path else None
    skip_layers = getattr(rule_config, "skip_layers", ()) or ()
    if raw_path_layer and raw_path_layer in skip_layers:
        return False
    resolved_layer, _ = resolve_layer_and_domain(
        model, layer_order=layer_order, prefixes=prefixes
    )
    effective_layer = resolved_layer if resolved_layer is not None else raw_path_layer
    return bool(rule_config.should_run(effective_layer))


def _is_within_boundary(path: Path, boundary: Path) -> bool:
    """Return True if path resolves within boundary without OS or symlink-loop errors."""
    try:
        return path.resolve().is_relative_to(boundary)
    except (OSError, RuntimeError):
        return False


def iter_pruned_walk(
    base_dir: Path,
    project_root: Path | None = None,
    extensions: tuple[str, ...] | None = None,
) -> Iterator[tuple[Path, list[str], list[Path]]]:
    """Walk base_dir yielding (root_path, dirs, safe_files) with safety guards.

    Prunes SKIP_DIRS, dot-directories, and symlinked subdirectories escaping
    base_dir. When ``extensions`` is given, only files whose lowercased name
    ends with one of ``extensions`` are resolved and checked. All yielded files
    are verified to resolve within base_dir and be regular files. Returns
    silently if base_dir is not a directory, escapes project_root, or triggers
    OSError/RuntimeError during resolution or traversal.
    """
    try:
        resolved_base = base_dir.resolve()
        if project_root is not None and not resolved_base.is_relative_to(
            project_root.resolve()
        ):
            return
        if not resolved_base.is_dir():
            return
    except (OSError, RuntimeError):
        return

    try:
        for root, dirs, filenames in os.walk(base_dir):
            root_path = Path(root)
            dirs[:] = sorted(
                d
                for d in dirs
                if d not in SKIP_DIRS
                and not d.startswith(".")
                and _is_within_boundary(root_path / d, resolved_base)
            )
            safe_files: list[Path] = []
            for fname in sorted(filenames):
                if extensions is not None and not fname.lower().endswith(extensions):
                    continue
                file_path = root_path / fname
                try:
                    if not file_path.resolve().is_relative_to(resolved_base):
                        continue
                    if not file_path.is_file():
                        continue
                except (OSError, RuntimeError):
                    continue
                safe_files.append(file_path)
            yield root_path, dirs, safe_files
    except (OSError, RuntimeError):
        return


def iter_pruned_files(
    base_dir: Path,
    extensions: tuple[str, ...],
    project_root: Path | None = None,
) -> Iterator[Path]:
    """Yield files under base_dir matching extensions, pruning SKIP_DIRS and dot-directories.

    Skips entries whose resolved path escapes base_dir (or project_root when provided)
    as well as entries that fail path resolution, traversal, or stat checks.
    """
    for _root, _dirs, files in iter_pruned_walk(
        base_dir, project_root=project_root, extensions=extensions
    ):
        yield from files
