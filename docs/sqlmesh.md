# Using tff with SQLMesh

tff integrates with [SQLMesh](https://sqlmesh.com) using the `tff-core` package with the `sqlmesh` extra. It runs fitness checks in two ways:

1. **Directly inside SQLMesh**: Automatically hooks into SQLMesh's native `sqlmesh lint` CLI via a custom project loader.
2. **Via the standalone CLI**: Run checks independently with the `tff lint` command.

---

## Installation

Install the SQLMesh adapter extra:

```bash
# With uv:
uv add "tff-core[sqlmesh]"

# Or pip:
pip install "tff-core[sqlmesh]"
```

---

## Quick Start

1. Add `fitness_functions.yaml` to your SQLMesh project root.
2. Add a `config.py` loader bootstrap in your project root (see below).
3. Execute the linter:

```bash
# Via SQLMesh CLI (runs classification/metadata/naming/select-star rules):
sqlmesh lint

# Via tff standalone CLI (runs rules + architectural checks like layers & graphs):
tff lint
```

---

## Where Configuration Lives

| File | Role | You edit this? |
|------|------|----------------|
| `fitness_functions.yaml` | Toggles, thresholds, rules, schema contracts, and exclusions. | **Yes** — main fitness config (fully consolidated). |
| `settings.yaml` | SQLMesh specific settings, including active linter rules. | **Yes** — normal SQLMesh config. |
| `config.py` | Python file in project root that imports `FitnessLoader` to register the adapter. | **Rarely** — simple ~10 lines of boilerplate. |
| `linter_contract_groups.json` *(optional)* | Legacy external parity definitions for schema contracts (can be defined directly in `fitness_functions.yaml`). | Optional — backwards compatibility. |
| `linter_exclusions.json` *(optional)* | Legacy external exclusions for layer boundaries (can be defined directly in `fitness_functions.yaml`). | Optional — backwards compatibility. |

---

## Loader Bootstrap (`config.py`)

SQLMesh requires configuration loader classes to be defined in Python code. Since SQLMesh rejects having both a `config.py` and `config.yaml` in the same directory, we use `settings.yaml` to store SQLMesh settings, and load them in `config.py` while registering the `FitnessLoader` class:

```python
from pathlib import Path
from sqlmesh.core.config import Config
from sqlmesh.utils.yaml import load as yaml_load
from tff.sqlmesh.loader import FitnessLoader

_settings = yaml_load(Path(__file__).parent / "settings.yaml")
config = Config.parse_obj(_settings).update_with({
    "loader": FitnessLoader,
    "loader_kwargs": {"fitness_functions_config": "fitness_functions.yaml"},
})
```

---

## Rule Name Mapping

When using SQLMesh's native linter (`sqlmesh lint`), rules are enabled under `linter.rules` in `settings.yaml` using their lowercase class names:

| Config Key in `fitness_functions.yaml` | SQLMesh Rule Name | Class Name |
|----------------------------------------|-------------------|------------|
| `classification_macros` | `classificationmacros` | `ClassificationMacros` |
| `sql_complexity` | `sqlcomplexity` | `SqlComplexity` |
| `mart_naming` | `martmodelnamingconvention` | `MartModelNamingConvention` |
| `column_names` | `columnnames` | `ColumnNames` |
| `column_types` | `columntypes` | `ColumnTypes` |
| `metadata.owner` | `nomissingowner` | `NoMissingOwner` |
| `metadata.model_description` (alias: `metadata.description`) | `nomissingdescription` | `NoMissingDescription` |
| `metadata.column_description` | `nomissingcolumndescription` | `NoMissingColumnDescription` |
| `metadata.grain` | `nomissinggrain` | `NoMissingGrain` |
| `metadata.table` | `nomissingtablemetadata` | `NoMissingTableMetadata` |
| `metadata.column` | `nomissingcolumnmetadata` | `NoMissingColumnMetadata` |
| `filename_equals_modelname` | `filenameequalsmodelname` | `FilenameEqualsModelname` |
| `ban_select_star` | `banselectstar` | `BanSelectStar` |
| `no_subqueries` | `nosubqueries` | `NoSubqueries` |
| `no_positional_group_by` | `nopositionalgroupby` | `NoPositionalGroupBy` |
| `no_positional_order_by` | `nopositionalorderby` | `NoPositionalOrderBy` |
| `no_positional_group_by_or_order_by` | `nopositionalgroupbyororderby` | `NoPositionalGroupByOrOrderBy` |
| `environment_agnostic_references` | `environmentagnosticreferences` | `EnvironmentAgnosticReferences` |

---

## CLI Options

### `tff lint`

```bash
tff lint [--project PATH] [--config PATH] [--provider PROVIDER] [--checks CHECK,...] [--fail-level error|warning] [--group-by connascence|model]
```

* **`--project`** / **`-p`**: Path to your project root (default: current directory). Can be specified multiple times for multi-repo SQLMesh environments (e.g. `tff lint -p path/to/project_a -p path/to/project_b`).
* **`--config`**: Path to `fitness_functions.yaml` (default: `fitness_functions.yaml`).
* **`--provider`**: The pipeline engine provider: `auto`, `dbt`, `sqlmesh`, `dataform`, or `bruin` (default: `auto`).
* **`--checks`**: Comma-separated list of checks (e.g., `layer_integrity,custom_exclusions`).
* **`--fail-level`**: Exit non-zero when findings at or above this severity exist (`error` or `warning`, default: `error`).
* **`--group-by`**: Changes report grouping format (`connascence` or `model`, default: `model`).

### `tff health`

```bash
tff health [--project PATH] [--config PATH] [--provider PROVIDER] [--fail-under SCORE] [--scope PATH_PREFIX ...] [--group-by connascence|domain]
```

* **`--project`**: Path to your project root (default: current directory).
* **`--config`**: Path to `fitness_functions.yaml` (default: `fitness_functions.yaml`).
* **`--provider`**: The pipeline engine provider: `auto`, `dbt`, `sqlmesh`, `dataform`, or `bruin` (default: `auto`).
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
        additional_dependencies: ["tff-core[sqlmesh]"]
```

Because SQLMesh projects require the `sqlmesh` Python engine to load and evaluate models, specify `additional_dependencies: ["tff-core[sqlmesh]"]` so pre-commit installs SQLMesh into the hook's isolated virtual environment.

---

## GitHub Actions Integration

Automate SQLMesh architectural quality checks and post PR health comments using the official GitHub Action:

```yaml
# .github/workflows/tff.yml
name: tff Architectural Fitness Functions

on:
  pull_request:
    branches: [ main ]

jobs:
  tff-sqlmesh:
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
          provider: "sqlmesh"
          fail-under: "80.0"
          fail-level: "error"
          only-changed: "true"  # Only gate models modified in this PR
          comment-pr: "true"
```

### Zero-Compilation In-Memory Evaluation
Unlike manifest-driven tools, **SQLMesh requires zero pre-compilation, zero external manifest files, and zero warehouse credentials**. tff parses `.sql` and `.py` model definitions directly using SQLGlot and Python's semantic engine. When running baseline diffing (`diff-against-base: true`), tff evaluates `origin/main` cleanly in memory in a temporary worktree. For more details, see the [CI/CD Guide](ci_cd.md#2-sqlmesh-zero-compilation-native-evaluation).

For advanced inputs, matrix setups, and PR comment details, see the [CI/CD Guide](ci_cd.md).
