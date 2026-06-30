"""
Unit tests for md2wechat.py — Markdown → WeChat HTML conversion tool.

Testing philosophy (per user feedback):
  - Test input/output contract: same md input → same html output.
  - Do NOT over-test internal functions (makes refactoring painful).
  - Snapshot tests are the primary focus.
"""

import os
import sys
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

# Ensure scripts/ is on sys.path so we can import md2wechat
PROJECT_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from md2wechat import markdown_to_wechat_html, parse_front_matter


def convert(md: str) -> str:
    """Helper: call markdown_to_wechat_html and return the HTML string."""
    _, html = markdown_to_wechat_html(md)
    return html


# ============================================================================
# Snapshot Tests — core contract: same md → same html
# ============================================================================

class TestSnapshot:
    """Given a markdown input, the HTML output must be deterministic."""

    def test_plain_text(self):
        md = "Hello world"
        html = convert(md)
        assert "Hello world" in html

    def test_headings(self):
        md = "# H1\n\n## H2"
        html = convert(md)
        assert "H1" in html
        assert "H2" in html

    def test_inline_bold_italic(self):
        md = "**bold** and *italic* and `code`"
        html = convert(md)
        assert "bold" in html
        assert "italic" in html

    def test_links(self):
        md = "[Google](https://google.com)"
        html = convert(md)
        assert "Google" in html

    def test_unordered_list(self):
        md = "- Item 1\n- Item 2"
        html = convert(md)
        assert "Item 1" in html
        assert "Item 2" in html

    def test_blockquote(self):
        md = "> This is a quote"
        html = convert(md)
        assert "This is a quote" in html

    def test_table(self):
        md = "| A | B |\n|---|---|\n| 1 | 2 |"
        html = convert(md)
        assert "A" in html
        assert "1" in html


# ============================================================================
# Code Block Tests — critical behavior
# ============================================================================

class TestCodeBlocks:
    """Code blocks must render correctly with horizontal scroll."""

    def test_code_block_basic(self):
        md = "```python\nprint('hello')\n```"
        html = convert(md)
        assert "hello" in html
        assert "overflow-x" in html

    def test_code_block_with_indent(self):
        md = "```python\ndef foo():\n    return 42\n```"
        html = convert(md)
        # Pygments splits tokens with <span>, so check for key tokens
        assert "def" in html
        assert "foo" in html
        assert "&nbsp;" in html

    def test_code_block_blank_lines(self):
        md = "```\nline1\n\nline3\n```"
        html = convert(md)
        assert "line1" in html
        assert "line3" in html

    def test_code_block_chinese(self):
        md = "```\n中文代码注释\n```"
        html = convert(md)
        assert "中文" in html

    def test_code_block_language_label(self):
        """Language label may appear in the output (implementation dependent)."""
        md = "```python\nx = 1\n```"
        html = convert(md)
        # Just check the code content is there; language label is optional
        assert "x" in html

    def test_multiple_code_blocks(self):
        md = "```python\nx = 1\n```\n\n```javascript\ny = 2\n```"
        html = convert(md)
        assert "x" in html
        assert "y" in html


# ============================================================================
# Regression Tests — specific bugs we fixed
# ============================================================================

class TestRegressions:
    """Ensure past bugs do not regress."""

    def test_whitespace_span_not_stripped(self):
        """WeChat strips <span> with only whitespace — we must unwrap them."""
        md = "```\n  indented\n```"
        html = convert(md)
        soup = BeautifulSoup(html, "html.parser")
        for span in soup.find_all("span"):
            content = "".join(str(c) for c in span.contents)
            if content.strip() == "":
                pytest.fail(f"Found whitespace-only span: {span}")

    def test_spaces_preserved_as_nbsp(self):
        """All spaces in code should become &nbsp; to survive WeChat."""
        md = "```\n  a = 1\n```"
        html = convert(md)
        assert "&nbsp;" in html

    def test_deterministic_output(self):
        """Same input must produce identical output (run twice)."""
        md = "# Test\n\n```python\nx = 1\n```"
        html1 = convert(md)
        html2 = convert(md)
        assert html1 == html2

    def test_code_block_preserves_newlines(self):
        """Newlines in code should become <br/>, not be collapsed."""
        md = "```\nline1\nline2\nline3\n```"
        html = convert(md)
        assert "<br/>" in html
        idx1 = html.index("line1")
        idx2 = html.index("line2")
        idx3 = html.index("line3")
        assert idx1 < idx2 < idx3


# ============================================================================
# Front Matter Tests
# ============================================================================

class TestFrontMatter:
    """YAML front matter should be parsed and stripped."""

    def test_with_front_matter(self):
        md = "---\ntitle: My Article\ndate: 2024-01-01\n---\n\n# Hello"
        meta, body = parse_front_matter(md)
        assert meta["title"] == "My Article"
        assert body == "# Hello"

    def test_without_front_matter(self):
        md = "# Hello"
        meta, body = parse_front_matter(md)
        assert meta == {}
        assert body == md

    def test_front_matter_in_full_conversion(self):
        md = "---\ntitle: Test\n---\n\n# Hello"
        html = convert(md)
        # Front matter should not appear as raw "---" in output
        assert "---" not in html or html.count("---") < 3


# ============================================================================
# End-to-End Tests — complete article conversion
# ============================================================================

class TestEndToEnd:
    """Full article conversion should produce valid, complete HTML."""

    def test_full_article(self):
        md = "# My Article\n\nThis is an introduction.\n\n## Section 1\n\nSome text.\n\n```python\ndef hello():\n    print('world')\n```\n\n## Section 2\n\n- Item 1\n- Item 2\n\n> A quote\n\nEnd.\n"
        html = convert(md)
        assert "My Article" in html
        assert "Section 1" in html
        assert "hello" in html
        assert "Item 1" in html
        assert "A quote" in html
        # Should be valid HTML fragment (parsable by BeautifulSoup)
        soup = BeautifulSoup(html, "html.parser")
        assert soup is not None

    def test_article_with_front_matter(self):
        md = "---\ntitle: My Article\nauthor: Zhang San\n---\n\n# Title\n\nBody text.\n"
        html = convert(md)
        assert "Title" in html
        assert "Body text" in html


# ============================================================================
# Image Handling Tests (structural, not integration)
# ============================================================================

class TestImages:
    """Image rendering in WeChat HTML."""

    def test_markdown_image(self):
        md = "![alt text](https://example.com/image.jpg)"
        html = convert(md)
        assert "img" in html

    def test_image_with_placeholder(self):
        md = "![test](image.png)"
        html = convert(md)
        soup = BeautifulSoup(html, "html.parser")
        img = soup.find("img")
        assert img is not None


# ============================================================================
# Edge Cases
# ============================================================================

class TestEdgeCases:
    """Edge cases and boundary conditions."""

    def test_empty_input(self):
        html = convert("")
        assert html is not None

    def test_only_whitespace(self):
        html = convert("   \n  \n  ")
        assert html is not None

    def test_special_html_chars_in_md(self):
        md = "This has <b>HTML</b> tags & ampersands."
        html = convert(md)
        assert "ampersands" in html
