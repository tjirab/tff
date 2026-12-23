# Using tff with dbt

tff integrates with [dbt](https://www.getdbt.com) via the **`tff-core`** PyPI package (CLI command: `tff`). When `target/manifest.json` exists, `tff-core[dbt]` analyzes your compiled dbt project using `sqlglot` alone—with **zero `dbt-core` runtime dependencies** and **zero warehouse connections**.

---

## Installation

Install `tff-core` for dbt (or run directly via `uvx`):

```bash
# Zero-install execution:
uvx --from "tff-core[dbt]" tff check

# Or add to your project:
uv add "tff-core[dbt]"

# Or install with pip:
pip install "tff-core[dbt]"
```

---

## Quick Start

1. Compile your dbt project to generate the manifest file:
   ```bash
   dbt compile
   ```
2. Run the linter CLI (runs out of the box with zero configuration!):
   ```bash
   tff lint
   ```
3. (Optional) Scaffold an annotated starter configuration to customize layer conventions or rules:
   ```bash
   tff init
   ```

---

## How It Works

The `tff` dbt linter reads `target/manifest.json` relative to your project root. It maps dbt resource nodes into generic representations to run adapter-agnostic rule checks:

### 1. Model & Source Mapping
* **Models, Seeds, and Snapshots** are mapped to active models.
* **Sources and External Tables** are mapped as external models (skipped for code styling rules but included in dependency graph analysis).
* **Ephemeral Models** are mapped as symbolic models.

### 2. Metadata Mapping

tff maps dbt model metadata to generic rules from either the node-level `meta` or model-level `config.meta` configurations. This enables metadata rules (`nomissingowner`, `nomissingdescription`, `nomissingcolumndescription`, and `nomissinggrain`) to work on dbt projects:

* **`owner`**: Mapped from `meta.owner` or `config.meta.owner`.
* **`description`**: Mapped from the standard dbt `description` field.
* **`column_description`**: Mapped from each column's `columns.<name>.description` field.
* **`grain`**: Mapped from `meta.grain`, `meta.grains`, `config.meta.grain`, or `config.meta.grains`.

### 3. Schema Test to Audit Mapping

dbt represents tests as independent nodes in the DAG. tff parses these test nodes (like `not_null`, `unique`, or `accepted_values`) and maps them back to the target model's `audits` list. This enables rules like `nomissinguniquevalues` and `nomissingnotnull` to evaluate model schemas correctly.

### 4. Layer and Domain Mapping

tff infers the layer of a model from its folder path relative to the `models/` directory:

* `models/staging/stg_users.sql` → layer: `staging`
* `models/marts/marketing/all_users.sql` → layer: `marts`, domain: `marketing`

This layer and domain structure is evaluated against your `layers.order` configuration and the custom layer isolation boundaries.

### 5. Multi-Project & Cross-Project Manifest Merging (dbt Mesh)

In modular dbt architectures (such as dbt Mesh or split monorepos/multi-repos), multiple projects can be linted and analyzed simultaneously by passing repeatable `-p` / `--project` flags:

```bash
tff lint -p projects/core -p projects/marketing
```

* **Cohesive Model Graph**: Merges `nodes`, `sources`, `exposures`, and `metrics` from all manifests.
* **Unified Cross-Project DAG**: Unifies `parent_map` and `child_map` across projects so cross-project `ref('upstream_project', 'model_name')` dependencies, view nesting depth, and layer integrity are evaluated end-to-end across project boundaries.
* **Automatic `dbt parse` Fallback**: If `target/manifest.json` is missing in any project root, `tff` automatically falls back to generating the manifest on the fly via `dbt parse`.
* **Namespacing & Conflict Resolution**: Automatically distinguishes canonical project definitions from external stubs and namespaces colliding model IDs when multiple projects share identical package names.

---

## CLI Options

### `tff lint`

```bash
tff lint [--project PATH ...] [--config PATH] [--provider PROVIDER] [--manifest PATH] [--checks CHECK,...] [--fail-level error|warning] [--group-by connascence|model] [--dialect DIALECT]
```

* **`--project`** / **`-p`**: Path to your project root (default: current directory). Can be specified multiple times for multi-repo or multi-project dbt setups (e.g. `tff lint -p path/to/upstream -p path/to/downstream`).
* **`--config`**: Path to `fitness_functions.yaml` (default: `fitness_functions.yaml`).
* **`--provider`**: The pipeline engine provider: `auto`, `dbt`, `sqlmesh`, `dataform`, or `bruin` (default: `auto`).
* **`--manifest`**: Path to precompiled dbt `manifest.json` (default: auto-detected under `target/manifest.json`).
* **`--dialect`**: The SQL dialect used by your data warehouse, used for SQL parsing checks (dbt only; default: auto-inferred).
* **`--checks`**: Comma-separated list of active checks to execute.
* **`--fail-level`**: Exit non-zero when findings at or above this severity exist (`error` or `warning`, default: `error`).
* **`--group-by`**: Changes report grouping format (`connascence` or `model`, default: `model`).

### `tff health`

```bash
tff health [--project PATH] [--config PATH] [--provider PROVIDER] [--manifest PATH] [--dialect DIALECT] [--fail-under SCORE] [--scope PATH_PREFIX ...] [--group-by connascence|domain]
```

* **`--project`**: Path to your project root (default: current directory).
* **`--config`**: Path to `fitness_functions.yaml` (default: `fitness_functions.yaml`).
* **`--provider`**: The pipeline engine provider: `auto`, `dbt`, `sqlmesh`, `dataform`, or `bruin` (default: `auto`).
* **`--manifest`**: Path to precompiled dbt `manifest.json` (default: auto-detected under `target/manifest.json`).
* **`--dialect`**: SQL dialect for parsing (dbt only; default: auto-inferred).
* **`--fail-under`**: Exit non-zero when the overall health score (0–100) is below this threshold (default: `0.0`).
* **`--scope`**: Restrict the report to models whose path starts with one or more given prefixes. Multiple prefixes are supported. Examples:
  ```bash
  tff health --scope models/sources
  tff health --scope models/marts/marketing
  tff health --scope models/marts/marketing models/marts/finance
  ```
* **`--group-by`**: Controls the grouping of the detailed health breakdown:
    * `connascence` *(default)* — groups checks by connascence category (CoN, CoT, CoP, …).
    * `domain` — groups by path segment under `models/` (e.g. `models/sources`, `models/marts/marketing`), making it easy to see which domain is the weakest.
    ```bash
    tff health --group-by domain
    tff health --scope models/marts --group-by domain
    ```
* **Weights & Penalties**: Scoring weights and severity penalties can be configured under `health:` in `fitness_functions.yaml`. See [Health Scoring Configuration](rules_and_checks.md#3-health-scoring-configuration).

---

## Pre-commit Integration

Enforce tff fitness functions automatically on git commit using [pre-commit](https://pre-commit.com/):

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/tjirab/tff
    rev: v1.1.0
    hooks:
      - id: tff-lint

      # Or automatically fix simple violations like positional GROUP BY/ORDER BY
      # - id: tff-lint-fix
```

Both `tff-lint` and `tff-lint-fix` default to bare `tff-core`, which supports dbt projects out of the box (as dbt manifest parsing requires no heavy external Python packages). If you prefer explicit adapter dependencies in your configuration, you can declare `additional_dependencies: ["tff-core[dbt]"]`:

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/tjirab/tff
    rev: v1.1.0
    hooks:
      - id: tff-lint
        additional_dependencies: ["tff-core[dbt]"]
```

---

## GitHub Actions Integration

To enforce tff on pull requests with automated PR summary comments and baseline health score diffs, use the official GitHub Action.

> [!IMPORTANT]
> **Compilation Requirement**: dbt relies on `target/manifest.json`. You must run `dbt compile` or `dbt parse` in your workflow before calling the tff action so the current PR's manifest exists.

```yaml
# .github/workflows/tff.yml
name: tff Architectural Fitness Functions

on:
  pull_request:
    branches: [ main ]

jobs:
  tff-dbt:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write  # Required for posting/updating PR comments
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0  # Required for git diff and baseline comparisons

      - name: Setup Python & Dependencies
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install dbt & dependencies
        run: |
          pip install dbt-core dbt-snowflake  # Or your specific dbt adapter
          dbt deps

      - name: Compile dbt Project
        run: dbt compile  # Generates target/manifest.json for tff

      - uses: tjirab/tff@v1
        with:
          project: "."
          provider: "dbt"
          fail-under: "80.0"
          fail-level: "error"
          only-changed: "true"  # 👈 Only gate models modified in this PR
          comment-pr: "true"
```

### How `only-changed: true` and Baseline Diffing Work with dbt
* **Modified-Files Gating (`only-changed: true`)**: tff runs `git diff origin/main...HEAD` directly against git commits to detect changed SQL files. It filters findings in your compiled `target/manifest.json` to only those files. **This works out of the box and does NOT require `main` to be compiled**.
* **Baseline Score Diffing (`+X% vs main`)**: Because `target/` is gitignored, checking out `origin/main` creates a clean worktree without `target/manifest.json`. By default, tff gracefully skips the baseline score delta without failing the workflow. To enable baseline score diffing, cache your production manifest or pre-compile `main` using the patterns detailed in the [CI/CD Guide](ci_cd.md#4-dbt-the-manifestjson-challenge-ci-best-practices).

For advanced inputs, monorepo matrix setups, and PR comment details, see the [CI/CD Guide](ci_cd.md).

---

## Real-World Case Study

See the [GitLab Architectural Audit Case Study](case_study_gitlab.md) to explore how tff analyzed GitLab's 2,213-model Snowflake dbt repository in ~13 seconds with 100% static analysis, uncovering 54 duplicated CTE algorithms and 111 layer violations.
