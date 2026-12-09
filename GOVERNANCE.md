# Project Governance & Stability Policy

This document defines the stability guarantees, versioning contract, deprecation policy, and contributor governance for **tff** (`tff-core` on PyPI and `tjirab/tff@v1` on GitHub Actions).

---

## 1. Versioning & Compatibility Guarantees (v1.x)

`tff-core` and the official GitHub Action (`tjirab/tff`) follow a unified [Semantic Versioning](https://semver.org/) stream (`vX.Y.Z`) managed via `release-please`:

- **Major (`vX.0.0`)**: Breaking CLI flag removals, incompatible `--json` / SARIF schema changes, removal of deprecated rules, or breaking health scoring formula changes. Advances the floating action tag (e.g., `v1` → `v2`).
- **Minor (`v1.Y.0`)**: Backward-compatible CLI flags, new checks/rules (initially `experimental` or warning-only where appropriate), new config options, and performance improvements. Preserves health score determinism within `±0.01` on reference graphs (`examples/minimal-*`).
- **Patch (`v1.Y.Z`)**: Bug fixes, false-positive reductions, documentation updates, and security patches.

### Public Surfaces Covered by SemVer v1.x

1. **CLI Commands & Exit Codes**: `tff check` / `tff lint`, `tff health`, `tff init`, `tff docs`, `tff stats`, `tff info`, `tff explain`, `tff rules`, `tff action` (`0` = pass, `1` = policy/runtime failure).
2. **Structured Outputs**: `--json` / `--format json`, `--format sarif` (OASIS SARIF v2.1.0), and `--junit-xml` output keys remain additive within a major version.
3. **Configuration (`fitness_functions.yaml`)**: Existing keys and preset names remain valid throughout `1.x`.

---

## 2. Rule Lifecycle & Deprecation Window

All built-in rules and architectural checks progress through the lifecycle defined in [docs/contributing.md](docs/contributing.md#rule-lifecycle--acceptance-checklist):

1. **`experimental`**: Opt-in or non-blocking (`warning` severity) while validated against real-world repositories (`< 1%` false-positive target).
2. **`stable`**: Default suite covered by v1.x SemVer guarantees. Rule IDs and configuration keys are immutable without a deprecation window.
3. **`deprecated`**: Announced in release notes and CLI warnings with a clear migration path, and retained for **at least 2 minor releases** before removal in the next major release.

---

## 3. Contribution & Maintainer Path

- **Proposing Changes**:
  - Use the [New Rule / Check Proposal](.github/ISSUE_TEMPLATE/new_rule.yml) issue template (`good first issue` eligible for standalone single-model SQLGlot AST rules).
  - Structural or cross-adapter changes require an Architecture Decision Record under [docs/adr/](docs/adr/README.md).
- **Review & Merge Standards**:
  - All pull requests must satisfy CI checks (`ruff`, `ty`, `lint_tests.py`, `pytest`, `100%` diff coverage via `diff-cover`, and `mkdocs build --strict`).
- **Maintainer Promotion**:
  - Regular contributors who have landed multiple reviewed rules, adapter fixes, or documentation improvements may be invited by existing maintainers to receive triage and commit/review access.
