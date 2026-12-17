# tff

### Fast, zero-warehouse-cost architectural linter & health dashboard for dbt (plus SQLMesh, Dataform & Bruin).
**Catch illegal upstream joins, layer violations, and duplicate transformation logic in CI without warehouse credentials or `dbt-core` runtime overhead.**

[![PyPI version](https://img.shields.io/pypi/v/tff-core.svg?logo=pypi)](https://pypi.org/project/tff-core/)
[![Downloads](https://img.shields.io/pypi/dm/tff-core.svg)](https://pypi.org/project/tff-core/)
[![Python versions](https://img.shields.io/pypi/pyversions/tff-core.svg?logo=python)](https://pypi.org/project/tff-core/)
[![Documentation Status](https://readthedocs.org/projects/tff/badge/?version=latest)](https://tff.readthedocs.io/en/latest/?badge=latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

SQL linters check syntax and formatting in individual files, but they do not analyze the transformation graph. **tff** evaluates transformation models holistically. It enforces layer boundaries, checks domain contracts, and detects logic deduplication across the entire data warehouse DAG.

```text
$ tff check

TFF ARCHITECTURE AUDIT
6 models · 4 errors · 4 warnings · 0.05s

STATUS  LOCATION                              RULE               COUPLING
──────────────────────────────────────────────────────────────────────────────
WRN     models/core/layer_violation.sql       duplicate_ctes     algorithm
        * CTE 'cleaned_users' duplicates transformation logic with 3 other models.

ERR     models/core/users.sql                 banselectstar      name
        ! SELECT * is prohibited. Explicitly name your columns to reduce coupling.

ERR     models/core/users.sql                 nomissingowner     metadata
        ! Model owner should always be specified.

WRN     models/marts/finance/finance_stats.sql  duplicate_ctes   algorithm
        * CTE 'cleaned_users' duplicates transformation logic with 3 other models.

ERR     models/marts/marketing/marketing_all_users.sql  layer_integrity  dynamic
        ! marts/marketing depends on sqlmesh_example.finance_stats (marts/finance)

WRN     models/marts/marketing/marketing_all_users.sql  duplicate_ctes   algorithm
        * CTE 'marketing_cleaned_users' duplicates transformation logic.

ERR     models/marts/marketing/marketing_type_violation.sql  join_type_parity  type
        ! Join condition 'o.user_id = u.user_id' compares integer with text.
──────────────────────────────────────────────────────────────────────────────
FAIL — 4 errors block merge. Run `tff lint --fix` for auto-correctable rules.
```

---

## Quickstart with dbt

Run `tff` (installed from the **`tff-core`** PyPI package) inside any existing dbt repository—no `dbt-core` runtime dependency or warehouse connection required. **No configuration file required**—`tff` automatically infers standard layer conventions (`staging` → `intermediate` → `core` → `marts`) and audits your compiled `manifest.json`:

```bash
# Instant zero-install invocation for dbt via uvx (package: tff-core, CLI: tff):
uvx --from "tff-core[dbt]" tff check

# Or install permanently into your environment:
pip install "tff-core[dbt]"        # or: uv add "tff-core[dbt]"

# Catch layer violations, duplicate CTEs, and circular dependencies
tff check

# Calculate your repository architecture health score (0–100)
tff health
```

<details>
<summary>Additional Supported Engines: SQLMesh, Google Cloud Dataform & Bruin</summary>

```bash
# SQLMesh
uvx --from "tff-core[sqlmesh]" tff check    # or: pip install "tff-core[sqlmesh]"

# Google Cloud Dataform
uvx --from "tff-core[dataform]" tff check   # or: pip install "tff-core[dataform]"

# Bruin
uvx --from "tff-core[bruin]" tff check      # or: pip install "tff-core[bruin]"
```

</details>

---

## Demo

- [Terminal audit demo recording (GIF)](docs/assets/demo-sqlmesh.gif) — live capture of layer integrity enforcement and duplicate CTE detection.
- [Terminal demo recording suite](demos/README.md) — automated VHS session scripts across dbt, SQLMesh, and health index reporting.

---

## Architecture & Capabilities

| Capability | Specification & Function |
| :--- | :--- |
| **Layer Boundary Integrity** | Enforces directional DAG constraints (`staging` → `intermediate` → `core` → `marts`) and blocks unauthorized cross-mart coupling. |
| **Duplicate CTE Detection** | Identifies identical transformation sub-queries across independent models (Connascence of Algorithm) to drive upstream consolidation. |
| **Model Health Scoring** | Computes an objective repository health metric (0–100) and gates CI builds via `tff health --fail-under 80`. |
| **CI/CD Pipeline Governance** | Official GitHub Action (`tjirab/tff@v1`) diffs PR changes against base branches, gates merges, and generates inline annotations. |
| **Automated Remediation** | Safely synchronizes model name declarations to file stems via `tff lint --fix`. |
| **Multi-Engine Support** | Native semantic analysis across dbt, SQLMesh, Google Cloud Dataform, and Bruin projects without warehouse connection overhead (including zero-`sqlmesh` static parsing for declarative YAML/SQL projects). |
| **IDE & LSP Diagnostics** | Built-in `tff lsp --stdio` server and [VS Code extension](editors/vscode/README.md) surface findings inline while editing SQL models. |

---

## Scale & Performance

`tff` is benchmarked against a 2,000-model synthetic dbt monorepo (`uv run python scripts/benchmark.py --scale 2000`) covering AST parsing, model rules, and DAG-wide checks:

| Workload (2,000 dbt models) | Wall-Clock Time | Peak RSS |
| --- | --- | --- |
| Cold run (uncached AST, 7,608 findings) | **1.92s** (~1,042 models/s) | 151.7 MiB |
| Warm run (on-disk AST cache) | **1.64s** | 151.7 MiB |
| Incremental run (`--since`, 5 changed models) | **0.87s** | 151.7 MiB |

Measured locally on Apple Silicon (macOS, Python 3.12); `.github/workflows/benchmark.yml` tracks 2,000-model latency weekly in CI.

---

## Documentation

Complete specifications, configuration guides, and architectural documentation are available at [**tff.readthedocs.io**](https://tff.readthedocs.io/):

- [**Getting Started & Integrations**](https://tff.readthedocs.io/): Guides for [dbt](https://tff.readthedocs.io/en/latest/dbt/), [SQLMesh](https://tff.readthedocs.io/en/latest/sqlmesh/), [Dataform](https://tff.readthedocs.io/en/latest/dataform/), and [Bruin](https://tff.readthedocs.io/en/latest/bruin/).
- [**Rules & Checks Reference**](https://tff.readthedocs.io/en/latest/rules_and_checks/): Catalog of architectural checks and linter rules.
- [**CLI Reference Guide**](https://tff.readthedocs.io/en/latest/cli/): Command-line interface reference, options, and output formats (SARIF, JSON, HTML).
- [**CI/CD & GitHub Actions**](https://tff.readthedocs.io/en/latest/ci_cd/): Automated PR governance with `tjirab/tff@v1` and pre-commit hooks.
- [**Extending tff**](https://tff.readthedocs.io/en/latest/extending_tff/): Authoring custom rules, checks, and plugins.
- [**Architecture Decision Records (ADRs)**](docs/adr/README.md): Technical decision log and architecture decision records.
- [**GitLab Case Study**](https://tff.readthedocs.io/en/latest/case_study_gitlab/): Architectural audit of 2,200+ models in enterprise dbt pipelines.
- [**Style Guide & Design System**](docs/style_guide.md): Functional design principles, typography, and documentation standards.

---

## Security & Trust Model

**Trust model:** By default locally, `tff` loads custom Python rules from `plugins:` or SQLMesh `linter/` directories and can invoke `dbt parse` / `dataform compile` / `bruin internal parse-pipeline` when precompiled manifests are missing.

**CI & Untrusted Repositories (`--safe-mode`):** Use `tff check --safe-mode` (alias `--no-plugins`, enabled by default via `safe-mode: "true"` in `tjirab/tff@v1`) when auditing untrusted pull requests. Safe mode blocks local Python `plugins:`, SQLMesh `config.py` / `linter/*.py`, target `.venv` injection, and compilation subprocesses, requiring precompiled manifests/YAML configs instead.

---

## License

Distributed under the [MIT License](LICENSE).
