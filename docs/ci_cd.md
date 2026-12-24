# CI/CD Integration & Official GitHub Action Guide

This guide covers integrating **Transformation Fitness Functions (tff)** into automated CI/CD pipelines, including the official **GitHub Action**, pre-commit hooks, and alternative CI systems (GitLab CI, Azure DevOps, Bitbucket, and SARIF code scanning).

---

## 1. Official GitHub Action (`tjirab/tff@v1`)

The official tff GitHub Action allows teams to enforce architectural fitness functions and project health scores directly on pull requests with zero manual virtualenv configuration.

> [!NOTE]
> **Versioning & Pinning**: `tjirab/tff@v1` is a **floating major tag** kept in sync with the latest `v1.x.y` release and automatically installs the matching bundled `tff-core` version. For immutable pinning, reference a specific release tag (e.g., `tjirab/tff@v1.1.0`) or commit SHA, or pass `version` to install a specific PyPI release of `tff-core`. Note that the legacy `v1.0.0` tag dates from the `0.13` era and does not support newer inputs such as `annotations: "errors-only"`, `delta-only`, or `base-manifest`—use `@v1` (or `@v1.1.0`+).

### Quick Start Workflow

Create `.github/workflows/tff.yml` in your repository:

```yaml
name: tff Architectural Fitness Functions

on:
  pull_request:
    branches: [ main ]

jobs:
  tff-check:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write  # Required for posting/updating PR summary comments
    steps:
      - name: Checkout Code
        uses: actions/checkout@v4
        with:
          fetch-depth: 0  # Required to compute health score diff vs base branch

      - name: Run tff Action
        uses: tjirab/tff@v1
        with:
          project: "."
          provider: "auto"
          fail-under: "80.0"
          fail-level: "error"
          comment-pr: "true"
```

---

### Action Configuration Reference

#### Inputs

| Input | Description | Default | Required |
| :--- | :--- | :--- | :--- |
| `project` | Path to project root directory (or newline-separated paths for multi-project runs) | `.` | No |
| `provider` | Pipeline engine (`auto`, `dbt`, `sqlmesh`, `dataform`, `bruin`) | `auto` | No |
| `fail-under` | Minimum overall health score required to pass (`0.0` - `100.0`) | `0.0` | No |
| `fail-level` | Severity level that triggers step failure (`error`, `warning`) | `error` | No |
| `only-changed` | Only gate and report violations for files/models modified in this PR | `false` | No |
| `comment-pr` | Post or update interactive PR summary comment with score and violations | `false` | No |
| `comment-tag` | Scoped PR comment marker tag for monorepos/matrix builds (e.g. `analytics-dbt`) | (derived from `project`) | No |
| `github-token` | GitHub token for creating/updating PR comments | `${{ github.token }}` | No |
| `config` | Path to `fitness_functions.yaml` (relative to project root) | `fitness_functions.yaml` | No |
| `checks` | Comma-separated list of specific checks to run | (all enabled) | No |
| `python-version` | Python version to set up in the runner | `3.12` | No |
| `version` | Specific PyPI version of `tff-core` to install (or `local`/git URL) | (bundled with action release) | No |
| `annotations` | Emit GitHub Actions workflow annotations (`true`, `false`, or `errors-only`) | `true` | No |
| `max-annotations-per-file` | Maximum number of GitHub Actions annotations to emit per file | (unlimited) | No |
| `diff-against-base` | Compute health score diff and violations diff vs target branch | `true` | No |
| `base-manifest` | Path to precompiled baseline manifest for base branch comparison in dbt Slim CI | (none) | No |
| `delta-only` | Delta mode: only gate, annotate, and report violations newly introduced vs base branch/manifest | `false` | No |
| `compact-ledger` | Group PR comment ledger rows by model and rule (`(N×)` summary rows) | `true` | No |
| `cache` | Enable caching of `.tff_cache` (AST cache) across GitHub Actions workflows | `true` | No |
| `safe-mode` | Block arbitrary local Python plugins, SQLMesh `linter/*.py`/`config.py`, and CLI subprocesses on untrusted PRs | `true` | No |

