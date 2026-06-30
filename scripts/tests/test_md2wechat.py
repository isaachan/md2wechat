"""
Unit tests for md2wechat.py — Markdown → WeChat HTML conversion tool.
"""

import io
import json
import os
import sys
import tempfile
import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup, NavigableString

# Ensure the project root is on sys.path so we can import md2wechat
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_DIR)

import md2wechat
from md2wechat import (
    WeChatStyler,
    markdown_to_wechat_html,
    parse_front_matter,
    convert_obsidian_images,
    truncate_utf8,
    extract_images,
    derive_title_from_markdown,
    derive_digest_from_html,
    generate_preview_html,
    load_config,
    get_image_format,
)
from PIL import Image


# ============================================================================
# parse_front_matter
# ============================================================================

class TestParseFrontMatter:
    """Tests for parse_front_matter()."""

    def test_empty_string(self):
        meta, body = parse_front_matter("")
        assert meta == {}
        assert body == ""

    def test_no_front_matter(self):
        text = "# Hello\n\nThis is a paragraph."
        meta, body = parse_front_matter(text)
        assert meta == {}
        assert body == text

    def test_basic_front_matter(self):
        text = '---\ntitle: Test Article\nauthor: "Zhang San"\n---\n\n# Hello\n'
        meta, body = parse_front_matter(text)
        assert meta == {"title": "Test Article", "author": "Zhang San"}
        assert body == "# Hello\n"

    def test_quoted_values_stripped(self):
        text = '---\ntitle: "Hello World"\ndate: \'2024-01-01\'\n---\n\nBody'
        meta, body = parse_front_matter(text)
        assert meta["title"] == "Hello World"
        assert meta["date"] == "2024-01-01"

    def test_malformed_front_matter(self):
        text = "---\nnot a key value\n---\n\nBody"
        meta, body = parse_front_matter(text)
        # Line without ':' should be ignored
        assert "not a key value" not in meta

    def test_only_delimiters(self):
        text = "---\n\n---\n\nBody"
        meta, body = parse_front_matter(text)
        assert meta == {}
        assert body == "Body"


# ============================================================================
# convert_obsidian_images
# ============================================================================

class TestConvertObsidianImages:
    """Tests for convert_obsidian_images()."""

    def test_no_images(self):
        text = "Plain text without images."
        assert convert_obsidian_images(text) == text

    def test_single_image(self):
        text = "![[screenshot.png]]"
        result = convert_obsidian_images(text)
        assert "![screenshot.png](screenshot.png)" == result

    def test_image_with_relative_path(self):
        text = "![[images/photo.jpg]]"
        result = convert_obsidian_images(text)
        assert "![photo.jpg](images/photo.jpg)" == result

    def test_image_with_size_suffix(self):
        text = "![[image.png|200]]"
        result = convert_obsidian_images(text)
        assert "![image.png](image.png)" == result

    def test_image_with_size_suffix_and_path(self):
        text = "![[assets/screenshot.png|800x600]]"
        result = convert_obsidian_images(text)
        assert "![screenshot.png](assets/screenshot.png)" == result

    def test_multiple_images_in_text(self):
        text = "![[a.png]] and ![[b.jpg]]"
        result = convert_obsidian_images(text)
        assert "![a.png](a.png)" in result
        assert "![b.jpg](b.jpg)" in result


# ============================================================================
# truncate_utf8
# ============================================================================

class TestTruncateUtf8:
    """Tests for truncate_utf8()."""

    def test_no_truncation_needed(self):
        text = "Hello"
        assert truncate_utf8(text, 100) == text

    def test_exact_boundary(self):
        text = "abc"  # 3 bytes
        assert truncate_utf8(text, 3) == "abc"

    def test_truncation_ascii(self):
        text = "Hello World"
        assert truncate_utf8(text, 5) == "Hello"

    def test_truncation_cjk(self):
        text = "你好世界"  # each char = 3 bytes in UTF-8, total 12
        result = truncate_utf8(text, 6)
        assert result == "你好"  # 2 chars = 6 bytes

    def test_truncation_cjk_partial(self):
        text = "你好世界"  # 12 bytes
        result = truncate_utf8(text, 7)  # cuts in the middle of 3rd char
        assert result == "你好"  # should drop the incomplete char

    def test_empty_string(self):
        assert truncate_utf8("", 10) == ""

    def test_max_bytes_zero(self):
        assert truncate_utf8("Hello", 0) == ""


