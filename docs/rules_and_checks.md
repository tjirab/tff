# Rules and Checks Reference

tff runs two categories of quality guardrails: **Architectural Checks** and **Linter Rules**. All of these are configured in the `fitness_functions.yaml` file in the root of your project.

---

## 🛠️ Auto-Fixer (`--fix`)

tff includes a focused, safe auto-fixer for model declarations. By running `tff lint --fix`, tff safely synchronizes model declarations to match their file stems on disk:

*   **[Filename Equals Model Name](#filename-equals-model-name-filename_equals_modelname)** (`filenameequalsmodelname`, `filename_equals_modelname`):
    *   **SQLMesh**: Updates the model name identifier in the `MODEL (name ...)` declaration block within `.sql` model files.
    *   **Dataform**: Updates or injects the `name: "..."` property inside the `config { ... }` declaration block within `.sqlx` files.
    *   **Bruin**: Updates the `name:` field inside `@bruin` metadata blocks (in `.sql`, `.py`, and `.r` files) or YAML asset definitions (`.asset.yml`/`.asset.yaml`), preserving any schema qualification.

### Design Principles: Safe & Atomic Remediation

To ensure zero risk to production data pipelines, `tff` adheres to strict safety boundaries for automated remediation:

1.  **Atomic File Writes**: All fixes are executed using atomic temporary file creation followed by an atomic filesystem replace operation. Even in the event of an unexpected process interruption, files are never left in a partially written or corrupted state.
2.  **No Lossy SQL AST Rewrites**: Destructive code transformations—such as expanding `SELECT *` across schemas, lifting subqueries into CTEs, or rewriting positional `GROUP BY`/`ORDER BY` clauses—are intentionally not auto-fixed. AST re-serialization can strip comments, introduce whitespace irregularities, or subtly alter query execution semantics.
3.  **No Superficial Metadata Placeholders**: Rules requiring team domain context (such as model owners or descriptions) are not filled with dummy placeholder strings (`"TODO: Add owner"`). Violations remain visible until authors provide meaningful documentation and ownership.
4.  **No Destructive Renames**: `tff` never renames files on disk during linting, preventing broken downstream references or version control churn.

---

## ⚡ Performance: Parallel Traversal & AST Caching

For enterprise DAGs consisting of hundreds or thousands of transformation models, tff provides multi-core parallelism and persistent disk-based caching:

* **Parallel Model Loading & Parsing**: AST parsing is dispatched across a pool of worker processes (`ProcessPoolExecutor`) during model loading.
* **Parallel Duplicate CTE Fingerprinting**: CTE extraction, AST normalization, and cryptographic hashing run concurrently across models.
* **Persistent AST Caching**: Precomputed ASTs are cached in `.tff_cache/ast` keyed by SQLGlot version, target dialect, and model SQL SHA-256 hash. Repeat evaluations achieve sub-second execution speeds.
* **Threaded Rule Execution**: Model-level rules and check definitions run concurrently via thread pools (`run_parallel_model_rule`). Models are dynamically batched to minimize worker thread scheduling overhead.

### Configuration in `fitness_functions.yaml`

```yaml
# Root configuration options:
provider: dbt           # Optional: explicitly set pipeline provider (dbt, sqlmesh, dataform, bruin)
workers: 4              # Optional: number of worker processes (default: auto, capped at CPU count)
chunk_size: 10          # Optional: chunk size of models per thread worker (default: dynamic or TFF_CHUNK_SIZE)
cache_ast: true         # Optional: toggle persistent AST caching (default: true)
cache_dir: ".tff_cache" # Optional: persistent cache directory (default: ".tff_cache")
```

You can also override these on the CLI via `--workers <N>`, `--chunk-size <N>`, `--no-cache`, and `--clear-cache`, or via the `TFF_WORKERS` / `TFF_CHUNK_SIZE` environment variables.

### Task Batch Tuning (`--chunk-size`, `TFF_CHUNK_SIZE`)

When evaluating model-level rules across large repositories (>1,000 models), creating individual tasks per model can introduce thread pool scheduling and synchronization overhead. `tff` automatically groups eligible models into task batches:

* **Dynamic Default Formula**:
  When `TFF_CHUNK_SIZE` is unset, the batch chunk size is calculated dynamically:
  ```python
  max(1, min(100, len(eligible_models) // (pool_size * 4)))
  ```
  This creates approximately 4 batches per worker thread to ensure even thread load balancing, bounded between a minimum of 1 and a maximum of 100 models per batch.

* **Environment Variable Override**:
  You can set `TFF_CHUNK_SIZE` in CI or local environments to tune batch sizes for your workload:
  ```bash
  # Tune batch size for high-volume repositories in CI or local runs
  export TFF_CHUNK_SIZE=50
  tff lint
  ```
  Setting `TFF_CHUNK_SIZE=1` reverts to single-model execution per task.

---

## Shared Layer Filtering & Severity Configuration

Most checks and rules inherit a common schema for layer filtering and severity overrides in `fitness_functions.yaml`:

```yaml
rules:
  some_rule:
    enabled: true             # Toggle the rule on or off (default: true)
    severity: warning         # Optional: 'error' or 'warning'
    skip_layers: [staging]    # List of layers where this rule should NOT run
    only_layers: [marts]      # If specified, the rule ONLY runs on these layers
```

### Severity Levels (`error` | `warning`)

Every built-in and custom check (`checks.<name>`) and rule (`rules.<name>`) supports configuring `severity` to either `error` or `warning` (case-insensitive):

| Value | Behavior |
| :--- | :--- |
| `error` | Emits `ERR` findings that fail CI runs under the default `--fail-level error`. |
| `warning` | Emits `WRN` findings that are reported without failing CI unless `--fail-level warning` is specified. |

* **Default severities**: Most checks and rules default to `error`. `duplicate_ctes` and `connascence_of_value` default to `warning`.
* **Threshold-based checks & rules** (`dependency_graph`, `materialization_depth`, `sql_complexity`):
    * When `severity` is **omitted**, findings follow the configured warn/fail thresholds (`warning` when exceeding the warn threshold, `error` when exceeding the fail threshold).
    * When `severity` is **explicitly set** to `warning` or `error`, all findings emitted by that check or rule use the configured severity.
* **Metadata sub-rules** (`rules.metadata`):
    * Set `rules.metadata.severity` as the group default for all metadata checks (`owner`, `description`, `grain`, `not_null`, `unique_values`, `table`, `column`).
    * Override individual sub-rules inline (e.g. `owner: { enabled: true, severity: warning }`) or at the top level (`rules.no_missing_owner: { severity: warning }`).
    * Precedence: top-level rule (`rules.no_missing_<field>.severity`) > inline field (`rules.metadata.<field>.severity`) > group default (`rules.metadata.severity`) > built-in default (`error`).
* **Custom plugin checks & rules**: Both model-level plugin rules and DAG-level plugin checks honor `severity` configured under `rules.<id>` or `checks.<id>`.
* **Execution errors**: `rule_execution_error` diagnostics always remain `error` and are never downgraded by a check's `severity` setting.

---

## 1. Architectural Checks

Architectural checks evaluate the structure, dependencies, and layout of your entire project DAG. They are run via the `tff lint` or `tff health` CLI commands.

### Layer Integrity (`layer_integrity`)

* **What it checks**:
    * **Unidirectional Dependency Flow**: Ensures models in upstream layers do not depend on models in downstream layers (as defined by the index order in `layers.order`).
    * **Mart Domain Isolation**: Ensures models within the `marts` layer (models/marts) do not depend on models in other domains within the `marts` layer (e.g., `models/marts/finance` cannot depend on `models/marts/marketing`).
* **How to configure**:
  Defined under `checks.layer_integrity` in `fitness_functions.yaml`.
  ```yaml
  layers:
    order: [staging, core, marts]  # Bottom-to-top hierarchy order
    prefixes:                      # Optional fallback when folders are domain-first
      stg_: staging
      fct_: marts
      dim_: marts

  checks:
    layer_integrity:
      enabled: true
  ```
  Layers are resolved from directory names under `models/` (or `definitions/`), explicit `meta.layer` / `tags`, and finally filename/model prefixes (`layers.prefixes`, filtered to layers present in `layers.order`). Use `tff init --preset <medallion|dbt-standard|kimball|domain-driven>` (or `--detect`) to scaffold non-default hierarchies.

---

### Custom Exclusions (`custom_exclusions`)

* **What it checks**:
    * Enforces custom dependency boundaries. It blocks defined layer/domain dependencies and supports specifying whitelist exceptions. Exclusions can be defined directly in `fitness_functions.yaml` or in a separate JSON file.
* **How to configure**:
  Defined directly under `exclusions` and `allowed_exceptions` (or under `checks.custom_exclusions`) in `fitness_functions.yaml`:
  ```yaml
  exclusions:
    - source_layer: core
      target_layer: derived
    - source_layer: core
      source_domain: finance
      target_layer: marts
      target_domain: marketing

  allowed_exceptions:
    - model: derived.model_name
      dependency: core.dependency_name

  checks:
    custom_exclusions:
      enabled: true
  ```
  Alternatively, you can point to an external JSON exclusions file (e.g. `linter_exclusions.json`):
  ```yaml
  exclusions_path: linter_exclusions.json  # Relative to project root

  checks:
    custom_exclusions:
      enabled: true
  ```
  The exclusions file (e.g., `linter_exclusions.json`) has the following structure:
  ```json
  {
    "exclusions": [
      {
        "source_layer": "core",
        "target_layer": "derived"
      },
      {
        "source_layer": "core",
        "source_domain": "finance",
        "target_layer": "marts",
        "target_domain": "marketing"
      }
    ],
    "allowed_exceptions": [
      {
        "model": "derived.model_name",
        "dependency": "core.dependency_name"
      }
    ]
  }
  ```
    * **`exclusions`**: A list of blocked dependencies. If a model in the `target_layer`/`target_domain` depends on a model in the `source_layer`/`source_domain` (which is the source of the dependency relation), a violation is raised. Omitting domain fields matches all domains in that layer.
    * **`allowed_exceptions`**: Specific `model` → `dependency` pairs to allow even if they match an exclusion rule.

#### Metadata/Tag-driven Fallback

If models are organized by functional theme rather than layer directories, `layer_integrity` and `custom_exclusions` will automatically fall back to using tags and metadata:

* **Layer**: Set a tag matching one of the layers in the `layers.order` list, or define a `layer` key in model metadata.
* **Domain**: Prefix a tag with `domain:`, e.g., `domain:finance`, or define a `domain` key in model metadata.

**Example (Functional Theme Layout)**:
Assume a model is located at `models/finance/payments_cleared.sql`. Since `finance` is not in your configured `layers.order`, tff's directory parser cannot determine the layer automatically. You can explicitly tag/annotate it:

* **dbt (`schema.yml`)**:
  ```yaml
  models:
    - name: payments_cleared
      config:
        tags: ["marts"]       # Layer: resolves to marts layer
        meta:
          domain: billing     # Domain: sets domain to billing
  ```

* **SQLMesh (`payments_cleared.sql`)**:
  ```sql
  MODEL (
    name finance.payments_cleared,
    kind VIEW,
    tags (marts),             -- Resolves the model layer to marts
    meta (
      domain billing          -- Resolves the model domain to billing
    )
  );
  ```

#### YAML-based Configuration

Instead of or in addition to a JSON file, custom exclusion rules and exceptions can also be defined directly in `fitness_functions.yaml` under `checks.custom_exclusions` using tags and metadata selectors:

```yaml
checks:
  custom_exclusions:
    enabled: true
    exclusions:
      # Exclude public models from depending on pii models via tags
      - source_tag: "pii"
        target_tag: "public"
      # Exclude based on metadata key-value pairs
      - source_meta:
          team: "marketing"
        target_meta:
          team: "finance"
      # Combine layer/domain with tag/meta selectors
      - source_layer: "core"
        source_tag: "confidential"
        target_layer: "marts"
    allowed_exceptions:
      - model: "marts.public_model"
        dependency: "core.confidential_model"
```

---

### Schema Contracts (`schema_contracts`)

* **What it checks**:
    * Enforces schema structural parity between related models to ensure they stay in sync. Contracts can be configured directly in `fitness_functions.yaml` or in an external JSON file.
* **How to configure**:
  Defined under `contract_groups` (or under `checks.schema_contracts`) in `fitness_functions.yaml`:
  ```yaml
  contract_groups:
    column_parity_groups:
      - reference: models/core/dim_customer_ref.sql
        exclude_columns: [created_at, updated_at]
        members:
          - models/core/dim_customer_replica.sql

    dimension_parity_groups:
      - left: models/core/fact_sales.sql
        right: models/core/fact_orders.sql

  checks:
    schema_contracts:
      enabled: true
  ```
  Alternatively, you can point to an external JSON contract groups file (e.g. `linter_contract_groups.json`):
  ```yaml
  contract_groups_path: linter_contract_groups.json  # Relative to project root

  checks:
    schema_contracts:
      enabled: true
  ```

The schema contracts file (e.g., `linter_contract_groups.json`) supports two contract formats:

#### 1. Column Parity Groups

Enforces that member models contain the exact same columns in the exact same order as a reference model.

```json
{
  "column_parity_groups": [
    {
      "models_dir": "models/core",
      "reference": "dim_customer_ref.sql",
      "exclude_columns": ["created_at", "updated_at"],
      "reference_substitutions": {
        "customer_id": "id"
      },
      "members": [
        {
          "file": "dim_customer_replica.sql",
          "substitutions": {
            "cust_id": "id"
          }
        }
      ]
    }
  ]
}
```

* `models_dir`: The base directory within the project root for the files.
* `reference`: The SQL file of the source-of-truth model.
* `exclude_columns` (optional): Columns to ignore in the comparison.
* `reference_substitutions` (optional): Maps reference columns to a common name for comparison.
* `members`: The list of member models. Each member can define own `substitutions` to align column names.

#### 2. Dimension Parity Groups

Enforces that two models contain the exact same set of dimension columns, regardless of their select order.

```json
{
  "dimension_parity_groups": [
    {
      "models_dir": "models/core",
      "left": {
        "file": "fact_sales.sql",
        "exclude_columns": ["revenue"]
      },
      "right": {
        "file": "fact_orders.sql",
        "exclude_columns": ["quantity"]
      }
    }
  ]
}
```

* `left` / `right`: The configuration for each of the two models to compare, along with optional column exclusions.

---

### Dependency Graph (`dependency_graph`)

* **What it checks**:
    * Monitors the DAG shape for high coupling. It tracks:
        * **`fan_in` (Inward Coupling)**: The number of upstream models that *this* model directly depends on.
        * **`fan_out` (Outward Coupling / Blast Radius)**: The number of downstream models that depend on this model.
* **How to configure**:
  Defined under `checks.dependency_graph` in `fitness_functions.yaml`.
  ```yaml
  checks:
    dependency_graph:
      enabled: true
      fan_out_warn: 15
      fan_out_fail: 25
      fan_in_warn: 10
      skip_layers: [staging]
  ```
    * `fan_out_warn` (int, default: 15): Warn if a model's fan-out is higher than this value.
    * `fan_out_fail` (int, default: 25): Fail (raise an error) if a model's fan-out is higher than this value.
    * `fan_in_warn` (int, default: 10): Warn if a model's fan-in is higher than this value.

---

### Materialization Depth (`materialization_depth`)

* **What it checks**:
    * Calculates the nesting depth of SQL models materialized as `view`. Views built on other views incur overhead.
    * A view's depth is calculated recursively: `1 + max(depth of view dependencies)`.
    * Non-views (e.g., `table`, `incremental`, or `seed` models) reset the depth calculation and have a depth of `0`.
* **How to configure**:
  Defined under `checks.materialization_depth` in `fitness_functions.yaml`.
  ```yaml
  checks:
    materialization_depth:
      enabled: true
      max_depth_warn: 3
      max_depth_fail: 5
      skip_layers: [staging]
  ```
    * `max_depth_warn` (int, default: 3): Warn if nesting depth exceeds this.
    * `max_depth_fail` (int, default: 5): Raise an error if nesting depth exceeds this.

---

### Duplicate CTEs (`duplicate_ctes`)

* **What it checks**:
    * Identifies "Connascence of Algorithm" by flagging duplicate or near-identical transformation logic inside CTEs across different models.
    * CTEs are parsed, canonicalized using `sqlglot` to ignore whitespace/formatting differences, and hashed.
    * CTE extraction and fingerprinting run concurrently across a parallel worker pool for high-performance traversal on large DAGs.
    * Only "complex" CTEs are checked. A CTE is complex if it has a minimum AST node count and contains a structural element (`JOIN`, `WHERE`, `GROUP BY`, `HAVING`, `WINDOW`, `CASE`, or `IF`).
    * Centrally managed CTE transformation logic generated by shared macros (dbt Jinja macros, SQLMesh macros, or Dataform functions) is automatically detected and excluded from duplication findings when `ignore_macros: true` (default).
* **How to configure**:
  Defined under `checks.duplicate_ctes` in `fitness_functions.yaml`.
  ```yaml
  checks:
    duplicate_ctes:
      enabled: true
      severity: warning      # Severity of finding: 'warning' or 'error'
      min_ast_nodes: 12      # Minimum AST node count to analyze (default: 12)
      ignore_macros: true    # Ignore duplicate CTEs originating from shared macros (default: true)
      skip_layers: [staging]
  ```

---

### Connascence of Value (`connascence_of_value`)

* **What it checks**:
    * Identifies "Connascence of Value" by flagging literal values (strings, numbers) duplicated across multiple models.
    * Only domain-meaning literals are checked. Structural and technical SQL literals are automatically excluded based on AST context:
        * Literals inside `LIMIT` or `OFFSET` clauses.
        * Data type parameters and precision/scale definitions (e.g. `DECIMAL(15, 2)`, `VARCHAR(255)`).
        * Rounding and truncation precision/scale arguments (e.g. `ROUND(amount, 2)`, `TRUNC(amount, 2)`).
        * String splitting delimiter and index arguments (e.g. `SPLIT_PART(email, '@', 2)`).
        * Positional string slicing parameters (e.g. `SUBSTRING(name, 1, 10)`, `LEFT(name, 5)`, `RIGHT(name, 5)`).
        * String concatenation operators (`||` / `DPipe`) and `CONCAT_WS` separators.
        * Mathematical divisors in arithmetic division (e.g. `amount / 100.00` cents-to-dollars divisor).
        * Subscript/bracket key and index access on semi-structured or array fields (e.g. `payload['status']`, `row[0]`).
        * Semi-structured property and struct extraction functions (e.g. `GET(obj, 'status')`, `STRUCT_EXTRACT(data, 'status')`).
    * Short punctuation characters (`|`, ` `, `-`, `_`, `/`, `:`) are ignored by default and configurable via `ignored_punctuation`.
    * Tiny string literals can be excluded by setting `min_length` (e.g. `min_length: 3` to ignore `'0'`, `'-1'`, `''`, `'3'`).
    * Project-specific literal escapes can be added to `ignored_values`.
    * Grouping is case-insensitive for strings, but the original casing is preserved in the findings messages.
* **How to configure**:
  Defined under `checks.connascence_of_value` in `fitness_functions.yaml`.
  ```yaml
  checks:
    connascence_of_value:
      enabled: true
      severity: warning               # Severity of finding: 'warning' or 'error'
      min_occurrences: 2             # Minimum number of unique models sharing a literal to trigger (default: 2)
      min_length: 0                  # Minimum length for string literals to check (default: 0)
      ignored_values: ["0", "1", ""]  # List of literals to ignore (default: ['0', '1', ''])
      ignored_punctuation: ["|", " ", "-", "_", "/", ":"] # Punctuation strings to ignore (default: ['|', ' ', '-', '_', '/', ':'])
      skip_layers: [staging]
  ```

* **Why it matters (The "Why")**:
  Connascence of Value occurs when two or more components must share a specific value (literal/constant) to function correctly. If that value changes in the source data or business rules (e.g. `'premium_tier'` becomes `'premium_membership'`), all models containing it must be updated simultaneously. If any are missed, it silently introduces data discrepancies between your models (e.g. marketing counts new users but finance continues to filter on the old tier name).

* **Example of Duplication**:
  ```sql
  -- premium_users.sql
  SELECT * FROM {{ ref('dim_users') }} WHERE status = 'premium_tier'

  -- premium_revenue.sql
  SELECT * FROM {{ ref('finance_revenue') }} WHERE status = 'premium_tier'
  ```

* **How to Resolve**:
    1. **Upstream Classification (Recommended)**: Evaluate and rename/classify the status once in a staging layer, exposing it downstream as a simple boolean flag:
       ```sql
       -- stg_users.sql
       SELECT user_id, (status = 'premium_tier') AS is_premium FROM raw_users
       
       -- Downstream models
       SELECT * FROM {{ ref('stg_users') }} WHERE is_premium
       ```
    2. **Classification Macros**: Encapsulate the comparison predicate or status value into a reusable macro, transforming Connascence of Value into weaker Connascence of Name:
       ```sql
       -- dbt macro or SQLMesh @macro
       SELECT * FROM {{ ref('dim_users') }} WHERE {{ is_premium_tier('status') }}
       ```
    3. **Project-Level Variables**: Define the value as a project variable (e.g. in `dbt_project.yml` or SQLMesh config) for environment configurations or global thresholds, and reference it via Jinja:
       ```sql
       SELECT * FROM {{ ref('stg_users') }} WHERE status = '{{ var("premium_tier_name") }}'
       ```
    4. **Mapping Tables (Seeds)**: For larger sets of constants or multi-attribute categories (e.g., list of VIP email domains, country code lookups), load them via a seed CSV and perform a `JOIN` or `WHERE IN (SELECT ... FROM {{ ref('seed') }})`.

---

### Join Type Parity (`join_type_parity`)

* **What it checks**:
    * Validates data type parity for joined columns across SQL queries to eliminate **Connascence of Type (CoT)**.
    * Walks join condition expressions (`ON left.col = right.col` and `USING (col)`), extracts columns on both sides, resolves their data types from project model metadata, and flags any incompatible type mismatches.
    * Honors explicit casts (e.g. `CAST(id AS VARCHAR) = user_id`), infers return types of common scalar and wrapper functions (e.g. `LOWER`, `UPPER`, `TRIM`, `CONCAT`, `DATE_TRUNC`, `DATE`, `TIMESTAMP`, `COALESCE`, `IF`, `CASE`), and recognizes dialect-equivalent type families (e.g. `VARCHAR` ↔ `TEXT`, `INT` ↔ `BIGINT`).

* **Why it matters (The "Why")**:
  Joining columns with mismatching data types (e.g. `VARCHAR` joined to `INTEGER`) causes dynamic type casting overhead across every processed row, disables database index and partition scans, or leads to runtime execution failures. It introduces **Connascence of Type (CoT)** where models are tightly and invisibly coupled to upstream internal type representations.

* **How to configure**:
  Defined under `checks.join_type_parity` in `fitness_functions.yaml`:
  ```yaml
  checks:
    join_type_parity:
      enabled: true
      severity: error                # 'error' or 'warning'
      skip_layers: [staging]          # Optional: layers to skip
      equivalent_types:              # Optional: custom equivalent type families
        text: [text, varchar, string, char, nvarchar]
        integer: [int, integer, bigint, smallint, tinyint]
        numeric: [decimal, numeric, number]
        float: [float, double, real]
        timestamp: [timestamp, timestamptz, timestamp_ntz, datetime]
  ```

* **Example Violation**:
  ```sql
  -- users.id is INT, orders.user_id is VARCHAR
  SELECT u.name, o.amount
  FROM raw.users u
  JOIN raw.orders o ON u.id = o.user_id;  -- Flags CoT: INT compared with VARCHAR
  ```

* **How to Resolve**:
    1. **Align Upstream Schema (Recommended)**: Cast or define the column with the correct canonical type in the upstream staging model.
    2. **Explicit Casting**: If disparate types are intentional, add an explicit `CAST` at the join condition:
       ```sql
       SELECT u.name, o.amount
       FROM raw.users u
       JOIN raw.orders o ON CAST(u.id AS VARCHAR) = o.user_id;
       ```

---

## 2. Linter Rules

Linter rules inspect individual model files to enforce code style, conventions, and database-independent references.

For SQLMesh projects, these rules run dynamically inside SQLMesh (e.g., `sqlmesh lint`) using the lowercase class name.

---

### Ban SELECT * (`ban_select_star`)

* **What it checks**:
    * Disallows the use of wildcard `SELECT *` statements. Requires explicit column naming to reduce model coupling. Aggregate count expressions (e.g., `COUNT(*)`, `COUNT(DISTINCT *)`) are permitted.
* **How to configure**:
  Defined under `rules.ban_select_star` in `fitness_functions.yaml`.
  ```yaml
  rules:
    ban_select_star:
      enabled: true
      skip_layers: [sources]
  ```
    * **SQLMesh Rule Name**: `banselectstar`
    * Default `skip_layers`: `["sources"]`

---

### No Subqueries (`no_subqueries`) <a id="no-subqueries-no_subqueries"></a>

* **What it checks**:
    * Disallows inline subqueries in model queries. Requires query transformations to be structured cleanly using Common Table Expressions (CTEs) or modular upstream models.
    * Inspects all subquery forms across the query AST:
        * Inline subqueries / derived tables in `FROM` or `JOIN` clauses.
        * Scalar subqueries in `SELECT` projections.
        * Predicate subqueries in `WHERE` or `HAVING` filters (e.g. `IN (SELECT ...)`, comparison predicates).
        * Existential subqueries (`EXISTS (SELECT ...)`).
        * Nested subqueries inside CTE definitions.
* **How to configure**:
  Defined under `rules.no_subqueries` in `fitness_functions.yaml`.
  ```yaml
  rules:
    no_subqueries:
      enabled: true
      skip_layers: [sources]
  ```
    * **SQLMesh Rule Name**: `nosubqueries`
    * Default `skip_layers`: `["sources"]`

---

### No Positional GROUP BY/ORDER BY (`no_positional_group_by_or_order_by`) <a id="no-positional-group-byorder-by-no_positional_group_by_or_order_by"></a>

* **What it checks**:
    * Prevents using ordinal integers (e.g., `GROUP BY 1, 2` or `ORDER BY 1 DESC`) instead of explicit column name references.
    * Can be configured together under `rules.no_positional_group_by_or_order_by`, or individually via `rules.no_positional_group_by` and `rules.no_positional_order_by`.
* **How to configure**:
  Defined under `rules.no_positional_group_by_or_order_by` or individual rule sections in `fitness_functions.yaml`.
  ```yaml
  rules:
    # Option 1: Configure together with individual toggles
    no_positional_group_by_or_order_by:
      enabled: true
      group_by: true
      order_by: true
      skip_layers: [sources]

    # Option 2: Configure separately
    no_positional_group_by:
      enabled: true
      skip_layers: [sources]

    no_positional_order_by:
      enabled: true
      skip_layers: [sources]
  ```
    * **Checks**:
        * `no_positional_group_by` (`nopositionalgroupby`): flags positional `GROUP BY` references.
        * `no_positional_order_by` (`nopositionalorderby`): flags positional `ORDER BY` references.
        * `no_positional_group_by_or_order_by` (`nopositionalgroupbyororderby`): legacy umbrella check name.
    * Default `skip_layers`: `["sources"]`

---

### Environment Agnostic References (`environment_agnostic_references`)

* **What it checks**:
    * Blocks hardcoded references to specific database catalog or schema names (like `prod.database.table`).
    * Table references are parsed, and the non-table prefixes are scanned case-insensitively against the banned list.
* **How to configure**:
  Defined under `rules.environment_agnostic_references` in `fitness_functions.yaml`.
  ```yaml
  rules:
    environment_agnostic_references:
      enabled: true
      banned_environments: [prod, dev, staging, uat, qa]
  ```
    * **SQLMesh Rule Name**: `environmentagnosticreferences`
    * `banned_environments` (list of strings, default: `["prod", "dev", "staging", "uat", "qa"]`): Environment strings to block.

---

### Classification Macros (`classification_macros`)

* **What it checks**:
    * Enforces "Connascence of Meaning" by requiring classification columns to use standard macros instead of inline `CASE` statements.
    * If a query defines an inline `CASE ... END AS <column>` matching a key in `columns`, it flags a violation unless the corresponding macro pattern is matched in the query.
* **How to configure**:
  Defined under `rules.classification_macros` in `fitness_functions.yaml`.
  ```yaml
  rules:
    classification_macros:
      enabled: true
      skip_layers: [sources]
      columns:
        product_type: "@product_type\\b"
        billing_segment: "@BILLING_SEGMENT\\b"
  ```
    * **SQLMesh Rule Name**: `classificationmacros`
    * `columns`: A dictionary mapping target column names to regex patterns matching their expected macro representations.
    * Default `skip_layers`: `["sources"]`

---

### SQL Complexity (`sql_complexity`)

* **What it checks**:
    * Evaluates maintainability metrics of a model query:
        * `cte_count`: Number of common table expressions.
        * `join_count`: Number of `JOIN` statements.
        * `line_count`: Total lines of code (ignoring empty lines and SQLMesh `MODEL` blocks).
        * `decision_points`: Number of cyclomatic branching decision points (with differentiation between simple value-mappings and searched branching logic, plus boolean operators `AND`/`OR` in `WHERE` clauses).
        * `nested_subquery_in_final_select`: Warns if a subquery is nested in the final SELECT statement FROM or JOIN clauses.

* **Decision Points Calculation**:
    * **Simple CASE Expressions**: Either ANSI syntactic simple CASE (`CASE <operand> WHEN <val> ... END`) or searched CASE statements where all `WHEN` clauses perform 1-to-1 equality comparisons against the same column. These represent discrete categorical lookups or dictionary mappings and contribute **1 decision point** for the entire `CASE` block, regardless of how many `WHEN` branches exist. This prevents dbt macros expanding into multi-branch mappings from artificially inflating model complexity.
    * **Searched CASE Expressions**: General `CASE WHEN <condition> THEN ... END` constructs evaluating arbitrary conditions or multiple columns. Each `WHEN` condition represents an independent decision branch and contributes **1 decision point**. The enclosing `CASE` keyword is not double-counted.
    * **Standalone `IF(...)`**: Scalar conditional functions (e.g. DuckDB/BigQuery `IF(condition, true_val, false_val)`) contribute **1 decision point**.
    * **WHERE Predicates**: Each `AND` or `OR` operator in `WHERE` filter clauses contributes **1 decision point**.
* **How to configure**:
  Defined under `rules.sql_complexity` in `fitness_functions.yaml`.
  ```yaml
  rules:
    sql_complexity:
      enabled: true
      thresholds:
        decision_points: [15, 25]  # [warn_threshold, fail_threshold]
        cte_count: [8, 12]
        join_count: [8, 12]
        line_count: [250, 400]
  ```
    * **SQLMesh Rule Name**: `sqlcomplexity`
    * `thresholds`: Map of metric to `[warn_threshold, fail_threshold]` integer pairs. Exceeding `warn_threshold` raises a warning; exceeding `fail_threshold` raises an error. Unconfigured metrics inherit standard default thresholds. Individual metrics can be explicitly disabled by setting their threshold to `null` (or `false`).
    * `severity` (string, optional): Explicit severity override (`"warning"` or `"error"`). When omitted, breaches follow the `[warn_threshold, fail_threshold]` pairs. When set to `"warning"`, all complexity breaches emit as warnings; when set to `"error"`, all complexity breaches (including warn-threshold breaches) emit as errors.
    * *Note*: The legacy `warn_only` setting is deprecated and no longer supported; use `severity: warning` or threshold pairs instead.

---

### Mart Naming (`mart_naming`)

* **What it checks**:
    * Enforces naming conventions for models residing inside subfolders of the `marts` layer directory.
    * Ensures that the filename starts with the name of the subfolder directory (e.g., `marts/marketing/ad_performance.sql` should be named `marketing_ad_performance.sql`).
* **How to configure**:
  Defined under `rules.mart_naming` in `fitness_functions.yaml`.
  ```yaml
  rules:
    mart_naming:
      enabled: true
      layer_name: marts
      rule: prefix_with_subdirectory
  ```
    * **SQLMesh Rule Name**: `martmodelnamingconvention`
    * `layer_name` (string, default: `"marts"`): Folder name of the marts layer.
    * `rule` (string, default: `"prefix_with_subdirectory"`): Naming rule to enforce.

---

### Column Names (`column_names`)

* **What it checks**:
    * Enforces naming standards on column columns by checking for deprecations or forbidden substrings.
* **How to configure**:
  Defined under `rules.column_names` in `fitness_functions.yaml`.
  ```yaml
  rules:
    column_names:
      enabled: true
      replacements:
        api_request: api_call
        cust_id: customer_id
  ```
    * **SQLMesh Rule Name**: `columnnames`
    * `replacements`: A dictionary mapping search regex patterns (deprecated names) to target replacement suggestions (applied via `re.sub`).

---

### Column Types (`column_types`)

* **What it checks**:
    * Ensures columns matching specific name patterns are defined with expected data types (e.g., columns ending in `_id` must be typed as `text`).
* **How to configure**:
  Defined under `rules.column_types` in `fitness_functions.yaml`.
  ```yaml
  rules:
    column_types:
      enabled: true
      rules:
        - name: id_is_text
          pattern: "_id$"
          data_type: text
      equivalent_types:
        text: [text, varchar]
  ```
    * **SQLMesh Rule Name**: `columntypes`
    * `rules`: A list of rule entries containing:
        * `name`: Identifier of the rule.
        * `pattern`: Regex matching column names.
        * `data_type`: Expected SQL data type.
    * `equivalent_types`: A dictionary of synonym types mapping an expected type to list of accepted equivalent strings.

---

### Metadata (`metadata`) <a id="metadata-metadata"></a>

* **What it checks**:
    * Enforces model metadata documentation and testing:
        * **`owner`**: Validates that the model config has a specified owner.
        * **`model_description`** (alias: **`description`**): Validates that the model description is defined and non-empty. The legacy `description` key is retained for backwards compatibility.
        * **`column_description`**: Validates that every column on the model has a non-empty description (defaults to `false`).
        * **`grain`**: Validates that grains (primary key/grain definition) are specified.
        * **`not_null`**: Validates that the model has a `not_null` audit (SQLMesh) or test (dbt).
        * **`unique_values`**: Validates that the model has a `unique_values` audit (SQLMesh) or `unique` test (dbt).
        * **`table`** (or **`tables`**): Validates custom table-level metadata attributes, presence, allowed values, or regex patterns (e.g., requiring tables to specify `priority: <value>`).
        * **`column`** (or **`columns`**): Validates column-level metadata attributes or tags across model columns (e.g., requiring every column to be tagged either `'pii'` or `'not_pii'`).
* **How to configure**:
  Defined under `rules.metadata` in `fitness_functions.yaml`.
  ```yaml
  rules:
    metadata:
      enabled: true
      severity: warning                        # Optional group default ('error' or 'warning')
      owner: true                              # Boolean or { enabled: true, severity: error }
      model_description:                       # Legacy alias: 'description'
        enabled: true
        severity: warning
      column_description:
        enabled: true
        severity: warning
      grain: true
      not_null: true
      unique_values: true

      # Custom table-level metadata requirements:
      table:
        priority: true                         # Requires 'priority' to exist in model meta or tags
        tier: ["tier1", "tier2", "tier3"]      # Requires 'tier' with one of the allowed values

      # Custom column-level metadata requirements:
      column:
        tag:
          allowed_values: ["pii", "not_pii"]   # Requires every column to be tagged 'pii' or 'not_pii'
        classification:
          required: false                      # Optional, but if present must match allowed values
          allowed_values: ["public", "internal", "confidential"]
  ```
    * Custom table attributes can also be declared directly at the top level of `rules.metadata` (e.g. `priority: true`).
    * **Rule Finding IDs**: Runs as separate checks:
        * `nomissingowner`
        * `nomissingdescription`
        * `nomissingcolumndescription` (alias: `columndescription`)
        * `nomissinggrain`
        * `nomissingnotnull`
        * `nomissinguniquevalues`
        * `nomissingtablemetadata` (alias: `tablemetadata`)
        * `nomissingcolumnmetadata` (alias: `columnmetadata`)

---

### Filename Equals Model Name (`filename_equals_modelname`) [Auto-fixable] <a id="filename-equals-model-name-filename_equals_modelname"></a>

* **What it checks**:
    * Validates that the model's catalog identifier matches the stem of its source SQL file on disk.
* **Auto-fix**: Supported via `tff lint --fix` to safely update the model declaration (`MODEL (name ...)` in SQLMesh, `config { name: "..." }` in Dataform, or `name:` in Bruin assets) to match the file stem.
* **How to configure**:
  Defined under `rules.filename_equals_modelname` in `fitness_functions.yaml`.
  ```yaml
  rules:
    filename_equals_modelname:
      enabled: true
  ```
    * **SQLMesh Rule Name**: `filenameequalsmodelname`

!!! note "Per-Model Error Isolation"
    If an unexpected error (such as a syntax error or AST parsing exception) prevents a rule from evaluating a model, tff isolates the failure and emits a `rule_execution_error` diagnostic finding. See [Diagnostic Findings & Error Isolation (`rule_execution_error`)](#5-diagnostic-findings-error-isolation-rule_execution_error) for details.

---

## 3. Health Scoring Configuration

tff calculates an overall architecture health score (0–100) aggregated from all executed checks. By default, every check carries equal weight (`1.0`), and failures subtract penalties proportionally (an error penalty of `1.0` and warning penalty of `0.5` per affected model; or `100.0` error and `50.0` warning for project-level checks).

You can configure custom weights and failure penalties under the `health:` section in `fitness_functions.yaml`.

### Check and Category Weights

Assign custom relative weights to prioritize specific quality dimensions. Checks with higher weights have a greater influence on the overall score.

```yaml
health:
  weights:
    layer_integrity: 3.0       # Higher weight for critical architectural boundaries
    schema_contracts: 2.0
    column_names: 0.5           # Lower weight for naming conventions
    metadata: 1.5

  # Optionally set weights by connascence category
  category_weights:
    dynamic_coupling: 2.0       # Connascence of Timing / Execution
    static_coupling: 1.5        # Connascence of Position / Meaning
    naming: 0.75                # Connascence of Name
```

* **Check-level weights (`weights`)**: Map check or rule names (e.g. `layer_integrity`, `ban_select_star`) to a positive float weight.
* **Category weights (`category_weights`)**: Map categories (e.g. `connascence_of_algorithm`, `dynamic_coupling`, `metadata`) to a positive float weight. If both category and check weights are specified, check-level weights take precedence.

### Weight Calibration Guidelines

When introducing new lint rules or architectural checks, align their default weights and penalty bounds according to scope:

| Dimension / Scope | Typical Weight Bounds | Default Error Penalty | Default Warning Penalty | Rationale |
| :--- | :--- | :--- | :--- | :--- |
| **Cross-Model / Architectural DAG Checks** (e.g. `layer_integrity`, `dependency_graph`, `schema_contracts`) | `2.0` – `3.0` | `100.0` (Project-level) | `50.0` (Project-level) | Structural defects span multiple pipelines or domain boundaries; failure represents system-wide architectural drift. |
| **High-Impact Semantic Coupling** (e.g. `duplicate_ctes`, `join_type_parity`, `connascence_of_value`) | `1.5` – `2.0` | `1.0` (Model-level) | `0.5` (Model-level) | Cross-model algorithm or type mismatches that cause query bloat or type coercion degradation across downstream consumers. |
| **Single-Model Linter Rules** (e.g. `ban_select_star`, `no_positional_group_by`, `environment_agnostic_references`) | `1.0` | `1.0` (Model-level) | `0.5` (Model-level) | Local code smells within isolated models; penalties scale with the total number of checked models ($M$). |
| **Style & Metadata Hygiene** (e.g. `mart_naming`, `column_names`, `metadata`) | `0.5` – `1.0` | `1.0` (Model-level) | `0.5` (Model-level) | Documentation and surface naming conventions; lower impact on runtime correctness and schema stability. |

#### Stability and Drift Guarantees Across Releases

1. **Deterministic Bounding**: All check scores evaluate to the range $[0.0, 100.0]$. Overall scores are weighted averages bounded within $[0.0, 100.0]$.
2. **Tolerance Bounds**: Minor releases must preserve existing check weights ($w_i = 1.0$ default) unless an explicit configuration override or migration path is provided.
3. **Model Cardinality Invariance**: Model-level check scores use $100 \times \left(1 - \frac{\text{penalties}}{M}\right)$, ensuring that adding compliant models to a repo cannot decrease scores.

### Failure Penalties

Customize the penalty points deducted for errors and warnings:

```yaml
health:
  penalties:
    # Model-level penalties (deducted proportionally to model count)
    error: 1.0                  # Default: 1.0
    warning: 0.5                # Default: 0.5

    # Project-level penalties (subtracted directly from the check's 100-point score)
    project_error: 100.0        # Default: 100.0 (or decimal 1.0)
    project_warning: 50.0       # Default: 50.0 (or decimal 0.5)

    # Check-specific overrides
    checks:
      schema_contracts:
        error: 2.0              # Strict penalty for schema mismatch
      column_names:
        warning: 0.1            # Mild penalty for column name warnings
```

### Scoring Formula

1. **Model-Level Checks** (e.g. `ban_select_star`, `metadata`):

    $$
    \text{penalty points} = (\text{error count} \times \text{penalty}_{\text{error}}) + (\text{warning count} \times \text{penalty}_{\text{warning}})
    $$

    $$
    \text{score} = \max\left(0, 100 \times \left(1 - \frac{\text{penalty points}}{\text{penalty}_{\text{error}} \times \text{total models}}\right)\right)
    $$

2. **Project-Level Checks** (e.g. `layer_integrity`, `dependency_graph`):

    $$
    \text{score} = \max\left(0, 100 - (\text{error count} \times \text{penalty}_{\text{proj\_error}} + \text{warning count} \times \text{penalty}_{\text{proj\_warn}})\right)
    $$

3. **Overall Health Score**:

    The weighted average across all active checks:

    $$
    \text{Overall Score} = \frac{\sum (\text{score}_i \times \text{weight}_i)}{\sum \text{weight}_i}
    $$

---

## 4. Custom Plugins & Extensions

tff provides an extensible plugin architecture that enables teams to implement proprietary fitness rules, custom architectural DAG checks, and third-party pipeline adapters without modifying `tff-core`.

> [!TIP]
> For a complete, step-by-step authoring guide with AST traversal, DAG collector functions, and custom adapter scaffolding, see the dedicated [Extending tff Guide](extending_tff.md).

### Overview

Plugins can be registered through two mechanisms:

1. **Python Package Entry Points**: Distributed Python packages exposing `tff.rules` and `tff.adapters` entry points are discovered automatically when installed in your Python environment.
2. **Configuration File Plugins**: Local Python scripts or installed modules declared under the `plugins:` list in `fitness_functions.yaml`.

```yaml
# fitness_functions.yaml
plugins:
  - rules/my_custom_rules.py
  - my_company_tff_plugin

rules:
  company_naming_convention:
    enabled: true
    severity: error
    prefix: "corp_"
```

### Authoring Custom Rules

To define a custom model-level rule, inherit from `tff.core.rules.base.Rule` and implement `check_model`:

```python
# rules/my_custom_rules.py
from tff.core.model import ModelRepresentation
from tff.core.rules.base import Rule, RuleViolation

class CompanyNamingRule(Rule):
    """Enforce that production models follow internal company naming standards."""
    name = "company_naming_convention"
    category = "Internal Standards"
    default_severity = "error"

    def check_model(self, model: ModelRepresentation) -> RuleViolation | None:
        cfg = self.get_rule_config() or {}
        prefix = cfg.get("prefix", "corp_") if isinstance(cfg, dict) else getattr(cfg, "prefix", "corp_")

        if not model.name.startswith(prefix):
            return self.violation(f"Model '{model.name}' must start with required prefix '{prefix}'.")
        return None
```

tff automatically discovers and registers any `Rule` subclasses found within files or modules listed in `plugins:`. Custom configuration options can be retrieved dynamically via `self.get_rule_config()`.

#### Module Registration Hooks (Optional)

If you prefer explicit control, you can define a `register` or `register_rules` hook function in your plugin module:

```python
from tff.core.registry import CheckDefinition, CheckRegistry

def register(registry: CheckRegistry) -> list[CheckDefinition]:
    return [
        CheckDefinition(
            id="custom_dag_check",
            label="Custom DAG Validation",
            category="Custom",
            scope="dag",
            collector_module="my_plugin.collector",
            collector_func_name="run_dag_check",
        )
    ]
```

### Authoring Custom Pipeline Adapters

Third-party adapters allow tff to analyze non-standard data pipelines or internal orchestration frameworks. Subclass `tff.core.adapter.PipelineAdapter`:

```python
from pathlib import Path
from tff.core.adapter import PipelineAdapter, register_adapter
from tff.core.model import ModelRepresentation

class MyCustomEngineAdapter(PipelineAdapter):
    @property
    def provider_name(self) -> str:
        return "custom_engine"

    def is_applicable(self, project_root: Path) -> bool:
        """Return True if project_root contains this engine's project definition."""
        return (project_root / "custom_pipeline.yml").is_file()

    def load_models(self, project_root: Path, dialect=None, manifest_path=None) -> dict[str, ModelRepresentation]:
        # Parse and return ModelRepresentation mapping
        return {}

    def run_checks(self, project_root: Path, config, checks=None, dialect=None, manifest_path=None, models=None):
        # Run checks or delegate to CheckRegistry
        return [], 0, []
```

To register the adapter, either:

- Expose it in a plugin file/module (auto-discovered),
- Define `register_adapters()` in your plugin module, or
- Call `register_adapter("custom_engine", MyCustomEngineAdapter)`.

### Registering via Python Package Entry Points

For installable libraries (e.g. distributed via PyPI or internal wheels), configure entry points in `pyproject.toml`:

```toml
[project.entry-points."tff.rules"]
company_naming = "my_package.rules:CompanyNamingRule"
custom_checks = "my_package.rules:register"

[project.entry-points."tff.adapters"]
custom_engine = "my_package.adapter:MyCustomEngineAdapter"
```

Once installed, tff discovers and registers these rules and adapters automatically without requiring explicit `plugins:` configuration in `fitness_functions.yaml`.

### Inspecting Plugins and Adapters

You can inspect registered plugins and adapters using the `tff info` command:

```bash
tff info
```

---

## 5. Diagnostic Findings & Error Isolation (`rule_execution_error`)

tff provides **per-model error isolation** during rule and check evaluation. When evaluating hundreds or thousands of models across large dbt, SQLMesh, Dataform, or Bruin projects, individual models may occasionally fail during evaluation due to dialect-specific SQL syntax, AST parsing failures, unhandled exceptions in custom rule plugins, or corrupted project metadata.

Rather than aborting the entire evaluation run and discarding findings for all other models, tff isolates runtime failures to the specific model or check, allowing the rest of the project to complete evaluation.

### Diagnostic Finding Specification

| Attribute | Value |
| :--- | :--- |
| **Check ID** | `rule_execution_error` |
| **Finding Label** | `Rule execution error` |
| **Category** | `Execution Errors` |
| **Default Severity** | `error` |
| **Scope** | `model` (when a model rule fails) or `project` (when a DAG/project-level check fails) |
| **Configurable via YAML?** | **No** (diagnostic finding, not a configurable quality rule) |

### Quality Violations vs. Execution Errors

It is important to distinguish `rule_execution_error` from standard architectural and linter violations:

* **Fitness Function Violations** (e.g. `layer_integrity`, `ban_select_star`, `mart_naming`): The model was successfully parsed and evaluated, but its architecture or SQL style violated a configured governance rule.
* **Execution Errors** (`rule_execution_error`): The rule could not be evaluated because an unexpected exception occurred during model inspection, AST parsing, or rule execution.

Because `rule_execution_error` indicates an execution failure rather than a style preference, it **cannot be disabled** via `fitness_functions.yaml`.

### Common Causes & Triggers

1. **SQL Dialect Syntax Incompatibilities**:
    * A model query uses database-specific syntax or procedural SQL constructs not yet supported by the configured SQLGlot dialect.
2. **AST Parsing Failures**:
    * Syntax errors or dialect mismatches when generating the abstract syntax tree for a model query.
3. **Custom Plugin Exceptions**:
    * An unhandled exception (e.g. `AttributeError`, `KeyError`, `IndexError`) raised within a custom rule plugin or custom adapter.
4. **Missing or Corrupted Model Attributes**:
    * Malformed manifest data or missing files that prevent standard model representation instantiation.

### Surfacing in CLI and CI/CD Pipelines

* **CLI Audit Ledger**: Surfaced in the terminal output with `ERR` status tag, `rule_execution_error` rule identifier, `[Execution Errors]` category, and the underlying error message:
  ```text
  STATUS  LOCATION                                 RULE                  COUPLING
  ─────────────────────────────────────────────────────────────────────────────────────────────
  ERR     models/marts/orders.sql                  rule_execution_error  [Execution Errors]
          ! Rule 'ban_select_star' failed to evaluate: Syntax error near 'QUALIFY' at line 14
  ```
* **CI Exit Codes**: Since `rule_execution_error` is emitted with severity `error`, commands like `tff lint` and `tff check` exit with code `1` by default (`--fail-level error`), preventing broken or un-evaluated models from passing CI gates unnoticed.
* **SARIF Reports (`--format sarif`)**: Exported as an error-level result under `ruleId: "rule_execution_error"` with file path and line location for GitHub Code Scanning and security alerts.
* **GitHub Actions Workflow Annotations**: In CI or when `--github-annotations` is enabled, emits `::error` annotations on the exact model file in pull requests.
* **JUnit XML (`--junit-xml`)**: Recorded as a failed test case in standard test reports for GitLab CI, Azure DevOps, and Bitbucket.
* **Health Scoring (`tff health`)**:
    * Grouped under the `Execution Errors` category in diagnostic breakdowns.
    * Because `rule_execution_error` is an execution diagnostic rather than a configurable quality metric, its category score is reported as `None` and does not deduct penalty points from the overall architectural health score percentage (which measures fitness function conformance).

### Troubleshooting & Remediation

When encountering `rule_execution_error`:

1. **Inspect Full Stack Traces with `--debug`**:
   Run the command with the `--debug` flag or set `export TFF_DEBUG=1` to print the full Python exception traceback and diagnostic context:
   ```bash
   tff lint --debug
   ```
2. **Verify Dialect Configuration**:
   Ensure the project or command specifies the correct SQL dialect (e.g. `--dialect snowflake` or `--dialect duckdb`).
3. **Debug Custom Rule Plugins**:
   If the failure occurs inside a custom plugin rule, inspect the exception trace to identify unhandled AST node types or missing model attributes.