#### Outputs

| Output | Description | Example |
| :--- | :--- | :--- |
| `health-score` | Overall project fitness health score (`0.0` - `100.0`) | `94.5` |
| `violations-count` | Total number of violations found in evaluated scope | `3` |
| `errors-count` | Total number of errors found | `1` |
| `warnings-count` | Total number of warnings found | `2` |
| `passed` | Whether all checks passed according to thresholds (`true`/`false`) | `true` |
| `comment-id` | GitHub PR comment ID if a comment was created or updated | `18492048` |

---

### Gating Modes: Full Project vs. Modified Files Only

#### Mode 1: Full Project Gating (Default)
Evaluates the entire repository against your architectural rules. Ideal for greenfield repositories or projects with high baseline quality:

```yaml
- uses: tjirab/tff@v1
  with:
    fail-under: "85.0"
    fail-level: "error"
```

#### Mode 2: Modified Files Only (`only-changed: true`)

In large existing projects with legacy technical debt, teams often want **strict modified-files gating**:

* Developers are **only evaluated on and blocked by the models they touched** in their pull request.
* Pre-existing violations in untouched legacy models will not block PR merges.

```yaml
- uses: tjirab/tff@v1
  with:
    fail-under: "80.0"
    fail-level: "error"
    only-changed: "true"   # Evaluates and gates only models touched in this PR
    comment-pr: "true"
```

Under the hood:

1. tff determines modified model and config files (`.sql`, `.sqlx`, `.py`, `.r`, `.yml`/`.yaml`) using `git diff --name-only origin/${base_ref}...HEAD`.
2. Cross-model dependencies and schemas are still loaded to properly validate DAG boundaries (like layer integrity and schema contracts).
3. Violations, annotations, and pass/fail exit codes are filtered strictly to the modified files.
4. The PR comment explicitly displays:
   ```markdown
   > **Mode**: Gating `3` modified file(s) in PR · Minimum score: `80.0%` · Severity threshold: `error`
   > *4 pre-existing violation(s) in unmodified files were excluded due to `only-changed: true`.*
   ```

---

### Engine Compilation & Baseline Comparison (dbt, SQLMesh, Dataform, Bruin)

When running in CI/CD, different transformation engines handle metadata, DAG compilation, and base branch comparisons differently.

#### Engine Comparison Matrix

| Engine | Compilation Required? | How Feature Branch is Evaluated | How Base Branch (`main`) is Evaluated | Does `only-changed: true` require compiling `main`? |
| :--- | :--- | :--- | :--- | :--- |
| **SQLMesh** | No | Zero-dep YAML + SQLGlot static parser, or `Context` (`tff-core[sqlmesh]`) | Independent in-memory evaluation on temp worktree | No (`git diff` only) |
| **Dataform** | Optional | Precompiled manifest, CLI on-the-fly, or static `.sqlx` fallback | Static `.sqlx` AST parser or on-the-fly CLI compile | No (`git diff` only) |
| **Bruin** | Optional | Precompiled pipeline JSON, CLI on-the-fly, or static source parser | Static source parser (`.bruin.yml`, `pipeline.yml`, `assets/**/*`) or CLI | No (`git diff` only) |
| **dbt** | Yes (`dbt compile`) | Reads local `target/manifest.json` | Requires `manifest.json` (or gracefully skips baseline delta) | No (`git diff` only) |

#### 1. Crucial Distinction: Gating vs. Score Diffing

It is important to separate **changed-files gating** from **baseline score diffing**:

* **`only-changed: true` Gating**:
  Uses Git commit history (`git diff origin/${base_ref}...HEAD --name-only`) to find which models/files were touched in the PR, and filters the violations in the current project.
  **This does NOT require compiling `main` or having a manifest for `main`**. It works immediately out of the box for dbt, SQLMesh, Dataform, and Bruin alike.