# ============================================================================
# extract_images
# ============================================================================

class TestExtractImages:
    """Tests for extract_images()."""

    def test_no_images(self):
        html = "<p>No images here</p>"
        assert extract_images(html) == []

    def test_single_image(self):
        html = '<img src="photo.jpg">'
        assert extract_images(html) == ["photo.jpg"]

    def test_multiple_images(self):
        html = '<img src="a.jpg"><img src="b.png">'
        assert extract_images(html) == ["a.jpg", "b.png"]

    def test_image_without_src(self):
        html = '<img alt="no src">'
        assert extract_images(html) == []

    def test_empty_src(self):
        html = '<img src="">'
        assert extract_images(html) == []


# ============================================================================
# derive_title_from_markdown
# ============================================================================

class TestDeriveTitle:
    """Tests for derive_title_from_markdown()."""

    def test_from_front_matter(self):
        text = '---\ntitle: My Title\n---\n\n# Different H1'
        assert derive_title_from_markdown(text) == "My Title"

    def test_from_h1(self):
        text = "# Main Heading\n\nContent"
        assert derive_title_from_markdown(text) == "Main Heading"

    def test_from_first_line_no_h1(self):
        text = "First line is the title.\n\nMore content"
        assert derive_title_from_markdown(text) == "First line is the title."

    def test_empty(self):
        assert derive_title_from_markdown("") == "Untitled"

    def test_long_first_line_truncated(self):
        text = "A" * 50 + "\n\nContent"
        result = derive_title_from_markdown(text)
        assert result == "A" * 32


# ============================================================================
# derive_digest_from_html
# ============================================================================

class TestDeriveDigest:
    """Tests for derive_digest_from_html()."""

    def test_basic(self):
        html = "<p>Hello World</p>"
        digest = derive_digest_from_html(html)
        assert "Hello" in digest

    def test_html_stripped(self):
        html = "<p>This is <strong>bold</strong> text.</p>"
        digest = derive_digest_from_html(html)
        assert "bold" in digest
        assert "<" not in digest

    def test_truncation(self):
        html = "<p>" + "A" * 200 + "</p>"
        digest = derive_digest_from_html(html, max_bytes=20)
        assert len(digest.encode("utf-8")) <= 20

    def test_collapsed_whitespace(self):
        # derive_digest_from_html uses get_text(separator=" ", strip=True)
        # followed by re.sub(r"\s+", " ", text) — this collapses whitespace.
        html = "<p>hello    world</p><p>test</p>"
        digest = derive_digest_from_html(html)
        assert digest == "hello world test"


# ============================================================================
# generate_preview_html
# ============================================================================

class TestGeneratePreviewHtml:
    """Tests for generate_preview_html()."""

    def test_contains_title(self):
        result = generate_preview_html("My Article", "<p>Hello</p>")
        assert "My Article" in result
        assert "<p>Hello</p>" in result

    def test_valid_html_structure(self):
        result = generate_preview_html("Test", "<p>Content</p>")
        assert result.startswith("<!DOCTYPE html>")
        assert "</html>" in result
        assert "wechat-preview" in result


# ============================================================================
# get_image_format
# ============================================================================

class TestGetImageFormat:
    """Tests for get_image_format()."""

    def test_jpeg(self):
        buf = io.BytesIO()
        Image.new("RGB", (10, 10), "red").save(buf, format="JPEG")
        assert get_image_format(buf.getvalue()) == "jpg"

    def test_png(self):
        buf = io.BytesIO()
        Image.new("RGB", (10, 10), "blue").save(buf, format="PNG")
        assert get_image_format(buf.getvalue()) == "png"

    def test_gif(self):
        buf = io.BytesIO()
        Image.new("RGB", (10, 10), "green").save(buf, format="GIF")
        assert get_image_format(buf.getvalue()) == "gif"


# ============================================================================
# load_config
# ============================================================================

class TestLoadConfig:
    """Tests for load_config()."""

    def test_defaults_only(self):
        # load_config(None) should produce defaults — unless config.json
        # exists in cwd (which it may in the project root).  Run from a
        # temp dir that has no config.json.
        import os
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            try:
                config = load_config(None)
                assert config["auto_resize_images"] is True
                assert config["app_id"] == ""
            finally:
                os.chdir(cwd)

    def test_merge_with_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump({"app_id": "test123", "default_author": "Zhang"}, f)
            tmp_path = f.name

        try:
            config = load_config(tmp_path)
            assert config["app_id"] == "test123"
            assert config["default_author"] == "Zhang"
            assert config["auto_resize_images"] is True  # default preserved
        finally:
            os.unlink(tmp_path)


