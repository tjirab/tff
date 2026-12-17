# CLI Reference & Usage Guide

Transformation Fitness Functions (**tff**) provides a unified, zero-config command-line interface (`tff`) to run architectural fitness functions, compute project health scores, generate documentation dashboards, and integrate with CI/CD quality gates.

---

## 1. Command Overview

The CLI provides the following subcommands:

| Subcommand | Description | Primary Use Case |
| :--- | :--- | :--- |
| [`tff lint`](#3-tff-lint) (alias: [`tff check`](#3-tff-lint)) | Evaluates fitness checks and reports violations | Local pre-commit checks, CI lint steps, autofixing |
| [`tff health`](#4-tff-health) | Calculates overall health score (0–100) and penalties | Quality thresholds, domain health breakdowns |
| [`tff action`](#5-tff-action) | Runs the official GitHub Action pipeline locally or in CI | Base branch diff scoring, PR comments, annotations |
| [`tff docs`](#6-tff-docs) | Generates interactive HTML report with lineage graphs | Architectural dashboards, team documentation |
| [`tff init`](#7-tff-init) | Scaffolds an annotated starter `fitness_functions.yaml` | Onboarding new projects to custom fitness rules |
| [`tff stats`](#8-tff-stats) | Displays historical execution trends and metric logs | Tracking architectural drift over time |
| [`tff info`](#9-tff-info) | Prints diagnostic info about environment and adapters | Debugging engine discovery, site-packages, config |
| [`tff help`](#10-tff-help) | Displays help and usage information for commands | Exploring command arguments and syntax |
| [`tff explain`](#11-tff-explain-tff-rules) | Displays in-terminal rule docs, rationale, and remediation | Understanding rules, learning how to fix violations |
| [`tff rules`](#11-tff-explain-tff-rules) | Lists all available fitness checks and descriptions | Exploring rule catalog and default severities |
| [`tff lsp`](#15-tff-lsp-vs-code-integration) | Runs the stdio JSON-RPC Language Server | Live IDE diagnostics in VS Code, Neovim, Helix, Zed |

---

## 2. Global Conventions & Defaults

* **Zero-Config Fallback**: If no `fitness_functions.yaml` is present, tff automatically infers standard architectural layer conventions (`staging` &rarr; `intermediate` &rarr; `core` &rarr; `marts`) and runs all baseline rules.
* **Auto-Discovery**: tff automatically detects the project engine (`dbt`, `SQLMesh`, `Dataform`, or `Bruin`) by inspecting configuration files (with content verification to eliminate false positives on generic `config.py` or `config.yaml`), falling back to `models/` / `assets/` syntax inspection, or respecting declarative `provider:` in `fitness_functions.yaml`.
* **Parallel Execution**: AST parsing, duplicate CTE fingerprinting, and model rule checks execute across a worker pool in parallel (`--workers`, `TFF_WORKERS`, or `workers:` in config). Worker tasks are dynamically batched to minimize `ThreadPoolExecutor` scheduling overhead (configurable via `TFF_CHUNK_SIZE`).
* **Persistent AST Caching**: Precomputed ASTs are persistently cached under `.tff_cache/ast` keyed by SQLGlot version, SQL dialect, and SQL SHA-256 hash for sub-second repeat runs. Disable with `--no-cache` or clear with `--clear-cache`.
* **Local Run Logging**: Executions of `tff lint` and `tff health` automatically save run metrics to `.tff_logs/` in JSON format (retained for 60 days). Disable anytime with `--no-log` or `export TFF_NO_LOG=1`.
* **Debug Logging**: Inspect internal operations and troubleshoot pipeline detection, AST caching, and check execution by passing `--debug` (e.g. `tff --debug lint` or `tff lint --debug`) or setting `export TFF_DEBUG=1`.
* **Exit Codes**:
    * `0`: Success (all checks passed, health score at or above threshold).
    * `1`: Quality failure (violations found at or above fail-level, or health score below threshold) or runtime error.
    * `2`: CLI usage or argument parsing error.
    * `130`: Execution aborted by user (`Ctrl+C` / `SIGINT`).

---

## 3. `tff lint`

Run architectural and SQL quality fitness checks against project models (`tff check` is supported as a first-class alias).

```bash
tff lint [options]
# or
tff check [options]
```

### Options Reference Table

| Option | Type / Choices | Default | Description |
| :--- | :--- | :--- | :--- |
| `--project PATH`, `-p PATH` | Directory Path | `.` (current dir) | Project root directory (can be specified multiple times for multi-repo projects). |
| `--config PATH` | File Path | `fitness_functions.yaml` | Path to fitness functions config (relative to project root). |
| `--provider` | `auto`, `dbt`, `sqlmesh`, `dataform`, `bruin` | `auto` | Pipeline engine provider (auto-detected if omitted). |
| `--checks CHECKS` | Comma-separated string | (all enabled) | Specific checks to run (e.g. `layer_integrity,ban_select_star`). |
| `--fail-level` | `error`, `warning` | `error` | Exit with code `1` if findings at or above this severity exist. |
| `--group-by` | `model`, `connascence` | `model` | How to group violations in the console report. |
| `--dialect DIALECT` | String | (auto-inferred) | SQL dialect of models (e.g. `duckdb`, `snowflake`, `bigquery`). |
| `--manifest PATH` | File Path | (auto-discovered) | Path to precompiled manifest (dbt `manifest.json`, Dataform `compilation_result.json`, or Bruin `bruin internal parse-pipeline` JSON). |
| `--fix` | Flag | `false` | Automatically fix safe violations (synchronizes SQLMesh, Dataform, and Bruin model/asset name declarations with source file stems). |
| `--format` | `text`, `json`, `sarif`, `github` | `text` | Output format to stdout. |
| `--json` | Flag | `false` | Shorthand for `--format json`. |
| `--github-annotations` | Flag | (auto if CI) | Emit GitHub Actions workflow commands (`::error` / `::warning`) to stderr. |
| `--annotations-level` | `all`, `errors-only` | `all` | Filter emitted GitHub Actions annotations by severity (`errors-only` suppresses warning annotations). |
| `--max-annotations-per-file` | Positive Integer | (unlimited) | Maximum number of GitHub Actions annotations to emit per file. |
| `--junit-xml PATH` | File Path | (none) | Write JUnit XML test report for CI results tabs (GitLab, Azure DevOps, Bitbucket). |
| `--workers NUM` | Integer | (auto / CPU count) | Number of worker processes for parallel model loading, AST parsing, and CTE analysis (or set `TFF_WORKERS`). Task chunk size for rule evaluation can be tuned via `--chunk-size` or `TFF_CHUNK_SIZE`. |
| `--chunk-size NUM` | Integer | (dynamic / `TFF_CHUNK_SIZE`) | Chunk size of models per thread worker during parallel rule execution. |
| `--staged` | Flag | `false` | Only evaluate models/files currently staged in git. |
| `--since REF`, `--diff REF` | Git Ref String | (none) | Only evaluate models/files modified relative to git ref (e.g. `origin/main`, `HEAD~1`). |
| `--no-cache` | Flag | `false` | Disable disk-based AST caching in `.tff_cache/`. |
| `--clear-cache` | Flag | `false` | Clear the persistent `.tff_cache/` directory before running. |
| `--no-log` | Flag | `false` | Disable writing execution logs to `.tff_logs/lint/`. |
| `--safe-mode`, `--no-plugins` | Flag | `false` | Block local Python `plugins`, SQLMesh `linter/*.py` / `config.py`, target `.venv` injection, and CLI subprocesses (or set `TFF_SAFE_MODE=1`). |
| `--no-safe-mode` | Flag | `false` | Explicitly allow local Python plugins and subprocesses (overrides `TFF_SAFE_MODE`). |
| `--debug` | Flag | `false` | Enable verbose debug logging output to stderr. |

### Examples

```bash
# Standard linting run (zero-config out of the box)
tff lint
# or
tff check

# Check only models currently staged in git (fast pre-commit checks)
tff check --staged

# Check only models changed relative to main branch
tff check --since origin/main

# Run specific rules only
tff lint --checks layer_integrity,ban_select_star

# Auto-fix fixable violations
tff lint --fix

# Export SARIF for GitHub Code Scanning
tff lint --format sarif > results.sarif

# Export JUnit XML for GitLab CI or Azure DevOps
tff lint --junit-xml reports/junit.xml

# Emit error-only GitHub Actions annotations, capped at 3 per file
tff lint --github-annotations --annotations-level errors-only --max-annotations-per-file 3
```

---

## 4. `tff health`

Compute project health scores (0.0 to 100.0) based on weighted connascence categories and violation penalties.

```bash
tff health [options]
```

### Options Reference Table

| Option | Type / Choices | Default | Description |
| :--- | :--- | :--- | :--- |
| `--project PATH`, `-p PATH` | Directory Path | `.` (current dir) | Project root directory (can be specified multiple times for multi-repo projects). |
| `--config PATH` | File Path | `fitness_functions.yaml` | Path to fitness functions config (relative to project root). |
| `--provider` | `auto`, `dbt`, `sqlmesh`, `dataform`, `bruin` | `auto` | Pipeline engine provider. |
| `--fail-under SCORE` | Float (`0.0` - `100.0`) | `0.0` | Exit with code `1` if overall health score is below this threshold. |
| `--scope PREFIX [...]`| String (one or more) | (entire project) | Restrict evaluation to models starting with given path prefixes. |
| `--group-by` | `connascence`, `domain` | `connascence` | Group breakdown by connascence category or domain folder. |
| `--dialect DIALECT` | String | (auto-inferred) | SQL dialect of models. |
| `--manifest PATH` | File Path | (auto-discovered) | Path to precompiled manifest. |
| `--workers NUM` | Integer | (auto / CPU count) | Number of worker processes for parallel model loading and AST parsing. |
| `--chunk-size NUM` | Integer | (dynamic / `TFF_CHUNK_SIZE`) | Chunk size of models per thread worker during parallel rule execution. |
| `--staged` | Flag | `false` | Only evaluate models/files currently staged in git. |
| `--since REF`, `--diff REF` | Git Ref String | (none) | Only evaluate models/files modified relative to git ref (e.g. `origin/main`, `HEAD~1`). |
| `--no-cache` | Flag | `false` | Disable disk-based AST caching in `.tff_cache/`. |
| `--clear-cache` | Flag | `false` | Clear the persistent `.tff_cache/` directory before running. |
| `--json` | Flag | `false` | Output results in JSON format to stdout. |
| `--no-log` | Flag | `false` | Disable writing execution logs to `.tff_logs/health/`. |
| `--debug` | Flag | `false` | Enable verbose debug logging output to stderr. |

### Examples

```bash
# Display overall health score and category breakdown
tff health

# Compute health score for models staged in git
tff health --staged

# Compute health score for models modified relative to main branch
tff health --since origin/main

# Require an 80% health score to pass CI
tff health --fail-under 80

# Restrict health scoring to marketing domain models
tff health --scope models/marts/marketing

# Group breakdown by domain instead of connascence
tff health --group-by domain
```

---

## 5. `tff action`

Run the complete GitHub Action pipeline locally or inside automated container workflows.

```bash
tff action [options]
```

### Options Reference Table

| Option | Type / Choices | Default | Description |
| :--- | :--- | :--- | :--- |
| `--project PATH`, `-p PATH` | Directory Path | `.` | Project root directory (can be specified multiple times for multi-repo projects). |
| `--provider` | `auto`, `dbt`, `sqlmesh`, `dataform`, `bruin` | `auto` | Pipeline engine provider. |
| `--fail-under SCORE` | Float (`0.0` - `100.0`) | `0.0` | Minimum overall health score required to pass. |
| `--fail-level` | `error`, `warning` | `error` | Failure severity level triggering exit code `1`. |
| `--only-changed` | Flag | `false` | Only gate and report violations for models/files modified in this PR. |
| `--delta-only`, `--delta` | Flag | `false` | Delta mode: only gate, annotate, and report violations newly introduced vs base branch/manifest. |
| `--comment-pr {true,false}` | String | `false` | Create or update idempotent PR summary comment on GitHub. |
| `--github-token TOKEN` | String | `$GITHUB_TOKEN` | GitHub API token for PR comments. |
| `--base-ref REF` | String | (auto-detected) | Base branch reference to compare health score against (e.g. `main`). |
| `--base-manifest PATH` | File Path | (none) | Path to precompiled baseline manifest for base branch comparison (e.g. dbt Cloud production manifest). |
| `--manifest PATH` | File Path | (none) | Path to precompiled manifest (dbt `manifest.json`, Dataform `compilation_result.json`, or Bruin `bruin internal parse-pipeline` JSON). |
| `--diff-against-base` / `--no-diff-against-base` | Flag | `true` | Compute health score diff vs target branch in temporary worktree. |
| `--annotations` / `--no-annotations` | Flag | `true` | Emit GitHub Actions workflow command annotations. |
| `--annotations-level` | `all`, `errors-only` | `all` | Filter emitted GitHub Actions annotations by severity. |
| `--max-annotations-per-file` | Positive Integer | (unlimited) | Maximum number of GitHub Actions annotations to emit per file. |
| `--compact-ledger` / `--no-compact-ledger` | Flag | `true` | Group PR comment ledger rows by model and rule (`(N×)` summary rows) or render every row ungrouped. |
| `--pr-number NUM` | Integer | (auto-detected) | Pull request number (auto-inferred from `$GITHUB_EVENT_PATH`). |
| `--repo OWNER/REPO` | String | (auto-detected) | GitHub repository full name (auto-inferred from `$GITHUB_REPOSITORY`). |
| `--workers NUM` | Integer | (auto / CPU count) | Number of worker processes for parallel model loading and AST parsing. |
| `--chunk-size NUM` | Integer | (dynamic / `TFF_CHUNK_SIZE`) | Chunk size of models per thread worker during parallel rule execution. |
| `--json` | Flag | `false` | Output final results as JSON to stdout. |
| `--debug` | Flag | `false` | Enable verbose debug logging output to stderr. |

### Examples

```bash
# Test action execution locally against main branch
tff action --base-ref main --fail-under 80

# Only gate modified files in the current branch
tff action --base-ref main --only-changed --fail-under 85

# Multi-project workspace execution
tff action -p packages/proj1 -p packages/proj2 --base-ref main

# Delta mode: gate only newly introduced violations vs main with error-only annotations (max 3 per file)
tff action --base-ref main --delta-only --annotations-level errors-only --max-annotations-per-file 3

# Post PR summary comment with ungrouped violation rows
tff action --base-ref main --comment-pr true --no-compact-ledger
```

---

## 6. `tff docs`

Generate an interactive, standalone HTML health dashboard and documentation report.

```bash
tff docs [options]
```

### Options Reference Table

| Option | Type / Choices | Default | Description |
| :--- | :--- | :--- | :--- |
| `--project PATH`, `-p PATH` | Directory Path | `.` (current dir) | Project root directory (can be specified multiple times for multi-repo projects). |
| `--output PATH`, `-o` | File Path | `tff_report.html` | Destination path for generated HTML file. |
| `--config PATH` | File Path | `fitness_functions.yaml` | Path to fitness functions config. |
| `--provider` | `auto`, `dbt`, `sqlmesh`, `dataform`, `bruin` | `auto` | Pipeline engine provider. |
| `--dialect DIALECT` | String | (auto-inferred) | SQL dialect of models. |
| `--manifest PATH` | File Path | (auto-discovered) | Path to precompiled manifest. |
| `--workers NUM` | Integer | (auto / CPU count) | Number of worker processes for parallel model loading and AST parsing. |
| `--chunk-size NUM` | Integer | (dynamic / `TFF_CHUNK_SIZE`) | Chunk size of models per thread worker during parallel rule execution. |
| `--no-log` | Flag | `false` | Disable writing execution logs. |
| `--offline`, `--standalone` | Flag | `false` | Generate self-contained HTML report with inlined vendor assets (no external CDN requests) for air-gapped/offline environments. |
| `--assets-dir PATH` | Directory Path | (bundled templates) | Directory containing custom vendor assets to inline for offline mode. |
| `--debug` | Flag | `false` | Enable verbose debug logging output to stderr. |

### Examples

```bash
# Generate dashboard at ./tff_report.html
tff docs

# Custom output destination (e.g. for GitHub Pages / static hosting)
tff docs --output public/index.html
```

---

## 7. `tff init`

Scaffold a fully commented `fitness_functions.yaml` configuration file in the project directory.

```bash
tff init [options]
```

### Options Reference Table

| Option | Type / Choices | Default | Description |
| :--- | :--- | :--- | :--- |
| `--project PATH` | Directory Path | `.` | Project root directory. |
| `--preset NAME` | `default`, `dbt-standard`, `medallion`, `kimball`, `domain-driven` | `default` | Layer hierarchy preset to scaffold. |
| `--detect` | Flag | `false` | Auto-detect the closest layer preset from model directories and naming prefixes. |
| `--force`, `-f` | Flag | `false` | Overwrite existing `fitness_functions.yaml` if one already exists. |
| `--debug` | Flag | `false` | Enable verbose debug logging output to stderr. |

### Examples

```bash
# Scaffold initial configuration
tff init

# Scaffold using a medallion (bronze -> silver -> gold) preset
tff init --preset medallion

# Auto-detect the closest convention preset from your repository layout
tff init --detect

# Overwrite existing configuration
tff init --force
```

---

## 8. `tff stats`

Inspect execution history, health score trends, and violation frequency from local `.tff_logs/`.

```bash
tff stats [options]
```

### Options Reference Table

| Option | Type / Choices | Default | Description |
| :--- | :--- | :--- | :--- |
| `--project PATH`, `-p PATH` | Directory Path | `.` (current dir) | Project root directory (can be specified multiple times for multi-repo projects). |
| `--days DAYS` | Integer | `7` | Number of days of historical execution logs to analyze. |
| `--json` | Flag | `false` | Output stats summary as JSON to stdout. |
| `--debug` | Flag | `false` | Enable verbose debug logging output to stderr. |

### Examples

```bash
# View summary of last 7 days of runs
tff stats

# View last 30 days
tff stats --days 30

# Machine-readable output for telemetry
tff stats --days 30 --json
```

---

## 9. `tff info`

Print diagnostic information about the project environment, active configuration, adapter versions, and discovered model files.

```bash
tff info [options]
```

### Options Reference Table

| Option | Type / Choices | Default | Description |
| :--- | :--- | :--- | :--- |
| `--project PATH`, `-p PATH` | Directory Path | `.` (current dir) | Project root directory (can be specified multiple times for multi-repo projects). |
| `--config PATH` | File Path | `fitness_functions.yaml` | Path to fitness functions config. |
| `--provider` | `auto`, `dbt`, `sqlmesh`, `dataform`, `bruin` | `auto` | Pipeline engine provider. |
| `--all-adapters`, `--all` | Flag | `false` | Display compatibility and version info for all supported adapters. |
| `--json` | Flag | `false` | Output configuration and environment information in JSON format to stdout. |
| `--debug` | Flag | `false` | Enable verbose debug logging output to stderr. |

### Examples

```bash
# View active environment and project diagnostics
tff info

# View all supported adapters and compatibility
tff info --all-adapters
```

---

## 10. `tff help`

Display detailed help for any subcommand:

```bash
tff help [subcommand]
# or
tff [subcommand] --help
```

---

## 11. `tff explain` & `tff rules`

Display in-terminal rule documentation, coupling rationale, and actionable remediation instructions for any fitness check or connascence category without leaving your terminal:

```bash
tff explain [rule_or_category] [options]
# or list all available rules
tff rules
```

### Options Reference Table

| Option | Type / Choices | Default | Description |
| :--- | :--- | :--- | :--- |
| `rule` | String (optional) | (none) | Check ID, alias, or category abbreviation (e.g. `duplicate_ctes`, `ban_select_star`, `CoA`, `CoV`, `CoN`). |
| `--all` | Flag | `false` | Display tabular catalog of all available checks and linter rules. |
| `--json` | Flag | `false` | Output rule documentation or catalog in JSON format to stdout. |
| `--debug` | Flag | `false` | Enable verbose debug logging output to stderr. |

### Examples

```bash
# Explain a specific rule with rationale, remediation, and YAML configuration
tff explain duplicate_ctes

# Explain by category abbreviation (CoA -> Connascence of Algorithm)
tff explain CoA

# List all available checks and descriptions
tff rules
# or
tff explain --all

# Machine-readable rule metadata for IDE integrations or CI bots
tff explain duplicate_ctes --json
```

### Model Complexity & Decision Points Inspection

When troubleshooting SQL complexity threshold violations (such as cyclomatic decision points, CTE counts, JOINs, or nested subqueries), inspect exact decision points and source line locations for any model or SQL file:

```bash
# Explain SQL complexity for a specific model
tff explain sqlcomplexity --model stg_orders

# Shorthand model inspection syntax
tff explain stg_orders
tff check explain sqlcomplexity for stg_orders

# Inspect a standalone SQL file directly
tff explain sqlcomplexity --model path/to/model.sql

# Output complexity metrics and decision points as JSON
tff explain sqlcomplexity --model stg_orders --json
```

| Option | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `--model`, `-m` | String | (none) | Model name or SQL file path to inspect for decision points and complexity metrics. |
| `--project`, `-p` | Path | `.` | Root directory of the dbt, SQLMesh, Dataform, or Bruin project. |
| `--config`, `-c` | Path | (none) | Path to fitness functions config file (`tff.yaml`). |
| `--dialect` | String | `duckdb` | SQL dialect for parsing (e.g. `duckdb`, `snowflake`, `bigquery`, `postgres`). |

The decision points breakdown classifies each cyclomatic point by its kind:

* `CASE (simple)`: A simple categorical value-mapping `CASE` statement (counts as 1 decision point regardless of branch count).
* `WHEN`: An individual branching condition in a searched `CASE` expression.
* `IF`: A standalone `IF(...)` conditional function.
* `WHERE AND` / `WHERE OR`: Boolean compound filter operators inside a `WHERE` clause.


---

## 12. Output Formats & Integrations

tff supports multiple structured output formats for seamless CI/CD and tool integration:

| Format | CLI Option | Primary Target | Description |
| :--- | :--- | :--- | :--- |
| **Terminal Text** | (default) | Local developers, CI terminal | Architectural audit ledger, status badges (`ERR`/`WRN`), coupling tags, clickable OSC-8 file coordinates/docs hyperlinks, and prioritized remediation actions. |
| **JSON** | `--format json` or `--json` | `jq`, custom telemetry, scripts | Pure JSON output of findings, health scores, and metrics. |
| **SARIF v2.1.0** | `--format sarif` | GitHub Code Scanning | OASIS standard format for GitHub Security Alerts and PR file annotations. |
| **GitHub Annotations**| `--format github` or `--github-annotations` | GitHub Actions Runners | Emits `::error` and `::warning` workflow commands to annotate changed lines in PRs. |
| **JUnit XML** | `--junit-xml PATH` | GitLab CI, Azure DevOps, Bitbucket | Standard XML test report rendered natively in CI pipeline test tabs. |

---

## 13. Error Diagnostics & Stream Discipline

tff provides human-readable diagnostic reporting to prevent raw stack traces during normal CLI usage while preserving stream integrity for automation:

### Diagnostic Blocks
When domain errors occur (e.g. invalid configuration syntax, missing manifest files, or model resolution errors), tff outputs a structured 3-part diagnostic block strictly to `stderr`:

1. **Error Summary**: What went wrong (`✖ Error: ...`).
2. **Context Metadata**: Bulleted contextual metadata such as `• Model:`, `• Path:`, `• Rule:`, and `• Provider:`.
3. **Remediation Hint**: Actionable steps to resolve the issue (`• Hint: ...`).

### Stream Discipline
All error diagnostics, warnings, and progress indicators are routed exclusively to `stderr`. When using structured outputs (`--json` or `--format json`), `stdout` remains clean, valid JSON suitable for piping directly into `jq` or downstream tools.

### Debug Mode & Unexpected Errors
* **Normal Mode**: Unexpected runtime crashes display a polite summary with a link to the issue tracker and instructions on enabling debug mode.
* **Debug Mode**: Passing `--debug` (e.g. `tff --debug lint` or `tff lint --debug`) or setting `export TFF_DEBUG=1` reveals full Rich-formatted stack traces for in-depth troubleshooting.

### Per-Model Error Isolation & `rule_execution_error`
When evaluating rules across large repositories, individual models may encounter unhandled execution errors (for example, syntax errors in unparseable SQL, AST parsing exceptions, or bugs inside custom plugin rules). Rather than terminating the entire linting run and losing visibility into the rest of the project, tff isolates failures to the affected model:

1. **Diagnostic Finding Representation**:
    * The failure is recorded as an isolated diagnostic finding with check ID `rule_execution_error` and severity `error`.
    * **Distinction from Quality Violations**: A `rule_execution_error` does not represent a failure to comply with architectural fitness functions (such as naming conventions or layer boundaries). It indicates that the rule or check could not be evaluated for that model.
2. **Surfacing in CLI Summary & Ledger**:
    * Appears in the architectural audit ledger with status `ERR`, check `rule_execution_error`, category `[Execution Errors]`, and the underlying exception message:
      ```text
      STATUS  LOCATION                                 RULE                  COUPLING
      ─────────────────────────────────────────────────────────────────────────────────────────────
      ERR     models/marts/orders.sql                  rule_execution_error  [Execution Errors]
              ! Rule 'ban_select_star' failed to evaluate: Syntax error near 'QUALIFY' at line 14
      ```
    * Appears in the summary table with the count of models encountering execution failures.
3. **CI Pipelines & Exit Codes**:
    * Because `rule_execution_error` carries severity `error`, commands such as `tff lint` and `tff check` exit with a non-zero code (`1`) by default (`--fail-level error`).
    * This ensures broken or un-evaluated models block CI merges rather than silently succeeding.
4. **Structured CI Reports**:
    * **SARIF (`--format sarif`)**: Recorded under rule ID `rule_execution_error` with `level: "error"` and the model's file location, creating actionable GitHub Code Scanning alerts.
    * **GitHub Actions Annotations (`--format github` or `--github-annotations`)**: Emits `::error file=...::Rule '...' failed to evaluate: ...` annotations directly on the model in PR diffs.
    * **JUnit XML (`--junit-xml`)**: Surfaces as a failed test case in standard CI test tabs.
5. **Impact on Health Scores (`tff health`)**:
    * Grouped under the `Execution Errors` category in diagnostic breakdowns.
    * Because `rule_execution_error` represents an evaluation/infrastructure failure rather than a configured quality metric, its category score is not factored into or penalized against the architectural health score percentage (which measures fitness function conformance).
6. **Troubleshooting**:
    * Run with `--debug` or set `export TFF_DEBUG=1` to view the complete Python traceback and internal error context:
      ```bash
      tff lint --debug
      ```

---

## 14. Environment Variables

tff supports environment variables for configuring runtime concurrency, batch chunk sizes, AST caching, logging, and debugging across local and CI environments:

| Environment Variable | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `TFF_WORKERS` / `TFF_MAX_WORKERS` | Integer | (auto / CPU count) | Number of worker processes / threads for parallel model loading, AST parsing, and rule evaluation. |
| `TFF_CHUNK_SIZE` | Integer | (dynamic formula) | Task chunk size for batching models in parallel rule execution across `ThreadPoolExecutor`. |
| `TFF_NO_CACHE` / `TFF_DISABLE_CACHE` | Boolean (`1`, `true`) | `false` | Disables disk-based AST caching in `.tff_cache/`. |
| `TFF_CACHE_DIR` | Directory Path | `.tff_cache` | Custom directory path for AST cache files. |
| `TFF_NO_LOG` | Boolean (`1`, `true`) | `false` | Disables saving execution run logs to `.tff_logs/`. |
| `TFF_DEBUG` | Boolean (`1`, `true`) | `false` | Enables verbose debug logging and full stack traces. |

### Parallel Rule Batching (`TFF_CHUNK_SIZE`)

When evaluating model-level rules across large repositories (>1,000 models), creating individual tasks per model can introduce thread pool scheduling and synchronization overhead. `tff` batches eligible models into task chunks for concurrent execution across worker threads:

* **Dynamic Default Formula**:
  When `TFF_CHUNK_SIZE` is unset or invalid, the chunk size is calculated dynamically:
  ```python
  max(1, min(100, len(eligible_models) // (pool_size * 4)))
  ```
  This divides eligible models into approximately 4 task batches per worker thread to ensure even thread load balancing, bounded between a minimum of 1 and a maximum of 100 models per batch.

* **Tuning in CI or Local Environments**:
  You can configure `TFF_CHUNK_SIZE` in CI or local environments to tune throughput:
  ```bash
  # Tune batch size for high-volume repositories (>1,000 models)
  export TFF_CHUNK_SIZE=50
  tff lint
  ```
  To evaluate models individually without batching, set `TFF_CHUNK_SIZE=1`.

---

## 15. `tff lsp` & VS Code Integration

Starts a zero-dependency Language Server Protocol (LSP) server over stdio so editors highlight coupling, `SELECT *`, join type parity, and duplicate CTE findings with line/column spans as you edit or save SQL files.

```bash
tff lsp --stdio --project /path/to/your/project
```

* `--project`, `-p PATH`: Workspace root override (defaults to `rootUri`/`rootPath` sent in LSP `initialize`, or current working directory).
* `--safe-mode` / `--no-plugins`: Disables local Python plugins and compilation subprocesses inside the LSP session.
* `--stdio`: Standard input/output JSON-RPC transport (enabled by default).

### Installing the VS Code Extension

The thin VS Code client lives in [`editors/vscode/`](https://github.com/tjirab/tff/tree/main/editors/vscode) and can be built and installed locally as a `.vsix` package without a Marketplace account:

```bash
uv tool install "tff-core[dbt]"   # or pip install "tff-core[dbt]"
git clone https://github.com/tjirab/tff.git
cd tff/editors/vscode
npm install
npm run compile
npx --yes @vscode/vsce package
code --install-extension tff-vscode-0.1.0.vsix
```

Configure `tff.executablePath` in VS Code Settings if `tff` lives inside a project-specific virtualenv rather than your global `PATH`.