* **Baseline Score Diffing (`diff-against-base: true`)**:
  Computes the health score delta (`+2.5% vs main` or `-1.0% vs main`) by checking out `origin/${base_ref}` in a detached temporary git worktree.

#### 2. SQLMesh: Zero-Compilation Native Evaluation

SQLMesh requires zero pre-compilation and supports two evaluation modes on both the feature branch and the temporary git worktree for `main`:

* **Zero-Dependency Declarative Mode** (default with bare `tff-core`): Parses declarative YAML config (`settings.yaml`/`config.yaml`/`sqlmesh.yaml`, including `model_defaults.dialect`, `ignore_patterns`, and `linter.{enabled,rules,warn_rules,ignored_rules}`) and `.sql` models via PyYAML and SQLGlot, with lightweight CTE, `SELECT *`, and upstream column type propagation for `join_type_parity` and `column_types`. Works safely with `safe-mode: "true"`.
* **Full SQLMesh Runtime** (`tff-core[sqlmesh]`): Instantiates an in-memory SQLMesh `Context` via `FitnessLoader` for Python configs, models, macros, materializations, signals, custom `linter/*.py` rules, and SQLMesh-native semantic rules (`ambiguousorinvalidcolumn`, `invalidselectstarexpansion`). Executing Python assets requires `safe-mode: "false"` on trusted repositories.
* **Zero Credentials & Instant Diffing**: No warehouse connection or database profile is required, and baseline comparison against `main` runs automatically in memory.

