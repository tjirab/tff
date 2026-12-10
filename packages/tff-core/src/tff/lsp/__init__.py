"""Built-in Language Server Protocol (LSP) integration for tff."""

from __future__ import annotations

from tff.lsp.server import (
    TffLanguageServer,
    finding_to_lsp_diagnostic,
    group_findings_by_uri,
    read_lsp_message,
    serve_stdio,
    uri_to_path,
    write_lsp_message,
)

__all__ = [
    "TffLanguageServer",
    "finding_to_lsp_diagnostic",
    "group_findings_by_uri",
    "read_lsp_message",
    "serve_stdio",
    "uri_to_path",
    "write_lsp_message",
]
