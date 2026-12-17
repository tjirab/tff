#!/usr/bin/env python3
"""Documentation Markdown and rendered HTML linter for MkDocs."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from html.parser import HTMLParser
import importlib.util
from pathlib import Path
import re
import subprocess
import sys
from typing import Sequence

_FENCE_OPEN_RE = re.compile(r"^([ \t]*)(`{3,}|~{3,})")
_LIST_ITEM_RE = re.compile(r"^( *)(?:[-*+]|\d+\.)\s+")
_INDENTED_HEADING_RE = re.compile(r"^[ \t]+#{1,6}\s+")
_HR_RE = re.compile(r"^([-*_])\1{2,}$")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_RAW_LATEX_ARROW_RE = re.compile(r"\$\\(?:left|right|leftright)arrow\$")

_HTML_UNRENDERED_LIST_RE = re.compile(r"\n[ \t]*(?:[*+-]|\d+\.) ")
_HTML_LITERAL_HEADING_RE = re.compile(r"(?:^|\n)[ \t]*#{1,6} ")
_HTML_UNRENDERED_MATH_RE = re.compile(
    r"\$\$|\\text\{|(?<!\\)\$(?!\s)(?:[^$\n\\]|\\.)+?(?<!\s)\$(?!\d)"
)

_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_SKIP_TAGS = frozenset({"pre", "code", "script", "style", "svg", "textarea"})


@dataclass(frozen=True)
class DocViolation:
    """Single documentation lint or rendering audit finding."""

    path: Path
    line: int
    code: str
    message: str

    def format(self) -> str:
        return f"{self.path}:{self.line}: [{self.code}] {self.message}"


def check_markdown_content(path: Path, content: str) -> list[DocViolation]:
    """Audit Markdown source text for Python-Markdown and LaTeX traps."""
    violations: list[DocViolation] = []
    lines = content.splitlines()

    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_indent = 0
    in_math = False
    in_list = False
    prev_kind = "blank"

    for lineno, line in enumerate(lines, start=1):
        stripped = line.strip()
        lstripped = line.lstrip()
        leading = len(line) - len(lstripped)

        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            marker = fence_match.group(2)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                fence_indent = len(fence_match.group(1))
                continue
            if (
                marker[0] == fence_char
                and len(marker) >= fence_len
                and lstripped.strip(fence_char).strip() == ""
            ):
                in_fence = False
                prev_kind = "fence_top" if fence_indent == 0 else "fence_indented"
                continue

        if in_fence:
            continue

        if stripped == "$$":
            in_math = not in_math
            prev_kind = "math_fence"
            continue

        if in_math:
            continue

        if not stripped:
            prev_kind = "blank"
            continue

        if _INDENTED_HEADING_RE.match(line):
            violations.append(
                DocViolation(
                    path=path,
                    line=lineno,
                    code="DOC003",
                    message=(
                        "Indented ATX heading inside list item or indented block; "
                        "Python-Markdown renders this literally."
                    ),
                )
            )

        prose_without_code = _INLINE_CODE_RE.sub("", line)
        if _RAW_LATEX_ARROW_RE.search(prose_without_code):
            violations.append(
                DocViolation(
                    path=path,
                    line=lineno,
                    code="DOC004",
                    message=(
                        "Raw LaTeX arrow in prose; use Unicode arrows "
                        "(→, ←, ↔) instead."
                    ),
                )
            )

        list_match = _LIST_ITEM_RE.match(line)
        if list_match:
            indent = len(list_match.group(1))
            if prev_kind in ("para", "fence_top", "blockquote"):
                violations.append(
                    DocViolation(
                        path=path,
                        line=lineno,
                        code="DOC001",
                        message=(
                            "List lacks a preceding blank line after paragraph, "
                            "fenced code block, or blockquote."
                        ),
                    )
                )
            if indent > 0 and indent % 4 != 0:
                violations.append(
                    DocViolation(
                        path=path,
                        line=lineno,
                        code="DOC002",
                        message=(
                            f"Shallow nested list indentation ({indent} spaces); "
                            "Python-Markdown requires 4-space multiples for nested lists."
                        ),
                    )
                )
            prev_kind = "list"
            in_list = True
        elif stripped.startswith(">"):
            prev_kind = "blockquote"
            in_list = False
        elif stripped.startswith("#"):
            prev_kind = "heading"
            in_list = False
        elif _HR_RE.match(stripped.replace(" ", "")):
            prev_kind = "hr"
            in_list = False
        elif stripped.startswith("|"):
            prev_kind = "table"
        elif in_list and leading >= 2:
            prev_kind = "list_cont"
        else:
            prev_kind = "para"
            in_list = False

    return violations


def check_markdown_file(path: Path) -> list[DocViolation]:
    """Read and audit a Markdown source file."""
    return check_markdown_content(path, path.read_text(encoding="utf-8"))


class _HtmlAuditParser(HTMLParser):
    """Extract text blocks from rendered HTML while skipping code and math blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool, bool]] = []
        self._skip_depth = 0
        self._nav_depth = 0
        self._active_blocks: list[tuple[str, int, list[str]]] = []
        self.blocks: list[tuple[str, int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID_TAGS:
            return
        attr_map = dict(attrs)
        classes = (attr_map.get("class") or "").split()
        is_skip = tag in _SKIP_TAGS or "arithmatex" in classes
        is_nav = tag == "nav"
        self._stack.append((tag, is_skip, is_nav))

        if is_skip:
            self._skip_depth += 1
        if is_nav:
            self._nav_depth += 1

        if self._skip_depth == 0:
            if tag == "p":
                self._active_blocks.append(("p", self.getpos()[0], []))
            elif tag == "li" and self._nav_depth == 0:
                self._active_blocks.append(("li", self.getpos()[0], []))

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS:
            return
        while self._stack:
            open_tag, is_skip, is_nav = self._stack.pop()
            if is_skip:
                self._skip_depth = max(0, self._skip_depth - 1)
            if is_nav:
                self._nav_depth = max(0, self._nav_depth - 1)
            if (
                open_tag in ("p", "li")
                and self._active_blocks
                and self._active_blocks[-1][0] == open_tag
            ):
                btag, bline, chunks = self._active_blocks.pop()
                self.blocks.append((btag, bline, "".join(chunks)))
            if open_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and self._active_blocks:
            self._active_blocks[-1][2].append(data)


def check_html_content(path: Path, html_text: str) -> list[DocViolation]:
    """Audit rendered MkDocs HTML for unrendered lists, headings, and math delimiters."""
    parser = _HtmlAuditParser()
    parser.feed(html_text)
    parser.close()

    violations: list[DocViolation] = []
    for tag, line, text in parser.blocks:
        if tag == "p" and _HTML_UNRENDERED_LIST_RE.search(text):
            violations.append(
                DocViolation(
                    path=path,
                    line=line,
                    code="DOC101",
                    message="Unrendered list marker found inside <p> element.",
                )
            )
        if _HTML_LITERAL_HEADING_RE.search(text):
            violations.append(
                DocViolation(
                    path=path,
                    line=line,
                    code="DOC102",
                    message=f"Literal ATX heading markers found inside <{tag}> element.",
                )
            )
        if _HTML_UNRENDERED_MATH_RE.search(text):
            violations.append(
                DocViolation(
                    path=path,
                    line=line,
                    code="DOC103",
                    message=f"Unrendered LaTeX math delimiter found inside <{tag}> element.",
                )
            )
    return violations


def check_html_file(path: Path) -> list[DocViolation]:
    """Read and audit a rendered HTML file."""
    return check_html_content(path, path.read_text(encoding="utf-8"))


def find_markdown_files(docs_dir: Path) -> list[Path]:
    """Return sorted Markdown files under docs_dir."""
    if not docs_dir.is_dir():
        return []
    return sorted(p for p in docs_dir.rglob("*.md") if p.is_file())


def find_html_files(site_dir: Path) -> list[Path]:
    """Return sorted HTML files under site_dir."""
    if not site_dir.is_dir():
        return []
    return sorted(p for p in site_dir.rglob("*.html") if p.is_file())


def build_docs(config_file: Path, site_dir: Path) -> list[DocViolation]:
    """Build MkDocs documentation in strict mode into site_dir."""
    if importlib.util.find_spec("mkdocs") is not None:
        cmd = [
            sys.executable,
            "-m",
            "mkdocs",
            "build",
            "--strict",
            "--config-file",
            str(config_file),
            "--site-dir",
            str(site_dir),
        ]
    else:
        cmd = [
            "uv",
            "run",
            "--frozen",
            "--group",
            "docs",
            "mkdocs",
            "build",
            "--strict",
            "--config-file",
            str(config_file),
            "--site-dir",
            str(site_dir),
        ]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        return [
            DocViolation(
                path=config_file,
                line=1,
                code="DOC200",
                message=f"Failed to invoke mkdocs build: {exc}",
            )
        ]

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        summary = detail[-1] if detail else f"exit code {proc.returncode}"
        return [
            DocViolation(
                path=config_file,
                line=1,
                code="DOC200",
                message=f"mkdocs build --strict failed: {summary}",
            )
        ]
    return []


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for documentation Markdown and HTML linting."""
    parser = argparse.ArgumentParser(
        description="Audit documentation Markdown sources and built MkDocs HTML output."
    )
    parser.add_argument(
        "--docs-dir",
        type=Path,
        default=Path("docs"),
        help="Path to documentation Markdown directory (default: docs).",
    )
    parser.add_argument(
        "--site-dir",
        type=Path,
        default=Path("site"),
        help="Path to built MkDocs HTML directory (default: site).",
    )
    parser.add_argument(
        "--config-file",
        type=Path,
        default=Path("mkdocs.yml"),
        help="Path to mkdocs.yml configuration file (default: mkdocs.yml).",
    )
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="Audit existing --site-dir HTML without invoking mkdocs build.",
    )
    parser.add_argument(
        "--markdown-only",
        action="store_true",
        help="Audit source Markdown files only without building or auditing HTML.",
    )

    args = parser.parse_args(argv)
    violations: list[DocViolation] = []

    md_files = find_markdown_files(args.docs_dir)
    for md_file in md_files:
        violations.extend(check_markdown_file(md_file))

    if not args.markdown_only:
        if not args.skip_build:
            build_violations = build_docs(args.config_file, args.site_dir)
            if build_violations:
                violations.extend(build_violations)
                for v in violations:
                    print(v.format())
                print(f"\nFAIL — {len(violations)} documentation error(s) found.")
                return 1

        html_files = find_html_files(args.site_dir)
        if not html_files:
            violations.append(
                DocViolation(
                    path=args.site_dir,
                    line=1,
                    code="DOC200",
                    message=f"No built HTML files found in '{args.site_dir}'.",
                )
            )
        else:
            for html_file in html_files:
                violations.extend(check_html_file(html_file))

    for v in violations:
        print(v.format())

    if violations:
        print(f"\nFAIL — {len(violations)} documentation error(s) found.")
        return 1

    print("PASS — All documentation Markdown and HTML checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