See [Zero-Dependency Declarative Mode & Limitations](sqlmesh.md#zero-dependency-declarative-mode-limitations) for details.

#### 3. Dataform: 3-Tier Resolution Strategy

tff resolves Dataform projects via a 3-tier fallback strategy:

1. **Tier 1 (Cached Manifest)**: If `compilation_result.json` exists, tff parses it.
2. **Tier 2 (On-the-Fly CLI Compilation)**: If `dataform` CLI or `npx @dataform/cli` is present on `PATH`, tff compiles `main` in memory.
3. **Tier 3 (Zero-Tooling Static Parser)**: If neither a manifest nor Node/Dataform CLI exists, tff uses its built-in `.sqlx` parser (`_load_from_sqlx_files`) to extract `config { ... }` blocks and dependencies directly from source files.

Both branches evaluate seamlessly without requiring a compiled artifact committed to Git.

#### 4. dbt: The `manifest.json` Challenge & CI Best Practices

dbt relies on Jinja macros, package dispatch (`dbt_utils`), and adapter configs that require `dbt compile` or `dbt parse` to generate `target/manifest.json`.

* **Feature Branch**: You must compile the current PR branch before running tff:
  ```yaml
  - name: Compile dbt
    run: dbt compile

  - name: Run tff Action
    uses: tjirab/tff@v1
    with:
      provider: "dbt"
      only-changed: "true"
  ```
* **Base Branch (`main`)**: Because `target/` is gitignored by default, checking out `origin/main` in a temporary worktree creates a clean directory with no `target/manifest.json`.
    * **Default Behavior**: tff catches the missing manifest in `main` gracefully, logs a notice, and skips the baseline score delta. **The workflow does not fail**—the PR is still fully gated on health thresholds and violations in touched files.
* **Enabling Baseline Score Diffing for dbt**:
    * **Pattern A: Slim CI Artifact Cache (Recommended)**: Download the latest production `manifest.json` from your CI cache or cloud storage (e.g. S3, GCS) and pass it via `base-manifest`:
      ```yaml
      - name: Download Production dbt Manifest
        run: aws s3 cp s3://my-bucket/artifacts/prod_manifest.json ./target-prod/manifest.json

      - name: Run tff with Production Baseline Manifest
        uses: tjirab/tff@v1
        with:
          provider: "dbt"
          comment-pr: "true"
          base-manifest: "./target-prod/manifest.json"
      ```
    * **Pattern B: Pre-compile `main` in Runner**: If warehouse credentials are available in the CI runner:
      ```yaml
      - name: Compile Base Branch
        run: |
          git checkout ${{ github.base_ref }}
          dbt compile --target-path target-base
          git checkout -
          dbt compile
      ```

#### 5. Bruin: 3-Tier Resolution Strategy

tff resolves Bruin projects via a 3-tier fallback strategy across both the feature branch and the temporary `main` baseline worktree:

1. **Tier 1 (Precompiled Pipeline JSON)**: If `--manifest` (or `--base-manifest`) is provided, tff loads JSON produced by `bruin internal parse-pipeline`.
2. **Tier 2 (On-the-Fly CLI Introspection)**: If `bruin` is available on `PATH` and neither `--safe-mode` (`TFF_SAFE_MODE=1`) nor `TFF_DISABLE_BRUIN_CLI_COMPILATION` is set, tff runs `bruin internal parse-pipeline` on the pipeline directory (falling back to Tier 3 static parsing otherwise).
3. **Tier 3 (Zero-Tooling Static Parser)**: If neither a manifest nor the `bruin` CLI is available, tff parses `.bruin.yml`, `pipeline.yml`/`pipeline.yaml`, `@bruin` blocks in `.sql`/`.py`/`.r` assets, and `*.asset.yml`/`*.asset.yaml` files directly from source.

Both branches evaluate automatically out of the box—supporting `only-changed: "true"`, `diff-against-base: "true"`, and `delta-only: "true"` without warehouse credentials or committing parsed manifests.

---

### PR Comment & Annotation Features

#### 1. Interactive PR Summary Comment

When `comment-pr: "true"` is enabled:

* **Architecture Audit Scorecard**: Overall health score, pass/fail status badge, total defects, errors, and warnings (`| OVERALL HEALTH | STATUS | DEFECTS | ERRORS | WARNINGS |`).
* **Score Delta**: Displays progress against target branch (`+2.5% vs main` or `-1.0% vs main`).
* **Violation Diffs**: Explicitly distinguishes **New Violations Introduced** from **Resolved Violations** with status badges (`ERR`/`WRN`), file locations, coupling dimensions, and remediation hints.
* **Dimension Distribution**: Displays health score percentages and distribution progress bars (`■■■■■■■■··`) across Connascence categories.
* **Audit Ledger Detail**: Collapsible violations ledger (`| STATUS | LOCATION | RULE | COUPLING | DETAILS |`).
* **Action Footer**: Identifies the single highest-impact remediation action to raise project health.
* **Idempotent Updates**: Automatically edits the existing comment on new commits to avoid comment clutter.

#### 2. In-File Inline Annotations ("Files changed" Tab)

When `annotations: "true"` (default) or `annotations: "errors-only"`:

* tff emits native GitHub workflow commands (`::error` and `::warning`), deduplicated to at most one annotation per rule per file/model.
* Set `annotations: "errors-only"` to restrict inline annotations to `error`-severity violations while keeping warnings in the PR summary comment and Job Summary.
* Set `max-annotations-per-file` (e.g. `"3"`) to cap total inline annotations emitted on any single file.
* GitHub renders findings directly inline on the modified lines of code in the **Files changed** tab.

#### 3. Delta Mode (`delta-only: "true"`) & Compact PR Ledger

For brownfield repositories with pre-existing debt:

* **`delta-only: "true"`**: Compares current findings against the base branch or `base-manifest` and gates, annotates, and reports **only violations newly introduced in the PR** (complementing `only-changed: "true"` so touching a legacy model does not surface its entire pre-existing debt).
* **`compact-ledger: "true"`** (default): Groups PR comment ledger rows by `(model, rule)` with an occurrence badge (e.g. `**(15×)**`) so large models stay concise.

#### 4. GitHub Actions Job Summary
The complete Markdown health report is automatically published to the GitHub Actions **Job Summary** page on every workflow run.

---

### Monorepo & Multi-Project Matrix Setups

For repositories containing multiple transformation projects (e.g., separate dbt and Dataform projects), matrix builds can run in parallel.

To prevent concurrent matrix jobs from overwriting each other's PR summary comments, `tjirab/tff@v1` automatically assigns **scoped PR comment markers** (`<!-- tff-pr-comment:{tag} -->`).

By default, `{tag}` is derived from the project path (e.g., `analytics/dbt` becomes `analytics-dbt`), ensuring each matrix job upserts its own dedicated status card on the PR. You can also specify an explicit `comment-tag`:

```yaml
jobs:
  tff-matrix:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        include:
          - project: "analytics/dbt"
            provider: "dbt"
            tag: "analytics-dbt"
          - project: "marketing/dataform"
            provider: "dataform"
            tag: "marketing-dataform"
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - uses: tjirab/tff@v1
        with:
          project: ${{ matrix.project }}
          provider: ${{ matrix.provider }}
          fail-under: "80.0"
          comment-pr: "true"
          comment-tag: ${{ matrix.tag }}
```

---

## 2. Pre-commit Hooks Integration

tff includes native pre-commit hook manifests (`.pre-commit-hooks.yaml`) to validate and auto-fix violations locally before commits are created.

Add to your `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/tjirab/tff
    rev: v1.1.0
    hooks:
      # Architectural and code formatting linter
      - id: tff-lint

      # Optional: automatically fix simple violations (positional GROUP BY, metadata scaffolds)
      # - id: tff-lint-fix
```

### Declaring Adapter Dependencies

The pre-commit hooks default to bare `tff-core`, which supports **dbt**, **Dataform**, **Bruin**, and declarative YAML + `.sql` **SQLMesh** projects out of the box.

For **SQLMesh** projects using Python configs, models, macros, or custom linter rules, declare `additional_dependencies: ["tff-core[sqlmesh]"]`:

```yaml
  - repo: https://github.com/tjirab/tff
    rev: v1.1.0
    hooks:
      - id: tff-lint
        additional_dependencies: ["tff-core[sqlmesh]"]
```

---

## 3. Other CI Systems

### GitLab CI (JUnit XML Test Tab)

GitLab CI natively parses JUnit XML test reports into a rich **Tests** tab on merge requests:

```yaml
# .gitlab-ci.yml
stages:
  - test

tff_fitness_functions:
  stage: test
  image: python:3.12
  script:
    - pip install "tff-core[dbt]"
    - tff lint --junit-xml reports/junit.xml
    - tff health --fail-under 80.0
  artifacts:
    when: always
    reports:
      junit: reports/junit.xml
```

### GitHub Advanced Security & Code Scanning (SARIF v2.1.0)

Export OASIS SARIF v2.1.0 reports directly into GitHub Code Scanning:

```yaml
# .github/workflows/codeql.yml
steps:
  - uses: actions/checkout@v4
  - uses: actions/setup-python@v5
    with:
      python-version: '3.12'

  - run: |
      pip install "tff-core[dbt]"
      tff lint --format sarif > tff-results.sarif

  - uses: github/codeql-action/upload-sarif@v3
    if: always()
    with:
      sarif_file: tff-results.sarif
```

---

## 4. CLI CI Commands Quick Reference

| Command | Purpose |
| :--- | :--- |
| `tff action [options]` | Run composite action pipeline (health scoring, diff comparison, annotations, step summaries, PR comments) |
| `tff lint --fail-level error` | Run linter and exit non-zero on error severity violations |
| `tff lint --fail-level warning` | Exit non-zero on any error or warning violations |
| `tff lint --format github` | Output pure GitHub Actions annotations (`::error` / `::warning`) directly to stdout |
| `tff lint --format sarif` | Output OASIS SARIF v2.1.0 JSON format for security/code scanning tools |
| `tff lint --junit-xml PATH` | Output JUnit XML test result format for CI/CD test tabs |
| `tff health --fail-under 80.0` | Exit non-zero if overall health score falls below 80.0% |
| `tff health --scope models/marts` | Restrict health evaluation to a specific path prefix |
