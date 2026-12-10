"""Zero-dependency stdio JSON-RPC Language Server Protocol (LSP) server for tff."""

from __future__ import annotations

import importlib.metadata
import json
import logging
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, BinaryIO, Callable
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from tff.core.adapter import detect_provider, get_adapter
from tff.core.config import (
    FitnessFunctionsConfig,
    is_safe_mode,
    load_fitness_config,
    safe_mode_env,
)
from tff.core.model import ModelRepresentation
from tff.core.registry import registry
from tff.core.report import LintFinding

logger = logging.getLogger(__name__)


def uri_to_path(uri: str) -> Path | None:
    """Convert a ``file://`` URI to a resolved local ``Path``, or ``None`` if non-file."""
    if not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    raw_path = url2pathname(unquote(parsed.path))
    if parsed.netloc and parsed.netloc != "localhost":
        raw_path = f"//{parsed.netloc}{raw_path}"
    return Path(raw_path).resolve()


def finding_to_lsp_diagnostic(finding: LintFinding) -> dict[str, Any]:
    """Convert a ``LintFinding`` to an LSP Diagnostic dictionary (0-based positions)."""
    start_line = max(0, (finding.line or 1) - 1)
    start_col = max(0, (finding.col or 1) - 1)
    end_line = max(start_line, (finding.end_line or finding.line or 1) - 1)
    if finding.end_col is not None:
        end_col = max(0, finding.end_col - 1)
    else:
        end_col = start_col + 1 if finding.col is not None else 0

    return {
        "range": {
            "start": {"line": start_line, "character": start_col},
            "end": {"line": end_line, "character": end_col},
        },
        "severity": 1 if finding.severity == "error" else 2,
        "code": finding.check,
        "source": "tff",
        "message": finding.message,
    }


def _resolve_finding_uri(path_str: str, project_root: Path) -> str:
    """Resolve a finding's relative or absolute path into a canonical ``file://`` URI."""
    p = Path(path_str)
    resolved = p.resolve() if p.is_absolute() else (project_root / p).resolve()
    return resolved.as_uri()


def _is_dag_check(check_name: str) -> bool:
    """Return True when ``check_name`` identifies a DAG-scoped architectural check."""
    c_def = registry.get(check_name)
    return c_def is not None and c_def.scope == "dag"


def group_findings_by_uri(
    findings: list[LintFinding],
    project_root: Path,
) -> dict[str, list[dict[str, Any]]]:
    """Group findings into ``{file_uri: [lsp_diagnostic, ...]}``."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for finding in findings:
        if not finding.path:
            continue
        uri = _resolve_finding_uri(finding.path, project_root)
        grouped.setdefault(uri, []).append(finding_to_lsp_diagnostic(finding))
    return grouped


def read_lsp_message(stream: BinaryIO) -> dict[str, Any] | None:
    """Read one JSON-RPC message framed with LSP ``Content-Length`` headers."""
    content_length: int | None = None
    while True:
        line = stream.readline()
        if not line:
            return None
        stripped = line.strip()
        if not stripped:
            break
        if b":" in stripped:
            key, val = stripped.split(b":", 1)
            if key.strip().lower() == b"content-length":
                content_length = int(val.strip())

    if content_length is None or content_length <= 0:
        return None
    body = stream.read(content_length)
    if len(body) < content_length:
        return None
    decoded = json.loads(body.decode("utf-8"))
    return decoded if isinstance(decoded, dict) else None


def write_lsp_message(stream: BinaryIO, payload: dict[str, Any]) -> None:
    """Write a JSON-RPC message framed with an LSP ``Content-Length`` header."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    stream.write(header + body)
    stream.flush()