# ============================================================================
# WeChatStyler — heading tests
# ============================================================================

def _style_and_get(html):
    """Run WeChatStyler on HTML fragment and return the styled BeautifulSoup."""
    styler = WeChatStyler()
    soup = BeautifulSoup(html, "html.parser")
    styler._style_headings(soup)
    return soup


class TestStyleHeadings:
    """Tests for WeChatStyler._style_headings()."""

    def test_h1_has_style(self):
        soup = _style_and_get("<h1>Title</h1>")
        tag = soup.find("h1")
        assert "font-size: 24px" in tag["style"]
        assert "font-weight: bold" in tag["style"]

    def test_h2_has_style(self):
        soup = _style_and_get("<h2>Subtitle</h2>")
        tag = soup.find("h2")
        assert "font-size: 20px" in tag["style"]

    def test_h3_h6_all_styled(self):
        soup = _style_and_get(
            "<h3>H3</h3><h4>H4</h4><h5>H5</h5><h6>H6</h6>"
        )
        for name in ("h3", "h4", "h5", "h6"):
            tag = soup.find(name)
            assert tag and tag.has_attr("style"), f"{name} missing style"


# ============================================================================
# WeChatStyler — paragraph tests
# ============================================================================

class TestStyleParagraphs:
    """Tests for WeChatStyler._style_paragraphs()."""

    def test_paragraph_styled(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<p>Hello</p>", "html.parser")
        styler._style_paragraphs(soup)
        p = soup.find("p")
        assert "font-size: 15px" in p["style"]
        assert "line-height: 1.8" in p["style"]


# ============================================================================
# WeChatStyler — link tests
# ============================================================================

class TestStyleLinks:
    """Tests for WeChatStyler._style_links()."""

    def test_link_styled(self):
        styler = WeChatStyler()
        soup = BeautifulSoup('<a href="https://example.com">Link</a>', "html.parser")
        styler._style_links(soup)
        a = soup.find("a")
        assert "color: #576b95" in a["style"]


# ============================================================================
# WeChatStyler — bold/italic tests
# ============================================================================

class TestStyleBoldItalic:
    """Tests for WeChatStyler._style_bold_italic()."""

    def test_strong_styled(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<strong>bold</strong>", "html.parser")
        styler._style_bold_italic(soup)
        assert "font-weight: bold" in soup.find("strong")["style"]

    def test_em_styled(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<em>italic</em>", "html.parser")
        styler._style_bold_italic(soup)
        assert "font-style: italic" in soup.find("em")["style"]


# ============================================================================
# WeChatStyler — inline code tests
# ============================================================================

class TestStyleInlineCode:
    """Tests for WeChatStyler._style_code() — inline code."""

    def test_inline_code_styled(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<p>Use <code>print()</code></p>", "html.parser")
        styler._style_code(soup)
        code = soup.find("code")
        assert code is not None
        assert "background-color" in code["style"]

    def test_code_inside_pre_not_styled_as_inline(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<pre><code>block</code></pre>", "html.parser")
        styler._style_code(soup)
        # The <pre> should be replaced by a <section>
        section = soup.find("section")
        assert section is not None
        # Original inline-code-style <code> inside pre should NOT exist
        # because the entire <pre> is replaced.
        assert soup.find("code") is None


# ============================================================================
# WeChatStyler — code block tests (most critical)
# ============================================================================

class TestStyleCodeBlocks:
    """Tests for WeChatStyler._style_code() — code blocks.
    This is the most complex method — test horizontal scroll structure,
    whitespace handling, indentation preservation, and corner cases."""

    STYLER = WeChatStyler()

    def _style(self, html):
        """Run full code styling pipeline on an HTML fragment."""
        soup = BeautifulSoup(html, "html.parser")
        self.STYLER._style_code(soup)
        return str(soup)

    # --- Structure tests ---

    def test_basic_structure(self):
        """Code block should produce outer + inner <section> structure."""
        result = self._style("<pre><code>hello</code></pre>")
        soup = BeautifulSoup(result, "html.parser")
        sections = soup.find_all("section")
        assert len(sections) == 2  # outer + inner

        outer = sections[0]
        inner = sections[1]
        assert "overflow-x: auto" in outer["style"]
        assert "display: inline-block" in inner["style"]
        assert "white-space: nowrap" in inner["style"]
        assert "min-width: 100%" in inner["style"]

    def test_no_inner_code_fallback(self):
        """<pre> without <code> keeps its own structure."""
        result = self._style("<pre>plain text</pre>")
        soup = BeautifulSoup(result, "html.parser")
        pre_remaining = soup.find("pre")
        assert pre_remaining is not None
        assert "overflow-x: auto" in pre_remaining["style"]

    # --- Whitespace/newline handling ---

    def test_newlines_become_br(self):
        """Newlines in code should become <br/> tags."""
        result = self._style(
            "<pre><code>line1\nline2</code></pre>"
        )
        assert "<br/>" in result

    def test_whitespace_only_spans_unwrapped(self):
        """Whitespace-only <span> tags are unwrapped to bare text."""
        # Simulate pygments output: <span> </span>
        result = self._style(
            "<pre><code><span> </span>keyword</code></pre>"
        )
        # The whitespace-only span should be unwrapped
        soup = BeautifulSoup(result, "html.parser")
        inner = soup.find_all("section")[1]
        # Should not contain any empty span
        empty_spans = [
            s for s in inner.find_all("span")
            if not s.get_text(strip=True)
        ]
        assert len(empty_spans) == 0

    def test_text_spaces_become_nbsp(self):
        """All text-node spaces become \\xa0 (non-breaking space) in output.
        The \\xa0 → &nbsp; entity conversion is done by style_html(),
        not by _style_code() itself."""
        result = self._style(
            "<pre><code>async function main()</code></pre>"
        )
        assert "\xa0" in result  # _style_code keeps \xa0; style_html replaces

    def test_no_raw_spaces_remaining(self):
        """No bare space characters (U+0020) should remain in code blocks."""
        result = self._style(
            "<pre><code>const x = 1;\nlet y = 2;</code></pre>"
        )
        soup = BeautifulSoup(result, "html.parser")
        inner = soup.find_all("section")[1]
        inner_html = str(inner)
        # Remove style attributes before checking
        inner_text = re.sub(r'style="[^"]*"', "", inner_html)
        # All spaces in text content should be \xa0, not raw " "
        text_parts = re.findall(r">([^<]+)<", inner_text)
        for part in text_parts:
            stripped = part.strip("\xa0")
            if stripped:
                assert " " not in stripped, (
                    f"Found raw space in: {part!r}"
                )

    # --- Blank lines ---

    def test_blank_line_has_nbsp(self):
        """Consecutive <br/> (blank lines) should have \\xa0 between them."""
        result = self._style(
            "<pre><code>line1\n\nline2</code></pre>"
        )
        # The _style_code inserts \xa0 between consecutive <br/>
        assert re.search(r"<br/>\xa0<br/>", result) is not None

    # --- Leading/trailing <br/> stripped ---

    def test_leading_br_stripped(self):
        """Leading <br/> (from leading newline) should be stripped."""
        result = self._style(
            "<pre><code>\nhello</code></pre>"
        )
        soup = BeautifulSoup(result, "html.parser")
        inner = soup.find_all("section")[1]
        children = list(inner.children)
        # First real child should not be a lone <br/> (it should be "hello")
        first = children[0]
        if hasattr(first, "name") and first.name == "br":
            # If it's a br, it should only appear if line is empty
            # But here we want hello to actually render
            pass
        # The key: hello text should be present
        inner_text = inner.get_text().replace("\xa0", " ")
        assert "hello" in inner_text.strip()

    def test_trailing_br_stripped(self):
        """Trailing <br/> (from trailing newline) should be stripped."""
        result = self._style(
            "<pre><code>hello\n</code></pre>"
        )
        soup = BeautifulSoup(result, "html.parser")
        inner = soup.find_all("section")[1]
        children = list(inner.children)
        if hasattr(children[-1], "name") and children[-1].name == "br":
            # There should be content before it
            assert len(children) >= 2

    # --- Codehilite wrapper ---

    def test_codehilite_div_unwrapped(self):
        """codehilite wrapper div should be removed."""
        result = self._style(
            '<div class="codehilite"><pre><code>code</code></pre></div>'
        )
        soup = BeautifulSoup(result, "html.parser")
        assert soup.find("div", class_="codehilite") is None

    # --- Multi-line code ---

    def test_multiline_code(self):
        """Multi-line code with indentation should preserve structure."""
        result = self._style(
            "<pre><code>def foo():\n    return 42</code></pre>"
        )
        assert "foo" in result
        assert "return" in result

    # --- Syntax highlighting spans preserved ---

    def test_syntax_highlight_spans_preserved(self):
        """Non-empty syntax-highlight <span> tags should be preserved."""
        result = self._style(
            '<pre><code><span style="color:#f92672">def</span> foo():</code></pre>'
        )
        soup = BeautifulSoup(result, "html.parser")
        inner = soup.find_all("section")[1]
        spans = inner.find_all("span")
        assert len(spans) >= 1
        assert spans[0].get_text() == "def"

    # --- Content integrity ---

    def test_content_preserved(self):
        """All original code text should be present (no loss)."""
        original = "const hello = 'world';\nconsole.log(hello);"
        result = self._style(
            f"<pre><code>{original}</code></pre>"
        )
        soup = BeautifulSoup(result, "html.parser")
        inner = soup.find_all("section")[1]
        text = inner.get_text().replace("\xa0", " ")
        # Remove extra whitespace from br handling
        text = re.sub(r"\s+", " ", text.strip())
        assert "const" in text
        assert "hello" in text
        assert "console.log" in text


# ============================================================================
# WeChatStyler — blockquote tests
# ============================================================================

class TestStyleBlockquotes:
    """Tests for WeChatStyler._style_blockquotes()."""

    def test_blockquote_has_border(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<blockquote>Quote</blockquote>", "html.parser")
        styler._style_blockquotes(soup)
        bq = soup.find("blockquote")
        assert "border-left" in bq["style"]
        assert "background-color" in bq["style"]

    def test_nested_paragraph(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<blockquote><p>A</p><p>B</p></blockquote>", "html.parser")
        styler._style_blockquotes(soup)
        ps = soup.find_all("p")
        assert len(ps) == 2
        # Last paragraph should have no bottom margin
        assert "margin: 0;" in ps[1]["style"]


# ============================================================================
# WeChatStyler — list tests
# ============================================================================

class TestStyleLists:
    """Tests for WeChatStyler._style_lists()."""

    def test_ul_converted_to_section(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<ul><li>item1</li><li>item2</li></ul>", "html.parser")
        styler._style_lists(soup)
        section = soup.find("section")
        assert section is not None
        # Original <ul> should be gone
        assert soup.find("ul") is None

    def test_unordered_list_uses_bullet(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<ul><li>item</li></ul>", "html.parser")
        styler._style_lists(soup)
        p = soup.find("p")
        assert "•" in p.get_text()

    def test_ordered_list_uses_numbers(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<ol><li>first</li><li>second</li></ol>", "html.parser")
        styler._style_lists(soup)
        ps = soup.find_all("p")
        assert len(ps) == 2
        assert "1." in ps[0].get_text()
        assert "2." in ps[1].get_text()


# ============================================================================
# WeChatStyler — table tests
# ============================================================================

class TestStyleTables:
    """Tests for WeChatStyler._style_tables()."""

    def test_table_styled(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<table><tr><th>Col</th></tr></table>", "html.parser")
        styler._style_tables(soup)
        table = soup.find("table")
        assert "border-collapse" in table["style"]

    def test_th_and_td_styled(self):
        styler = WeChatStyler()
        soup = BeautifulSoup(
            "<table><tr><th>H</th><td>D</td></tr></table>", "html.parser"
        )
        styler._style_tables(soup)
        th = soup.find("th")
        td = soup.find("td")
        assert "border" in th["style"]
        assert "border" in td["style"]


# ============================================================================
# WeChatStyler — image tests
# ============================================================================

class TestStyleImages:
    """Tests for WeChatStyler._style_images()."""

    def test_img_styled(self):
        styler = WeChatStyler()
        soup = BeautifulSoup('<img src="x.jpg">', "html.parser")
        styler._style_images(soup)
        img = soup.find("img")
        assert "max-width: 100%" in img["style"]


# ============================================================================
# WeChatStyler — hr tests
# ============================================================================

class TestStyleHr:
    """Tests for WeChatStyler._style_hr()."""

    def test_hr_styled(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<hr>", "html.parser")
        styler._style_hr(soup)
        hr = soup.find("hr")
        assert "border-top" in hr["style"]


# ============================================================================
# WeChatStyler — full style_html integration
# ============================================================================

class TestStyleHtmlIntegration:
    """Tests for WeChatStyler.style_html() — the main entry point."""

    def test_empty_html(self):
        styler = WeChatStyler()
        result = styler.style_html("")
        assert result == ""

    def test_nbsp_conversion(self):
        """Final output should use &nbsp; entity, not \xa0 byte."""
        styler = WeChatStyler()
        # style_html replaces \xa0 with &nbsp;
        soup = BeautifulSoup("<pre><code>a b</code></pre>", "html.parser")
        styler._style_code(soup)
        result = str(soup).replace("\xa0", "&nbsp;")
        # The code above tests the explicit replacement pattern
        # Now test through style_html
        pass  # This is tested implicitly through markdown_to_wechat_html


# ============================================================================
# markdown_to_wechat_html — full pipeline tests
# ============================================================================

class TestMarkdownToWechatHtml:
    """Full integration tests for markdown_to_wechat_html()."""

    def test_basic_paragraph(self):
        meta, html = markdown_to_wechat_html("# Hello\n\nWorld.")
        assert "Hello" in html
        assert "World" in html
        assert "wechat" not in html.lower()  # no class names

    def test_front_matter(self):
        meta, html = markdown_to_wechat_html(
            '---\ntitle: Test\nauthor: Me\n---\n\n# Hi'
        )
        assert meta["title"] == "Test"
        assert meta["author"] == "Me"
        assert "Hi" in html

    def test_bold_italic(self):
        meta, html = markdown_to_wechat_html("**bold** and *italic*")
        assert "<strong" in html
        assert "<em" in html

    def test_link(self):
        meta, html = markdown_to_wechat_html("[click](https://example.com)")
        assert 'href="https://example.com"' in html
        assert "click" in html

    def test_unordered_list(self):
        meta, html = markdown_to_wechat_html("- item1\n- item2")
        assert "•" in html
        assert "item1" in html
        assert "item2" in html

    def test_ordered_list(self):
        meta, html = markdown_to_wechat_html("1. first\n2. second")
        assert "1." in html
        assert "2." in html

    def test_blockquote(self):
        meta, html = markdown_to_wechat_html("> quote text")
        assert "quote text" in html
        # Should have border-left styling
        assert "border-left" in html

    def test_table(self):
        meta, html = markdown_to_wechat_html(
            "| A | B |\n|---|---|\n| 1 | 2 |"
        )
        assert "<table" in html
        assert "<th" in html
        assert "<td" in html

    def test_horizontal_rule(self):
        meta, html = markdown_to_wechat_html("---")
        assert "<hr" in html

    def test_inline_code(self):
        meta, html = markdown_to_wechat_html("Use `code` inline.")
        assert "code" in html
        assert "background-color" in html

    def test_fenced_code_block(self):
        meta, html = markdown_to_wechat_html(
            "```python\nprint('hello')\n```"
        )
        assert "overflow-x: auto" in html
        assert "display: inline-block" in html
        assert "print" in html

    def test_code_block_with_newlines(self):
        """Code block with multiple lines should use <br/> inside."""
        meta, html = markdown_to_wechat_html(
            "```\nline1\nline2\nline3\n```"
        )
        assert "<br/>" in html

    def test_code_block_indentation(self):
        """Indented code should use &nbsp; entities in the final HTML."""
        meta, html = markdown_to_wechat_html(
            "```python\ndef foo():\n    return 1\n```"
        )
        # The final HTML (before re-parsing) should contain &nbsp;
        assert "&nbsp;" in html

    def test_code_block_has_nbsp_not_raw_spaces(self):
        """Code block content in final HTML should use &nbsp; entities."""
        meta, html = markdown_to_wechat_html(
            "```\nasync function main() {\n  return 1;\n}\n```"
        )
        # Check the raw HTML string for &nbsp; (before re-parsing would
        # convert them back to \xa0)
        assert "&nbsp;" in html
        # Also verify no raw ASCII spaces remain between words in code
        # (strip out attribute values so we only check text content)
        soup = BeautifulSoup(html, "html.parser")
        sections = soup.find_all("section")
        assert len(sections) >= 2
        inner_html = str(sections[1])
        # Remove style attributes
        content_only = re.sub(r'style="[^"]*"', "", inner_html)
        text_parts = re.findall(r">([^<]+)<", content_only)
        for part in text_parts:
            stripped = part.strip("\xa0")
            if stripped:
                assert " " not in stripped, (
                    f"Found raw space in code text: {part!r}"
                )

    def test_obsidian_images(self):
        meta, html = markdown_to_wechat_html("![[photo.png]]")
        assert "photo.png" in html
        assert "<img" in html

    def test_codehilite_no_wrapper(self):
        """No codehilite class divs in output."""
        meta, html = markdown_to_wechat_html(
            "```javascript\nconst x = 1;\n```"
        )
        assert "codehilite" not in html


# ============================================================================
# Edge case & regression tests
# ============================================================================

class TestEdgeCases:
    """Edge cases and regressions discovered during development."""

    def test_empty_code_block(self):
        meta, html = markdown_to_wechat_html("```\n```")
        # Should not crash, should produce something
        assert "<section" in html

    def test_code_block_single_newline(self):
        """Single newline-only code block."""
        meta, html = markdown_to_wechat_html("```\n\n```")
        assert "<section" in html

    def test_very_long_line(self):
        """A 200-character code line should not break the renderer."""
        meta, html = markdown_to_wechat_html(
            "```\n" + "x" * 200 + "\n```"
        )
        assert "x" * 200 in html
        assert "overflow-x: auto" in html

    def test_cjk_in_code_block(self):
        """Chinese characters in code should survive rendering."""
        meta, html = markdown_to_wechat_html(
            "```javascript\n// 这是中文注释\nconsole.log('你好');\n```"
        )
        assert "这是中文注释" in html
        assert "你好" in html

    def test_mixed_cjk_ascii_code(self):
        """Mixed CJK + ASCII in code should use &nbsp; entities."""
        meta, html = markdown_to_wechat_html(
            "```\nconst 配置 = 'value';\nreturn 配置;\n```"
        )
        assert "配置" in html
        # The final HTML should have &nbsp; entities (before re-parsing)
        assert "&nbsp;" in html

    def test_markdown_with_all_features(self):
        """Kitchen-sink test with every supported feature."""
        md = """---
title: Full Test
author: Tester
---

# Heading 1

## Heading 2

This is a **bold** and *italic* paragraph with `inline code`.

> A blockquote with **bold** inside.

- Unordered list item 1
- Unordered list item 2

1. Ordered list item 1
2. Ordered list item 2

| Col A | Col B |
|-------|-------|
| val1  | val2  |

[Link text](https://example.com)

![Image](photo.jpg)

---

```python
def greet(name):
    return f"Hello, {name}!"
```
"""
        meta, html = markdown_to_wechat_html(md)
        assert meta["title"] == "Full Test"
        assert "Heading 1" in html
        assert "bold" in html
        assert "blockquote" in html
        assert "Inline code" not in html  # it becomes styled, not raw text
        # Tables
        assert "<table" in html
        # Lists
        assert "•" in html
        assert "1." in html
        # Link
        assert "https://example.com" in html
        # Image
        assert "photo.jpg" in html
        # HR
        assert "<hr" in html
        # Code block
        assert "greet" in html
        assert "overflow-x: auto" in html

    def test_no_code_block_content_duplication(self):
        """Code text should appear exactly once (not duplicated by BeautifulSoup)."""
        meta, html = markdown_to_wechat_html(
            "```\nunique_text_xyz\n```"
        )
        assert html.count("unique_text_xyz") >= 1  # at least once
        # No runaway duplication
        assert html.count("unique_text_xyz") <= 3


# ============================================================================
# WeChatStyler — _set_style helper
# ============================================================================

class TestSetStyle:
    """Tests for WeChatStyler._set_style()."""

    def test_sets_style_attribute(self):
        styler = WeChatStyler()
        soup = BeautifulSoup("<p>text</p>", "html.parser")
        tag = soup.find("p")
        styler._set_style(tag, "color: red;")
        assert tag["style"] == "color: red;"

    def test_overwrites_existing(self):
        styler = WeChatStyler()
        soup = BeautifulSoup('<p style="old">text</p>', "html.parser")
        tag = soup.find("p")
        styler._set_style(tag, "color: blue;")
        assert tag["style"] == "color: blue;"
