# tff for VS Code

Real-time architectural fitness diagnostics for SQL transformations (`dbt`, `SQLMesh`, and `Dataform`) powered by `tff lsp`.

## Prerequisites

Install the Python CLI in your workspace or environment:

```bash
pip install tff-core
```

## Settings

- `tff.executablePath`: Path to the `tff` binary (default: `tff`).
- `tff.safeMode`: Enable `--safe-mode` when opening untrusted repositories (default: `false`).
- `tff.trace.server`: Protocol trace verbosity (`off`, `messages`, `verbose`).

## Local Development

```bash
cd editors/vscode
npm install
npm run compile
```
