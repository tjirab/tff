# Using tff with Bruin

tff provides first-class support for [Bruin](https://getbruin.com/docs/bruin/) pipelines. It evaluates architectural boundaries, connascence, schema coupling, and SQL code quality across Bruin assets without requiring warehouse credentials or the `bruin` CLI at runtime.

---

## Installation

Install using the `bruin` extra (or bare `tff-core`, since Bruin support requires no external Python or Go runtime dependencies):

```bash
# With uv:
uv add "tff-core[bruin]"

# Or pip:
pip install "tff-core[bruin]"
```

---

## Quick Start

1. Add `fitness_functions.yaml` at your Bruin repository root (alongside `.bruin.yml` or `pipeline.yml`).
2. Run the linter CLI:
   ```bash
   tff lint
   ```
   tff automatically detects Bruin projects from `.bruin.yml`, `pipeline.yml`/`pipeline.yaml`, or `/* @bruin ... @bruin */` asset headers.

---

## How It Works

Bruin projects organize one or more pipelines with `pipeline.yml` and an `assets/` folder containing `.sql`, `.py`, `.r`, and `.asset.yml` files. tff uses a 3-tier ingestion pipeline:

```mermaid
flowchart TD
    Start["tff lint / health / docs / fix"] --> CheckManifest{"Manifest passed?<br/>(--manifest)"}
    CheckManifest -- Yes --> Tier1["Tier 1: Precompiled Pipeline JSON<br/>(from 'bruin internal parse-pipeline')"]
    CheckManifest -- No --> CheckCLI{"bruin CLI installed<br/>& not disabled?"}
    CheckCLI -- Yes --> Tier2["Tier 2: On-Demand CLI Introspection<br/>(Executes 'bruin internal parse-pipeline')"]
    CheckCLI -- No --> Tier3["Tier 3: Static Source Parser<br/>(Parses .bruin.yml, pipeline.yml & assets/**/*)"]

    Tier1 --> ModelRep["ModelRepresentation DAG"]
    Tier2 --> ModelRep
    Tier3 --> ModelRep
    ModelRep --> Engine["tff Core Engine & Rules"]
    Engine --> Output["Reporter & Autofix"]
```

### 1. Multi-Tier Ingestion

* **Tier 1: Precompiled Pipeline JSON (`--manifest`)**: Load JSON produced by `bruin internal parse-pipeline <pipeline_dir>` for deterministic, zero-CLI CI runs.
* **Tier 2: Local `bruin` CLI Introspection**: When `bruin` is available on `PATH` and neither `--safe-mode` (`TFF_SAFE_MODE=1`) nor `TFF_DISABLE_BRUIN_CLI_COMPILATION` is set, tff runs `bruin internal parse-pipeline` to resolve pipeline defaults and assets (falling back to Tier 3 static parsing otherwise).
* **Tier 3: Static Source Parsing**: Zero-dependency fallback parsing `pipeline.yml` defaults, `/* @bruin ... @bruin */` blocks in `.sql` files, `""" @bruin ... @bruin """` docstrings in `.py` files, `"@bruin ... @bruin"` blocks in `.r` files, and standalone `*.asset.yml` / `*.asset.yaml` files (deriving `<folder>.<stem>` asset names when `name:` is omitted).

### 2. Asset Classification Design Decision

Bruin pipelines combine ingestion, SQL, and Python/R assets in the same `assets/` tree. tff classifies them as follows:

* **SQL assets** (`*.sql`, `bq.sql`, `duckdb.sql`, `sf.sql`, `pg.sql`, etc.): Mapped as active, materialized transformation models (`is_external=False`, `is_symbolic=False`). Both SQL AST rules and DAG architectural checks evaluate them.
* **Python and R assets** (`*.py`, `*.r`, `type: python`): Mapped as first-class materialized DAG models (`is_external=False`, `is_symbolic=False`). They participate fully in DAG checks (`layer_integrity`, `custom_exclusions`, `dependency_graph`, `materialization_depth`) and metadata rules (`owner`, `description`, `grain`, `not_null`, `unique_values`), while SQL-only AST rules automatically skip them.
* **`ingestr`, `seed`, `empty`, and sensor assets** (`*.asset.yml` / `type: ingestr | seed | empty`): Mapped as external symbolic source nodes (`is_external=True`, `is_symbolic=True`), mirroring dbt `sources` and Dataform `declarations`.
    * **Why**: `ingestr` and `seed` assets represent raw external ingestion boundaries rather than SQL transformations. Marking them external/symbolic keeps them anchored in the DAG (at layer index `-1` for `layer_integrity` and visible as upstream targets in `dependency_graph`), while preventing SQL linting or transformation-model rules from failing on ingestion YAML configs.

### 3. Bruin Native Policies (`policy.yml`) vs. `tff`

Bruin ships with native governance via [`policy.yml`](https://getbruin.com/docs/bruin/getting-started/policies.html) and `bruin validate`. **tff intentionally stays cleanly separate from `bruin validate`**:

| Concern | Bruin `policy.yml` (`bruin validate`) | `tff` (`fitness_functions.yaml`) |
| :--- | :--- | :--- |
| Asset metadata gates (`owner`, `description`, `columns`, `primary_key`, `checks`) | Native (`asset-has-*` rulesets) | Optional (`rules.metadata.*`) |
| Pipeline-level runtime policies (`pipeline-has-retries`) | Native | Out of scope (delegated to Bruin) |
| SQL AST quality rules (`ban_select_star`, `no_subqueries`, `sql_complexity`, etc.) | Not available | Native (`rules.*`) |
| DAG-level architectural checks (`layer_integrity`, `custom_exclusions`, `duplicate_ctes`, `join_type_parity`, `materialization_depth`, `dependency_graph`) | Not available | Native (`checks.*`) |

Recommended workflow in CI:

1. Run `bruin validate` for Bruin's native pipeline/runtime checks and `policy.yml` contracts.
2. Run `tff lint` / `tff health` for DAG architectural boundaries, cross-model connascence, and SQL AST fitness functions (you can leave `rules.metadata.*` disabled in `fitness_functions.yaml` if already enforced by `policy.yml`, or enable them in `tff` if you want unified health scoring and PR comments).

### 4. Metadata & Quality Check Mapping

tff maps Bruin asset metadata into `ModelRepresentation` attributes:

* **`owner`** → `model.owner`
* **`description`** → `model.description`
* **`columns[].primary_key: true`** → `model.grains`
* **`columns[].checks`** (`not_null`, `unique`, `positive`, `accepted_values`, etc.) and **`custom_checks`** → `model.audits` (`not_null`, `unique_values`, etc.)
* **`depends`** → `model.depends_on`
* **`materialization.type` / `strategy`** → `model.materialized` (`view`, `table`, or `incremental`)

### 5. Layer & Domain Inference

tff recognizes `assets/` alongside `models/` and `definitions/`:

* `assets/sources/raw_users.asset.yml` → layer: `sources` (external/symbolic)
* `assets/staging/stg_users.sql` → layer: `staging`
* `assets/marts/marketing/marketing_customers.sql` → layer: `marts`, domain: `marketing`

---

## CLI Options for Bruin

```bash
# Auto-detect project and run checks:
tff lint

# Explicit provider:
tff lint --provider bruin

# Use precompiled output from `bruin internal parse-pipeline`:
tff lint --manifest pipeline_parsed.json

# Synchronize asset `name:` declarations to file stems:
tff lint --fix

# Health score & domain breakdown:
tff health --group-by domain
```

---

## GitHub Actions & CI/CD Integration

Bruin projects work out of the box with the official GitHub Action (`tjirab/tff@v1`), including `only-changed: "true"`, `diff-against-base: "true"`, and `delta-only: "true"` via the 3-tier resolution strategy (precompiled pipeline JSON, `bruin` CLI, or zero-dependency static source parser):

```yaml
# .github/workflows/tff.yml
name: tff Architectural Fitness Functions

on:
  pull_request:
    branches: [ main ]

jobs:
  tff-bruin:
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
          provider: "bruin"
          fail-under: "80.0"
          fail-level: "error"
          only-changed: "true"
          comment-pr: "true"
```

For advanced inputs, baseline diffing details, and matrix setups, see the [CI/CD Guide](ci_cd.md#5-bruin-3-tier-resolution-strategy).
