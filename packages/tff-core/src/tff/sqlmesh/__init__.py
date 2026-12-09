"""SQLMesh adapter for Transformation Fitness Functions (tff)."""

from __future__ import annotations

from typing import Any

from tff.sqlmesh.runner import run_all_checks
from tff.sqlmesh.static_parser import load_sqlmesh_models_static

FitnessLoader: Any = None
try:
    from tff.sqlmesh.loader import FitnessLoader
except ImportError:  # pragma: no cover - optional sqlmesh runtime
    pass

__all__ = [
    "FitnessLoader",
    "load_sqlmesh_models_static",
    "run_all_checks",
]
