"""Tests for documentation Markdown and MkDocs HTML rendering linter."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:  # pragma: no cover
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.lint_docs import (  # noqa: E402
    DocViolation,
    build_docs,
    check_html_content,
    check_html_file,
    check_markdown_content,
    check_markdown_file,
    find_html_files,
    find_markdown_files,
    main,
)


def test_doc_violation_format() -> None:
    v = DocViolation(
        path=Path("docs/sample.md"),
        line=12,
        code="DOC001",
        message="Missing blank line.",
    )
    assert v.format() == "docs/sample.md:12: [DOC001] Missing blank line."


@pytest.mark.parametrize(
    ("content", "expected_codes"),
    [
        ("Intro paragraph:\n* item 1\n* item 2\n", ["DOC001"]),
        ("```yaml\na: 1\n```\n* item 1\n", ["DOC001"]),
        ("> Note text\n- item 1\n", ["DOC001"]),
        ("Intro paragraph:\n\n* item 1\n* item 2\n", []),
        ("* Parent:\n    ```yaml\n    a: 1\n    ```\n    * Child\n", []),
        ("```markdown\nParagraph:\n* inside fence\n```\n", []),
        ("* Parent:\n  * 2-space child\n", ["DOC002"]),
        ("1. Parent:\n   * 3-space child\n", ["DOC002"]),
        ("* Parent:\n      * 6-space child\n", ["DOC002"]),
        ("* Parent:\n    * 4-space child\n        * 8-space grandchild\n", []),
        ("* Parent:\n  #### Indented heading\n", ["DOC003"]),
        ("# Top-level heading\n", []),
        ("```bash\n  # Shell comment inside fence\n```\n", []),
        ("Flow A $\\rightarrow$ B\n", ["DOC004"]),
        ("Flow A $\\leftarrow$ B and $\\leftrightarrow$ C\n", ["DOC004"]),
        (r"Flow A → B and `$\rightarrow$` inline" + "\n", []),
        ("$$\nA \\rightarrow B\n$$\n", []),
        ("---\n* item after hr\n", []),
        ("| col |\n| --- |\n| val |\n* item after table\n", []),
        ("* Parent item\n  continued text\n* Next item\n", []),
    ],
)
def test_check_markdown_content(content: str, expected_codes: list[str]) -> None:
    violations = check_markdown_content(Path("docs/example.md"), content)
    assert [v.code for v in violations] == expected_codes


@pytest.mark.parametrize(
    ("html_text", "expected_codes"),
    [
        ("<p>Intro:\n* item 1\n* item 2</p>", ["DOC101"]),
        ("<p>Intro:\n1. first\n2. second</p>", ["DOC101"]),
        ("<p>#### Literal heading</p>", ["DOC102"]),
        ("<ul><li>#### Heading in list</li></ul>", ["DOC102"]),
        ("<p>Value $M$ and $\\rightarrow$ arrow</p>", ["DOC103"]),
        ("<p>Block $$x + y$$ and \\text{score}</p>", ["DOC103"]),
        ("<p>Cost is $0.00 or $5 to $10.</p>", []),
        ('<p>Inline <span class="arithmatex">\\(M\\)</span> math</p>', []),
        ("<pre><code>#### heading\n* item\n$M$</code></pre>", []),
        ("<nav><ul><li>\n  1. Section Title\n</li></ul></nav>", []),
        ("<p>Valid paragraph<img src='x.png'><br>done.</p>", []),
        ("<p>Line 1<br/>Line 2</p>", []),
        ("<pre><code>text</span><p>$M$</p></code></pre>", []),
        ("<nav><ul><li></span></li><li>#### Nav Heading</li></ul></nav>", []),
        ("<p>Intro</span>\n* unrendered item</p>", ["DOC101"]),
        ("<p><span>unclosed $M$</p>", ["DOC103"]),
        ("<ul><li>outer <pre><li>skipped</li></pre> $M$</li></ul>", ["DOC103"]),
        ("<ul><li>outer <nav><li>skipped</li></nav>\n#### Heading</li></ul>", ["DOC102"]),
        ("<table><tr><td>Value $M$</td></tr></table>", ["DOC103"]),
        ("<table><tr><th>Metric $$x + y$$</th></tr></table>", ["DOC103"]),
        ("<table><tr><td>#### Cell heading</td></tr></table>", ["DOC102"]),
        ("<table><tr><th>## Header cell</th></tr></table>", ["DOC102"]),
        (
            '<table><tr><td><span class="arithmatex">\\(M\\)</span> <code>$x$</code>\n* ok</td></tr></table>',
            [],
        ),
        ("<nav><table><tr><th>## Ignored</th><td>$M$</td></tr></table></nav>", []),
        ("<pre><table><tr><th>## Ignored</th><td>$M$</td></tr></table></pre>", []),
    ],
)
def test_check_html_content(html_text: str, expected_codes: list[str]) -> None:
    violations = check_html_content(Path("site/example/index.html"), html_text)
    assert [v.code for v in violations] == expected_codes


def test_file_discovery_and_file_wrappers(tmp_path: Path) -> None:
    docs_dir = tmp_path / "docs"
    site_dir = tmp_path / "site"
    assert find_markdown_files(docs_dir) == []
    assert find_html_files(site_dir) == []

    docs_dir.mkdir()
    site_dir.mkdir()
    md = docs_dir / "guide.md"
    html = site_dir / "index.html"
    md.write_text("# Clean\n\n* item\n", encoding="utf-8")
    html.write_text("<p>Clean</p>", encoding="utf-8")

    assert find_markdown_files(docs_dir) == [md]
    assert find_html_files(site_dir) == [html]
    assert check_markdown_file(md) == []
    assert check_html_file(html) == []


@pytest.mark.parametrize(
    ("has_mkdocs", "returncode", "side_effect", "expected_code"),
    [
        (True, 0, None, None),
        (False, 0, None, None),
        (True, 1, None, "DOC200"),
        (True, 0, FileNotFoundError("missing executable"), "DOC200"),
    ],
)
def test_build_docs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    has_mkdocs: bool,
    returncode: int,
    side_effect: Exception | None,
    expected_code: str | None,
) -> None:
    captured_cmds: list[list[str]] = []

    def mock_find_spec(name: str) -> object | None:
        return object() if (has_mkdocs and name == "mkdocs") else None

    def mock_run(cmd: list[str], **kwargs: object) -> object:
        captured_cmds.append(cmd)
        if side_effect is not None:
            raise side_effect

        class Proc:
            def __init__(self, rc: int) -> None:
                self.returncode = rc
                self.stdout = ""
                self.stderr = "strict build error" if rc else ""

        return Proc(returncode)

    monkeypatch.setattr("scripts.lint_docs.importlib.util.find_spec", mock_find_spec)
    monkeypatch.setattr("scripts.lint_docs.subprocess.run", mock_run)

    cfg = tmp_path / "mkdocs.yml"
    site = tmp_path / "site"
    violations = build_docs(cfg, site)

    assert len(captured_cmds) == 1
    if has_mkdocs:
        assert captured_cmds[0][1:3] == ["-m", "mkdocs"]
    else:
        assert captured_cmds[0][:5] == ["uv", "run", "--frozen", "--group", "docs"]

    if expected_code is None:
        assert violations == []
    else:
        assert len(violations) == 1
        assert violations[0].code == expected_code


def test_main_cli_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    docs_dir = tmp_path / "docs"
    site_dir = tmp_path / "site"
    cfg = tmp_path / "mkdocs.yml"
    docs_dir.mkdir()
    cfg.write_text("site_name: test\n", encoding="utf-8")
    (docs_dir / "index.md").write_text("# Title\n\n* Item\n", encoding="utf-8")

    # --markdown-only pass
    rc = main(["--docs-dir", str(docs_dir), "--markdown-only"])
    assert rc == 0
    assert "PASS" in capsys.readouterr().out

    # --skip-build fails when site_dir has no HTML
    rc_missing = main(
        ["--docs-dir", str(docs_dir), "--site-dir", str(site_dir), "--skip-build"]
    )
    assert rc_missing == 1
    assert "[DOC200]" in capsys.readouterr().out

    # Full run with mocked build_docs failing
    monkeypatch.setattr(
        "scripts.lint_docs.build_docs",
        lambda *args: [DocViolation(cfg, 1, "DOC200", "build failed")],
    )
    rc_build_fail = main(
        ["--docs-dir", str(docs_dir), "--site-dir", str(site_dir), "--config-file", str(cfg)]
    )
    assert rc_build_fail == 1
    assert "[DOC200]" in capsys.readouterr().out

    # Full run passing after HTML is populated
    site_dir.mkdir()
    (site_dir / "index.html").write_text("<p>Clean HTML</p>", encoding="utf-8")
    monkeypatch.setattr("scripts.lint_docs.build_docs", lambda *args: [])
    rc_pass = main(
        ["--docs-dir", str(docs_dir), "--site-dir", str(site_dir), "--config-file", str(cfg)]
    )
    assert rc_pass == 0
    assert "PASS" in capsys.readouterr().out

    # --skip-build fails when HTML has rendering defects
    (site_dir / "index.html").write_text("<p>Bad\n* list</p>", encoding="utf-8")
    rc_html_fail = main(
        ["--docs-dir", str(docs_dir), "--site-dir", str(site_dir), "--skip-build"]
    )
    assert rc_html_fail == 1
    assert "[DOC101]" in capsys.readouterr().out
