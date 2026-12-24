# Using tff with Google Cloud Dataform

tff provides first-class support for [Google Cloud Dataform](https://cloud.google.com/dataform) projects. It evaluates architectural boundaries, connascence, schema assertions, and SQL code formatting across Dataform pipelines.

---

## Installation

Install using the `dataform` extra (or bare `tff-core`, since Dataform support has no additional heavy Python dependencies):

```bash
# With uv:
uv add "tff-core[dataform]"

# Or pip:
pip install "tff-core[dataform]"
```

---

## Quick Start

1. Add `fitness_functions.yaml` to your Dataform project root (alongside `workflow_settings.yaml` or `dataform.json`).
2. Run the linter CLI:
   ```bash
   tff lint
   ```
   tff automatically detects your Dataform project from `workflow_settings.yaml` or `dataform.json`.

---

## How It Works

Dataform projects combine SQL with JavaScript configuration blocks (`config { ... }`), JS includes (`includes/`), and `.sqlx` files. tff uses a flexible multi-tier ingestion architecture:

```mermaid
flowchart TD
    Start["tff lint / health / docs / fix"] --> CheckManifest{"Manifest passed or found?<br/>(--manifest, compilation_result.json, etc.)"}
    CheckManifest -- Yes --> Tier1["Tier 1: Precompiled JSON Manifest<br/>(Parsed instantly, ideal for CI/CD)"]
    CheckManifest -- No --> CheckCLI{"CLI installed?<br/>(dataform or npx @dataform/cli)"}
    CheckCLI -- Yes --> Tier2["Tier 2: On-Demand Compilation<br/>(Executes 'dataform compile --json')"]
    CheckCLI -- No --> Tier3["Tier 3: Static Source Parsing<br/>(Parses .sqlx & .js ASTs directly, 0 external dependencies)"]

    Tier1 --> ModelRep["ModelRepresentation DAG"]
    Tier2 --> ModelRep
    Tier3 --> ModelRep
    ModelRep --> Engine["tff Core Engine & Rules"]
    Engine --> Output["Reporter & Autofix (.sqlx)"]
```

### 1. Multi-Tier Model Ingestion
* **Tier 1: Precompiled Manifest**: Inspects precompiled compilation result JSON files. Supports `@dataform/cli` JSON exports and GCP Dataform REST API `compilationResultActions` objects. Can be passed via `--manifest <path>` or auto-discovered if `compilation_result.json` or `compilationResultActions.json` is present.
* **Tier 2: Local CLI Compilation**: If no manifest is provided, tff attempts to run `dataform compile --json` (or `npx @dataform/cli compile --json`) in the project directory if the CLI is available.
* **Tier 3: Direct Static Source Parsing**: If Node.js / Dataform CLI is not installed (e.g. lightweight Python CI runner), tff parses `.sqlx` files and `declare()` JavaScript blocks directly, stripping JavaScript placeholders (`${...}`) and parsing SQL with SQLGlot (`dialect: bigquery`).

### 2. Model & Declaration Mapping
* **Tables, Views, and Incremental tables** (`type: "table" | "view" | "incremental"`) are mapped to active models.
* **Inline tables** (`type: "inline"`) are mapped as symbolic models.
* **Declarations** (`type: "declaration"` or JS `declare({ ... })`) are mapped as external models, maintaining the lineage DAG without enforcing internal code style rules.

### 3. Metadata & Label Mapping

tff extracts model metadata from `.sqlx` config blocks and compilation descriptors:

* **`owner`**: Extracted from `bigquery.labels.owner`, `meta.owner`, or top-level `owner`.
* **`description`**: Extracted from `description` or `actionDescriptor.description`.
* **`columns`**: Extracted from `columns` dictionaries (both string shorthand descriptions and object definitions with type, description, tags, and meta) or `actionDescriptor.columns`.
* **`tags`**: Extracted from `tags` lists.

### 4. Audits & Assertion Mapping

* Dataform assertions configured via `assertions: { uniqueKey: ["id"], nonNull: ["id"] }` or table-level `uniqueKey` are mapped to audits (such as `unique_values`).
* Standalone `.sqlx` assertions are mapped to audit checks on their referenced upstream tables.

### 5. Layer and Domain Mapping

Dataform organizes models inside `definitions/`. tff automatically infers layers and domains:

* `definitions/staging/stg_users.sqlx` → layer: `staging`
* `definitions/marts/marketing/dim_customers.sqlx` → layer: `marts`, domain: `marketing`

This layer and domain structure is evaluated against your `layers.order` configuration and the custom layer isolation boundaries.

---

## CLI Options for Dataform

All unified `tff` CLI commands (`lint`, `health`, `docs`, `info`) work seamlessly with Dataform:

### Linting
```bash
# Auto-detect project and run checks:
tff lint

# Explicit provider:
tff lint --provider dataform

# Use a precompiled compilation result:
tff lint --manifest compilation_result.json

# Automatically synchronize model name declarations to file stems in .sqlx files:
tff lint --fix
```

When running `tff lint --fix` on Dataform projects:

* **Model declaration synchronization (`filename_equals_modelname`)**:
    * Updates or injects `name: "<filename_stem>"` inside existing `config { ... }` blocks in `.sqlx` files.
    * If no `config { ... }` block exists, scaffolds a minimal `config { ... }` block at the top of the file without disrupting existing SQL, JavaScript, or comments.
    * Executes changes via atomic writes to prevent partial file writes.
* **Preserving query and metadata integrity**:
    * `tff` intentionally does not perform lossy AST query transformations or inject dummy metadata placeholders (`"TODO: Add owner"`). Rules requiring domain context remain transparently visible until authored by engineers.

### Health & Architecture Score
```bash
# Check overall health score:
tff health

# Group breakdown by domain under definitions/:
tff health --group-by domain

# Restrict scope to marts:
tff health --scope definitions/marts
```

### Interactive Documentation & Dashboard
```bash
tff docs --output site/index.html
```

---

## CI / CD Integration

### GitHub Actions with GCP Dataform Compilation
If your CI workflow fetches the compiled release result from GCP Cloud Dataform or runs `@dataform/cli`:

```yaml
name: tff Lint
on: [pull_request]

jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: 20
      - run: npm install -g @dataform/cli
      - run: dataform compile --json > compilation_result.json

      - uses: astral-sh/setup-uv@v3
      - run: uv tool run tff-core lint --manifest compilation_result.json
```

### Lightweight CI without Node.js
If Node.js is not available in your Python runner, tff can lint directly from static source files:

```yaml
name: tff Lint
on: [pull_request]

jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v3
      - run: uv tool run tff-core lint
```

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
```

The hooks default to bare `tff-core`, which supports Dataform projects out of the box (with zero external Python dependencies for static source parsing or precompiled JSON manifests). If you prefer an explicit declaration in your configuration, you can specify `additional_dependencies: ["tff-core[dataform]"]`:

```yaml
  - repo: https://github.com/tjirab/tff
    rev: v1.1.0
    hooks:
      - id: tff-lint
        additional_dependencies: ["tff-core[dataform]"]
```

---

## GitHub Actions Integration

Automate Dataform fitness functions and post PR summary comments using the official GitHub Action:

```yaml
# .github/workflows/tff.yml
name: tff Architectural Fitness Functions

on:
  pull_request:
    branches: [ main ]

jobs:
  tff-dataform:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write  # Required for posting/updating PR comments
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0  # Required for health score diff calculation

      - uses: tjirab/tff@v1
        with:
          project: "."
          provider: "dataform"
          fail-under: "80.0"
          fail-level: "error"
          only-changed: "true"  # Only gate models modified in this PR
          comment-pr: "true"
```

### 3-Tier Resolution Strategy in CI
Dataform projects support three loading tiers: precompiled `compilation_result.json`, on-the-fly CLI compilation (`dataform compile --json`), and a built-in zero-tooling `.sqlx` static parser. In CI, both the feature branch and `main` baseline comparisons evaluate out of the box without requiring precompiled artifacts committed to Git. For more details, see the [CI/CD Guide](ci_cd.md#3-dataform-3-tier-resolution-strategy).

For advanced inputs, matrix setups, and PR comment details, see the [CI/CD Guide](ci_cd.md).