class TffLanguageServer:
    """Lightweight stdio Language Server exposing live ``tff`` diagnostics."""

    def __init__(
        self,
        project_root: Path | None = None,
        safe_mode: bool | None = None,
        writer: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.project_root = project_root.resolve() if project_root is not None else None
        self.safe_mode = safe_mode
        self._writer = writer
        self._open_buffers: dict[str, str] = {}
        self._published_uris: set[str] = set()

    def _emit(self, payload: dict[str, Any]) -> None:
        if self._writer is not None:
            self._writer(payload)

    def publish_diagnostics(self, uri: str, diagnostics: list[dict[str, Any]]) -> None:
        """Emit ``textDocument/publishDiagnostics`` notification for ``uri``."""
        self._published_uris.add(uri)
        self._emit(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {
                    "uri": uri,
                    "diagnostics": diagnostics,
                },
            }
        )

    def _load_workspace_context(
        self, root: Path
    ) -> tuple[str | None, FitnessFunctionsConfig]:
        with safe_mode_env(is_safe_mode(self.safe_mode)):
            try:
                config = load_fitness_config(root)
            except Exception:
                config = FitnessFunctionsConfig()
            try:
                provider = detect_provider([root])
            except Exception:
                provider = None
            return provider, config

    def _lint_unsaved_sql(
        self,
        file_path: Path,
        sql_text: str,
        provider: str | None,
        config: FitnessFunctionsConfig,
        base_model: ModelRepresentation | None = None,
    ) -> list[LintFinding]:
        if base_model is not None:
            model = replace(
                base_model,
                raw_code=sql_text,
                query=sql_text,
                expression=None,
                _raw_ast=None,
                _ast_parse_attempted=False,
            )
        else:
            dialect = str(getattr(config, "dialect", None) or "duckdb")
            model = ModelRepresentation(
                name=file_path.stem,
                path=str(file_path),
                dialect=dialect,
                raw_code=sql_text,
                query=sql_text,
                provider=provider or "dbt",
            )
        models = {model.name: model}
        findings: list[LintFinding] = []
        for rule_def in registry.model_rules():
            if rule_def.is_enabled(config, provider=provider or "dbt"):
                findings.extend(rule_def.run(models, config=config))
        return findings

    def _find_loaded_model(
        self,
        adapter: Any,
        project_root: Path,
        resolved_uri: str,
    ) -> ModelRepresentation | None:
        try:
            loaded_models = adapter.load_models(project_root=project_root)
        except Exception:
            return None
        for model in loaded_models.values():
            if model.path and _resolve_finding_uri(model.path, project_root) == resolved_uri:
                return model
        return None

    def diagnose_uri(self, uri: str, sql_text: str | None = None) -> list[dict[str, Any]]:
        """Run ``tff`` diagnostics for ``uri`` (using unsaved ``sql_text`` if provided)."""
        file_path = uri_to_path(uri)
        if file_path is None or file_path.suffix.lower() != ".sql":
            return []

        root = self.project_root or file_path.parent
        resolved_uri = file_path.as_uri()
        if sql_text is not None:
            self._open_buffers[uri] = sql_text

        findings: list[LintFinding] = []
        grouped: dict[str, list[dict[str, Any]]] = {}
        diags: list[dict[str, Any]] = []

        with safe_mode_env(is_safe_mode(self.safe_mode)):
            provider, config = self._load_workspace_context(root)
            adapter: Any = None
            ran_adapter = False
            if provider is not None:
                try:
                    adapter = get_adapter(provider)
                    findings, _, _ = adapter.run_checks(project_root=root, config=config)
                    ran_adapter = True
                except Exception as exc:
                    logger.debug("LSP adapter run skipped for %s: %s", uri, exc)

            grouped = group_findings_by_uri(findings, root) if ran_adapter else {}
            diags = grouped.get(resolved_uri, [])

            # Always evaluate unsaved editor buffer for uri (merging project DAG findings)
            active_sql = sql_text if sql_text is not None else self._open_buffers.get(uri)
            if active_sql is not None:
                base_model = (
                    self._find_loaded_model(adapter, root, resolved_uri)
                    if ran_adapter and adapter is not None
                    else None
                )
                dag_findings = [
                    f
                    for f in findings
                    if f.path
                    and _resolve_finding_uri(f.path, root) == resolved_uri
                    and _is_dag_check(f.check)
                ]
                buffer_findings = self._lint_unsaved_sql(
                    file_path, active_sql, provider, config, base_model=base_model
                )
                diags = [finding_to_lsp_diagnostic(f) for f in (dag_findings + buffer_findings)]

        for stale_uri in list(self._published_uris):
            if stale_uri != resolved_uri and stale_uri not in grouped and stale_uri not in self._open_buffers:
                self.publish_diagnostics(stale_uri, [])
        for target_uri, target_diags in grouped.items():
            if target_uri != resolved_uri and target_uri not in self._open_buffers:
                self.publish_diagnostics(target_uri, target_diags)
        self.publish_diagnostics(uri, diags)
        return diags

    def handle_message(self, message: dict[str, Any]) -> bool:
        """Process one decoded LSP JSON-RPC request or notification."""
        method = message.get("method")
        req_id = message.get("id")
        params = message.get("params") or {}

        if method == "initialize":
            if self.project_root is None:
                root_uri = params.get("rootUri") or params.get("rootPath")
                if isinstance(root_uri, str):
                    resolved = uri_to_path(root_uri) if root_uri.startswith("file:") else Path(root_uri).resolve()
                    if resolved is not None:
                        self.project_root = resolved
            try:
                version = importlib.metadata.version("tff-core")
            except Exception:  # pragma: no cover - fallback for uninstalled source tree
                version = "0.0.0"
            self._emit(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "capabilities": {"textDocumentSync": 1},
                        "serverInfo": {"name": "tff-lsp", "version": version},
                    },
                }
            )
            return True

        if method == "shutdown":
            self._emit({"jsonrpc": "2.0", "id": req_id, "result": None})
            return True

        if method == "exit":
            return False

        if method == "textDocument/didOpen":
            doc = params.get("textDocument") or {}
            uri = doc.get("uri")
            if isinstance(uri, str):
                self.diagnose_uri(uri, doc.get("text"))
        elif method == "textDocument/didSave":
            doc = params.get("textDocument") or {}
            uri = doc.get("uri")
            if isinstance(uri, str):
                self._open_buffers.pop(uri, None)
                self.diagnose_uri(uri, None)
        elif method == "textDocument/didChange":
            doc = params.get("textDocument") or {}
            uri = doc.get("uri")
            changes = params.get("contentChanges") or []
            if isinstance(uri, str) and changes and isinstance(changes[-1], dict):
                self.diagnose_uri(uri, changes[-1].get("text"))
        elif method == "textDocument/didClose":
            doc = params.get("textDocument") or {}
            uri = doc.get("uri")
            if isinstance(uri, str):
                self._open_buffers.pop(uri, None)
                self.publish_diagnostics(uri, [])

        return True


def serve_stdio(
    project_root: Path | None = None,
    safe_mode: bool | None = None,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    """Run the stdio LSP event loop until EOF or ``exit`` notification."""
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    server = TffLanguageServer(
        project_root=project_root,
        safe_mode=safe_mode,
        writer=lambda payload: write_lsp_message(out_stream, payload),
    )
    while True:
        msg = read_lsp_message(in_stream)
        if msg is None:
            break
        if not server.handle_message(msg):
            break
    return 0
