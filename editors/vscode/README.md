# tff for VS Code

Real-time architectural fitness diagnostics for SQL transformations (`dbt`, `SQLMesh`, and `Dataform`) powered by `tff lsp`.

## Prerequisites

1. **Install `tff-core`** in a Python environment accessible to VS Code (choose the extra for your project engine):

   ```bash
   # Recommended: global isolated tool install on PATH (dbt example)
   uv tool install "tff-core[dbt]"

   # Or via pipx / pip
   pip install "tff-core[dbt]"
   ```

   Verify `tff lsp --help` runs in your terminal. If `tff` is installed only inside a project virtualenv (e.g. `.venv/bin/tff`), point `tff.executablePath` to that binary path in VS Code Settings.

2. **Node.js 20+** (only needed when packaging the extension locally from source).

---

## Install on Your Machine (VSIX / Sideload — No Marketplace Required)

### Option A: Build & Install Locally from Source

```bash
git clone https://github.com/tjirab/tff.git
cd tff/editors/vscode
npm install
npm run compile
npx --yes @vscode/vsce package
code --install-extension tff-vscode-0.1.0.vsix
```

Or install the generated `tff-vscode-0.1.0.vsix` via the VS Code UI: open **Extensions** (`Cmd+Shift+X` / `Ctrl+Shift+X`) → `...` menu → **Install from VSIX...** → select `tff-vscode-0.1.0.vsix`.

*(Ensure the `code` CLI is on your `PATH`; in VS Code open the Command Palette and run **Shell Command: Install 'code' command in PATH**.)*

### Option B: Run Without Installing (Extension Development Host)

```bash
code --extensionDevelopmentPath=/path/to/tff/editors/vscode /path/to/your-sql-repo
```

---

## Settings

| Setting | Default | Description |
| :--- | :--- | :--- |
| `tff.executablePath` | `"tff"` | Path to the `tff` CLI executable installed via `tff-core` (for example `/path/to/repo/.venv/bin/tff`). |
| `tff.safeMode` | `false` | Run `tff lsp` with `--safe-mode` (blocks local Python plugins and compilation subprocesses). |
| `tff.trace.server` | `"off"` | Protocol trace verbosity (`off`, `messages`, `verbose`) shown in the **Transformation Fitness Functions (tff)** Output channel. |

> **Language mode note:** Diagnostics activate on `.sql` files with language mode **`sql`**. If another extension sets `.sql` files to `jinja-sql`, click the language mode indicator in the VS Code bottom-right status bar and switch it to **SQL**.

---

## Other Editors (Neovim, Helix, Zed)

Any editor with native LSP support can launch the built-in server directly over stdio with no VS Code extension required:

```bash
tff lsp --stdio --project /path/to/project
```
