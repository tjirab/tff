# tff-core

Core architectural linter and fitness function engine for **`tff`** (Transformation Fitness Functions).

`tff-core` provides zero-warehouse-cost layer boundary validation, structural graph policies, schema contracts, and duplicate logic detection—leading with **dbt** (zero `dbt-core` runtime dependency via `manifest.json`), with additional adapters for **SQLMesh** and **Google Cloud Dataform**.

## Installation

The PyPI package name is **`tff-core`**, and the CLI command is **`tff`**:

```bash
# dbt (recommended — lightweight manifest + sqlglot analysis)
pip install "tff-core[dbt]"
# or zero-install via uvx:
uvx --from "tff-core[dbt]" tff check

# Additional adapters: SQLMesh & Dataform
pip install "tff-core[sqlmesh]"
pip install "tff-core[dataform]"
```

## Architecture

| Subsystem | Function & Scope |
| :--- | :--- |
| **AST & Semantic Parser** | Extracts AST nodes and semantic relationships using SQLGlot without database connections. |
| **Check Registry** | Unified execution harness evaluating layer integrity, syntax bans, and duplicate CTEs. |
| **Health Scoring** | Computes weighted quality metrics (0–100) and penalty distributions. |
| **Adapter Interface** | Normalizes project manifests and configurations across pipeline engines. |

## Documentation

For CLI usage, configuration specifications, and rule authoring, refer to the [main documentation](https://tff.readthedocs.io/) and the [tff repository](https://github.com/tjirab/tff).

## Security & Trust Model

> **Trust model:** `tff` dynamically loads and executes custom Python linter rules from your project's `linter/` directory (in SQLMesh projects) or configured plugin paths, and reads filesystem paths declared in `fitness_functions.yaml` and related JSON files (such as schema contract groups or exclusion files).
>
> **Run `tff` only against repositories you trust**, the same as you would run `sqlmesh plan`, `dbt compile`, or `make test`. Do not run `tff check` or `tff lint` on untrusted repositories without first reviewing project Python scripts and configuration files.

## License

Distributed under the [MIT License](https://github.com/tjirab/tff/blob/main/LICENSE).
