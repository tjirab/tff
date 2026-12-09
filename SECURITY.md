# Security Policy

## Supported Versions

Security updates and supply-chain patches are released for the active `1.x` minor line of `tff-core` and the `tjirab/tff@v1` GitHub Action:

| Version | Supported |
| :--- | :--- |
| `1.x` (`tff-core >= 1.1.0`) | Yes |
| `< 1.0` (`0.x`) | No |

---

## Reporting a Vulnerability

Please do **not** report security vulnerabilities through public GitHub issues.

Use [GitHub Private Vulnerability Reporting](https://github.com/tjirab/tff/security/advisories/new) (or contact the maintainer listed in `packages/tff-core/pyproject.toml`) with:
- A concise description of the issue and affected component (`tff-core`, `action.yml`, or workflow automation).
- Minimal reproduction steps or proof-of-concept configuration/SQL.

We aim to acknowledge reports within 72 hours and coordinate a fix before public disclosure.

---

## CI & Execution Trust Boundary

- **Untrusted Pull Requests (`--safe-mode`)**: When running against pull requests or untrusted repositories, invoke `tff check --safe-mode` (alias `--no-plugins`, or `TFF_SAFE_MODE=1`). Safe mode blocks dynamic Python `plugins:`, SQLMesh `config.py` / `linter/*.py`, target `.venv` injection, and compilation subprocesses (`dbt parse`, `dataform compile`).
- **GitHub Action Supply Chain**: All third-party GitHub Actions referenced by `action.yml` and `.github/workflows/*.yml` are pinned to full 40-character commit SHAs and kept current via automated Dependabot weekly PRs. PyPI releases use OIDC Trusted Publishing.
