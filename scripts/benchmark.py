#!/usr/bin/env python3
"""Performance benchmarking and scale regression verification for tff."""

from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from tff.core.adapter import get_adapter
from tff.core.cli import _detect_provider
from tff.core.config import FitnessFunctionsConfig


@dataclass
class ScaleBenchmarkResult:
    """Measured latency and memory metrics for a synthetic monorepo benchmark."""

    models: int
    findings: int
    cold_seconds: float
    warm_seconds: float
    incremental_seconds: float
    incremental_models: int
    peak_rss_mb: float
    models_per_sec_cold: float


def _get_peak_rss_mb() -> float:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    divisor = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
    return rss / divisor


def generate_synthetic_dbt_project(target_dir: Path, model_count: int = 2000) -> list[str]:
    """Create a deterministic synthetic dbt monorepo with manifest.json and SQL files."""
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "dbt_project.yml").write_text(
        "name: synthetic_monorepo\nversion: '1.0.0'\nmodel-paths: ['models']\n",
        encoding="utf-8",
    )

    stg_count = max(1, model_count // 5)
    int_count = max(1, (model_count * 2) // 5)
    nodes: dict[str, dict[str, object]] = {}
    all_names: list[str] = []

    for i in range(model_count):
        if i < stg_count:
            layer = "staging"
            deps: list[str] = []
            sql = (
                f"SELECT id, user_id, created_at FROM raw_events_{i % 20}"
                if i % 50 != 0
                else f"SELECT * FROM raw_events_{i % 20}"
            )
        elif i < stg_count + int_count:
            layer = "intermediate"
            parent_idx = i % stg_count
            parent_uid = f"model.synthetic_monorepo.{all_names[parent_idx]}"
            deps = [parent_uid]
            sql = (
                f"WITH base AS (SELECT id, user_id, CASE WHEN id > 0 THEN 1 ELSE 0 END AS flag "
                f"FROM analytics.{all_names[parent_idx]}) SELECT id, user_id, flag FROM base"
            )
        else:
            layer = "marts"
            parent_idx = stg_count + (i % int_count)
            parent_uid = f"model.synthetic_monorepo.{all_names[parent_idx]}"
            deps = [parent_uid]
            sql = (
                f"WITH summary AS (SELECT user_id, COUNT(id) AS evt_cnt "
                f"FROM analytics.{all_names[parent_idx]} GROUP BY user_id) "
                f"SELECT user_id, evt_cnt FROM summary"
            )

        name = f"{layer[:3]}_model_{i:04d}"
        all_names.append(name)
        rel_path = f"models/{layer}/{name}.sql"
        full_path = target_dir / rel_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(sql, encoding="utf-8")

        nodes[f"model.synthetic_monorepo.{name}"] = {
            "unique_id": f"model.synthetic_monorepo.{name}",
            "name": name,
            "resource_type": "model",
            "original_file_path": rel_path,
            "schema": "analytics",
            "alias": name,
            "database": "warehouse",
            "raw_code": sql,
            "compiled_code": sql,
            "depends_on": {"nodes": deps},
            "config": {"materialized": "view" if layer == "staging" else "table"},
            "description": f"Synthetic benchmark model {name}",
            "meta": {"owner": "platform-data"},
            "columns": {
                "id": {"name": "id", "data_type": "integer", "description": "Primary key"},
                "user_id": {"name": "user_id", "data_type": "varchar", "description": "User identifier"},
            },
        }

    manifest_dir = target_dir / "target"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    (manifest_dir / "manifest.json").write_text(
        json.dumps({"metadata": {"adapter_type": "postgres"}, "nodes": nodes}),
        encoding="utf-8",
    )
    return all_names


def run_benchmark(max_seconds: float = 15.0) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    examples_dir = repo_root / "examples"

    benchmark_projects = [
        "minimal-dbt-project",
        "minimal-sqlmesh-project",
        "minimal-dataform-project",
    ]

    print("=" * 60)
    print("● Running tff Performance Benchmark Suite")
    print(f"SLA Budget Ceiling: {max_seconds:.2f}s")
    print("=" * 60)

    total_models = 0
    total_violations = 0
    start_total = time.perf_counter()

    for proj_name in benchmark_projects:
        proj_path = examples_dir / proj_name
        if not proj_path.exists():
            print(f"WARN: Skipping missing project: {proj_name}")
            continue

        t0 = time.perf_counter()
        provider = _detect_provider(proj_path)
        adapter = get_adapter(provider)
        config = FitnessFunctionsConfig()

        findings, count, executed = adapter.run_checks(
            project_root=proj_path,
            config=config,
        )
        elapsed = time.perf_counter() - t0
        total_models += count
        total_violations += len(findings)

        print(
            f"  ● {proj_name:<26} [{provider:<8}] "
            f"models={count:<2} findings={len(findings):<2} checks={len(executed):<2} "
            f"time={elapsed:.3f}s"
        )

    total_duration = time.perf_counter() - start_total
    models_per_sec = (total_models / total_duration) if total_duration > 0 else 0.0

    print("-" * 60)
    print(
        f"Benchmark Complete: {total_models} models, {total_violations} findings "
        f"evaluated across {len(benchmark_projects)} projects in {total_duration:.3f}s "
        f"({models_per_sec:.1f} models/s)"
    )

    if total_duration > max_seconds:
        print(
            f"FAIL: Performance Regression: Total duration {total_duration:.3f}s exceeded budget {max_seconds:.2f}s!"
        )
        return 1

    print(f"PASS: Performance Budget Met ({total_duration:.3f}s <= {max_seconds:.2f}s)")
    return 0


def run_scale_benchmark(
    model_count: int = 2000,
    max_seconds: float = 60.0,
    incremental_count: int = 5,
    json_out: Path | None = None,
) -> int:
    """Benchmark cold, warm-cached, and incremental runs on an N-model synthetic dbt project."""
    print("=" * 68)
    print(f"● Running tff Monorepo Scale Benchmark ({model_count} dbt models)")
    print(f"SLA Budget Ceiling: {max_seconds:.2f}s")
    print("=" * 68)

    with tempfile.TemporaryDirectory(prefix="tff-scale-bench-") as tmp:
        proj_dir = Path(tmp) / "project"
        cache_dir = Path(tmp) / "ast_cache"
        all_names = generate_synthetic_dbt_project(proj_dir, model_count=model_count)
        adapter = get_adapter("dbt")
        config = FitnessFunctionsConfig()

        prev_cache_dir = os.environ.get("TFF_CACHE_DIR")
        os.environ["TFF_CACHE_DIR"] = str(cache_dir)
        try:
            t0 = time.perf_counter()
            cold_findings, cold_count, _ = adapter.run_checks(
                project_root=proj_dir,
                config=config,
            )
            cold_duration = time.perf_counter() - t0

            t1 = time.perf_counter()
            adapter.run_checks(
                project_root=proj_dir,
                config=config,
            )
            warm_duration = time.perf_counter() - t1

            scoped_names = {
                f"analytics.{name}" for name in all_names[-incremental_count:]
            }
            t2 = time.perf_counter()
            adapter.run_checks(
                project_root=proj_dir,
                config=config,
                scoped_models=scoped_names,
            )
            inc_duration = time.perf_counter() - t2
        finally:
            if prev_cache_dir is None:
                os.environ.pop("TFF_CACHE_DIR", None)
            else:
                os.environ["TFF_CACHE_DIR"] = prev_cache_dir

    peak_rss_mb = _get_peak_rss_mb()
    result = ScaleBenchmarkResult(
        models=cold_count,
        findings=len(cold_findings),
        cold_seconds=round(cold_duration, 3),
        warm_seconds=round(warm_duration, 3),
        incremental_seconds=round(inc_duration, 3),
        incremental_models=incremental_count,
        peak_rss_mb=round(peak_rss_mb, 1),
        models_per_sec_cold=round(cold_count / cold_duration, 1) if cold_duration > 0 else 0.0,
    )

    print(
        f"  ● Cold run (uncached AST)   : {result.cold_seconds:.3f}s "
        f"({result.models_per_sec_cold:.1f} models/s, findings={result.findings})"
    )
    print(f"  ● Warm run (cached AST)     : {result.warm_seconds:.3f}s")
    print(
        f"  ● Incremental (--since {incremental_count})   : {result.incremental_seconds:.3f}s"
    )
    print(f"  ● Peak RSS memory           : {result.peak_rss_mb:.1f} MiB")

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(asdict(result), indent=2), encoding="utf-8")

    print("-" * 68)
    if cold_duration > max_seconds:
        print(
            f"FAIL: Scale Benchmark Regression: {cold_duration:.3f}s > {max_seconds:.2f}s!"
        )
        return 1

    print(
        f"PASS: Scale Benchmark Budget Met ({cold_duration:.3f}s <= {max_seconds:.2f}s)"
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run tff performance benchmarks.")
    parser.add_argument(
        "--max-seconds",
        type=float,
        default=15.0,
        help="Maximum allowed duration in seconds before failing (default: 15.0s)",
    )
    parser.add_argument(
        "--scale",
        type=int,
        default=0,
        help="Run synthetic N-model dbt scale benchmark instead of minimal example suite",
    )
    parser.add_argument(
        "--incremental-models",
        type=int,
        default=5,
        help="Number of scoped models for incremental --since pass in --scale mode",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write scale benchmark JSON metrics",
    )
    args = parser.parse_args()
    if args.scale > 0:
        sys.exit(
            run_scale_benchmark(
                model_count=args.scale,
                max_seconds=args.max_seconds,
                incremental_count=args.incremental_models,
                json_out=args.json_out,
            )
        )
    sys.exit(run_benchmark(max_seconds=args.max_seconds))


if __name__ == "__main__":
    main()
