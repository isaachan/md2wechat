#!/usr/bin/env python3
"""
md2wechat — Markdown -> WeChat Official Account (公众号) article automation tool.

Usage:
  python md2wechat.py preview  <article.md> [-o preview.html]
  python md2wechat.py draft    <article.md> [--config config.json] [--cover cover.jpg] [--author NAME]
  python md2wechat.py publish  <article.md> [--config config.json] [--cover cover.jpg] [--author NAME]

Modes:
  preview   Convert Markdown to WeChat-styled HTML, save locally for visual check.
  draft     Upload images, create a draft in the WeChat draft box (草稿箱).
  publish   Create draft AND submit it for publishing (发布).
"""

import argparse
import hashlib
import io
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, NavigableString
import markdown
from PIL import Image

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

WECHAT_API_BASE = "https://api.weixin.qq.com/cgi-bin"

# Color palette — clean, modern, readable on mobile
COLOR_TEXT = "#333333"
COLOR_HEADING = "#1a1a1a"
COLOR_LINK = "#576b95"
COLOR_QUOTE_BG = "#f7f7f7"
COLOR_QUOTE_BORDER = "#dddddd"
COLOR_CODE_BG = "#fff5f5"
COLOR_CODE_TEXT = "#c7254e"
COLOR_PRE_BG = "#2d2d2d"
COLOR_PRE_TEXT = "#cccccc"
COLOR_HR = "#dddddd"
COLOR_TABLE_BORDER = "#e0e0e0"
COLOR_TABLE_HEAD_BG = "#f2f2f2"

DEFAULT_CONFIG = {
    "app_id": "",
    "app_secret": "",
    "token_cache": ".wechat_token_cache.json",
    "default_author": "",
    "auto_resize_images": True,
}

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logger = logging.getLogger("md2wechat")


# ---------------------------------------------------------------------------
# Markdown front-matter parser
# ---------------------------------------------------------------------------

def parse_front_matter(text: str) -> tuple[dict, str]:
    """Parse simple YAML-like front matter (--- delimited) from Markdown text.

    Returns (metadata_dict, body_text).
    Only supports simple key: value lines.
    """
    if not text.startswith("---"):
        return {}, text

    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text

    meta = {}
    for line in parts[1].strip().splitlines():
        if ":" in line:
            key, _, val = line.partition(":")
            meta[key.strip()] = val.strip().strip('"').strip("'")

    return meta, parts[2].lstrip("\n")


# ---------------------------------------------------------------------------
# Obsidian image conversion
# ---------------------------------------------------------------------------

def convert_obsidian_images(text: str) -> str:
    """Convert Obsidian-style image embeds (![[filename]]) to Markdown img tags.

    Handles:
      ![[image.png]]          -> ![image.png](image.png)
      ![[image.png|100]]      -> ![image.png](image.png)  (width stripped)
      ![[folder/image.jpg]]   -> ![image.jpg](folder/image.jpg)
    """

    def _replacer(m: re.Match) -> str:
        filename = m.group(1)
        if "|" in filename:
            filename = filename.split("|")[0]
        alt = filename.split("/")[-1]
        return f"![{alt}]({filename})"

    return re.sub(r'!\[\[([^\]]+)\]\]', _replacer, text)


# ---------------------------------------------------------------------------
# Text truncation (UTF-8 safe)
# ---------------------------------------------------------------------------

def truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate text so its UTF-8 byte length does not exceed max_bytes.

    Uses binary search to find the longest valid prefix that fits within
    max_bytes without splitting a multi-byte character.
    """
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text

    # Binary search for the longest valid prefix
    lo, hi = 0, max_bytes
    while lo < hi:
        mid = (lo + hi + 1) // 2
        try:
            encoded[:mid].decode("utf-8")
            lo = mid
        except UnicodeDecodeError:
            hi = mid - 1

    return encoded[:lo].decode("utf-8")


# ---------------------------------------------------------------------------
# Markdown -> WeChat HTML conversion
# ---------------------------------------------------------------------------

class WeChatStyler:
    """Convert generic HTML (from markdown lib) to WeChat-compatible HTML
    with all styles inlined (WeChat strips <style> and class attributes).
    """

    def style_html(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        self._style_headings(soup)
        self._style_paragraphs(soup)
        self._style_links(soup)
        self._style_bold_italic(soup)
        self._style_code(soup)
        self._style_blockquotes(soup)
        self._style_lists(soup)
        self._style_tables(soup)
        self._style_images(soup)
        self._style_hr(soup)
        return str(soup).replace("\xa0", "&nbsp;")

    # -- individual element stylers ----------------------------------------

    def _style_headings(self, soup: BeautifulSoup) -> None:
        sizes = {"h1": "24px", "h2": "20px", "h3": "18px",
                 "h4": "16px", "h5": "15px", "h6": "14px"}
        for tag_name, size in sizes.items():
            for tag in soup.find_all(tag_name):
                tag["style"] = (
                    f"margin: 24px 0 12px 0; "
                    f"font-size: {size}; "
                    f"font-weight: bold; "
                    f"color: {COLOR_HEADING}; "
                    f"line-height: 1.4;"
                )

    def _style_paragraphs(self, soup: BeautifulSoup) -> None:
        for tag in soup.find_all("p"):
            tag["style"] = (
                f"margin: 0 0 15px 0; "
                f"font-size: 15px; "
                f"color: {COLOR_TEXT}; "
                f"line-height: 1.8; "
                f"letter-spacing: 0.5px;"
            )

    def _style_links(self, soup: BeautifulSoup) -> None:
        for tag in soup.find_all("a"):
            tag["style"] = (
                f"color: {COLOR_LINK}; "
                f"text-decoration: none; "
                f"border-bottom: 1px solid {COLOR_LINK};"
            )

    def _style_bold_italic(self, soup: BeautifulSoup) -> None:
        for tag in soup.find_all("strong"):
            tag["style"] = "font-weight: bold; color: #1a1a1a;"
        for tag in soup.find_all("em"):
            tag["style"] = "font-style: italic;"

    # -- code blocks ---------------------------------------------------

    def _style_code(self, soup: BeautifulSoup) -> None:
        """Style inline code and code blocks for WeChat compatibility."""
        self._style_inline_code(soup)
        self._style_code_blocks(soup)
        # Unwrap codehilite wrapper divs (their bg conflicts with our section)
        for div in soup.find_all("div", class_="codehilite"):
            div.unwrap()

    def _style_inline_code(self, soup: BeautifulSoup) -> None:
        for tag in soup.find_all("code"):
            if tag.parent and tag.parent.name == "pre":
                continue
            tag["style"] = (
                f"background-color: {COLOR_CODE_BG}; "
                f"color: {COLOR_CODE_TEXT}; "
                f"padding: 2px 6px; "
                f"border-radius: 3px; "
                f"font-size: 13px; "
                f"font-family: Menlo, Monaco, 'Courier New', monospace;"
            )

    def _style_code_blocks(self, soup: BeautifulSoup) -> None:
        """Convert <pre><code>...</code></pre> to a two-layer <section> structure
        that supports horizontal scrolling in WeChat.

        WeChat constraints:
          - Strips whitespace inside <pre>
          - Strips <span> tags that contain ONLY whitespace
          - Keeps &nbsp; entities and CSS overflow-x / display:inline-block

        Strategy:
          1. Serialize <pre> to string, replace \n with <br/>
          2. Unwrap whitespace-only <span> tags
          3. Replace ALL text-node spaces with \\xa0 (→ &nbsp; in output)
          4. Wrap in inner <section display:inline-block; white-space:nowrap>
          5. Wrap inner section in outer <section overflow-x:auto>
        """
        for pre_tag in list(soup.find_all("pre")):
            result = self._convert_pre_to_scrollable_section(pre_tag, soup)
            if result:
                pre_tag.replace_with(result)

    def _convert_pre_to_scrollable_section(
        self, pre_tag: BeautifulSoup, soup: BeautifulSoup
    ) -> BeautifulSoup:
        """Convert a single <pre> tag to the two-layer scrollable section.

        Returns the new container <section>, or None if conversion fails.
        """
        # Serialize and replace newlines with <br/>
        raw = str(pre_tag).replace("\n", "<br/>").replace("\r", "")
        temp = BeautifulSoup(raw, "html.parser")
        temp_pre = temp.find("pre")
        if not temp_pre:
            return None

        temp_code = temp_pre.find("code")
        if not temp_code:
            # No <code> inside <pre> — style <pre> directly (rare case)
            temp_pre["style"] = self._code_block_container_style()
            return temp_pre

        # Unwrap whitespace-only <span> tags (WeChat strips them)
        for span in temp_code.find_all("span"):
            if not span.get_text(strip=True):
                span.unwrap()

        # Replace ALL text-node spaces with \xa0 (survives WeChat as &nbsp;)
        for text_node in list(temp_code.find_all(string=True)):
            text = str(text_node)
            if " " in text:
                text_node.replace_with(NavigableString(text.replace(" ", "\xa0")))

        # Strip leading/trailing <br/> (from trailing newlines in the code)
        self._strip_edge_brs(temp_code)

        # Build inner section (inline-block, nowrap)
        inner = self._build_inner_section(temp_code)

        # Ensure blank lines (consecutive <br/>) have visible height
        self._fix_blank_lines(inner)

        # Build outer scrollable container
        container = soup.new_tag("section")
        container["style"] = self._code_block_container_style()
        container.append(inner)

        return container

    def _strip_edge_brs(self, tag: BeautifulSoup) -> None:
        """Remove leading and trailing <br/> tags from a tag's contents."""
        while tag.contents and getattr(tag.contents[0], "name", None) == "br":
            tag.contents[0].extract()
        while tag.contents and getattr(tag.contents[-1], "name", None) == "br":
            tag.contents[-1].extract()

    def _build_inner_section(self, code_tag: BeautifulSoup) -> BeautifulSoup:
        """Build the inner <section> that holds the code content.

        display:inline-block makes it shrink to fit the longest line.
        white-space:nowrap prevents wrapping.
        min-width:100% keeps short code blocks full-width.
        """
        inner = BeautifulSoup("", "html.parser").new_tag("section")
        inner["style"] = (
            "display: inline-block; "
            "white-space: nowrap; "
            "min-width: 100%; "
        )
        for child in list(code_tag.children):
            inner.append(child)
        return inner

    def _fix_blank_lines(self, inner: BeautifulSoup) -> None:
        """Insert \\xa0 between consecutive <br/> tags so blank lines have height."""
        children = list(inner.children)
        for i in range(len(children) - 1, 0, -1):
            cur_is_br = getattr(children[i], "name", None) == "br"
            prev_is_br = getattr(children[i - 1], "name", None) == "br"
            if prev_is_br and cur_is_br:
                inner.insert(i, NavigableString("\xa0"))

    def _code_block_container_style(self) -> str:
        return (
            f"background-color: {COLOR_PRE_BG}; "
            f"color: {COLOR_PRE_TEXT}; "
            f"padding: 16px; border-radius: 5px; "
            f"margin: 15px 0; "
            f"font-size: 13px; line-height: 1.6; "
            f"font-family: Menlo, Monaco, 'Courier New', monospace; "
            f"overflow-x: auto; "
            f"-webkit-overflow-scrolling: touch; "
        )

    # -- blockquotes ---------------------------------------------------

    def _style_blockquotes(self, soup: BeautifulSoup) -> None:
        for tag in soup.find_all("blockquote"):
            tag["style"] = (
                f"margin: 15px 0; "
                f"padding: 12px 16px; "
                f"background-color: {COLOR_QUOTE_BG}; "
                f"border-left: 3px solid {COLOR_QUOTE_BORDER}; "
                f"color: #888; "
                f"font-size: 14px; "
                f"line-height: 1.7;"
            )
            ps = tag.find_all("p")
            for i, p in enumerate(ps):
                if i == len(ps) - 1:
                    p["style"] = (
                        f"margin: 0; "
                        f"font-size: 14px; "
                        f"color: #666; "
                        f"line-height: 1.7;"
                    )
                else:
                    p["style"] = (
                        f"margin: 0 0 8px 0; "
                        f"font-size: 14px; "
                        f"color: #666; "
                        f"line-height: 1.7;"
                    )

    # -- lists ---------------------------------------------------------

    def _style_lists(self, soup: BeautifulSoup) -> None:
        """Convert <ul>/<ol> to <section> of <p> tags.

        WeChat's renderer inserts phantom empty items between real <li> elements.
        Manual <p> tags with bullet/number prefixes are the workaround.
        """
        p_style_common = (
            f"margin: 0 0 6px 0; "
            f"padding-left: 24px; "
            f"font-size: 15px; "
            f"color: {COLOR_TEXT}; "
            f"line-height: 1.8; "
            f"letter-spacing: 0.5px; "
            f"text-indent: -24px; "
        )
        prefix_style = "font-weight: bold; color: #1a1a1a; margin-right: 8px;"

        for list_tag in list(soup.find_all(["ol", "ul"])):
            container = soup.new_tag("section")
            container["style"] = "margin: 0 0 15px 0;"
            is_ordered = list_tag.name == "ol"

            for idx, li in enumerate(list_tag.find_all("li"), 1):
                p = soup.new_tag("p")
                p["style"] = p_style_common

                prefix = soup.new_tag("strong")
                prefix["style"] = prefix_style
                prefix.string = f"{idx}. " if is_ordered else "• "
                p.append(prefix)

                for child in list(li.children):
                    p.append(child.extract())
                container.append(p)

            list_tag.replace_with(container)

    # -- tables, images, hr -------------------------------------------

    def _style_tables(self, soup: BeautifulSoup) -> None:
        for tag in soup.find_all("table"):
            tag["style"] = (
                f"width: 100%; "
                f"border-collapse: collapse; "
                f"margin: 15px 0; "
                f"font-size: 14px;"
            )
            for th in tag.find_all("th"):
                th["style"] = (
                    f"border: 1px solid {COLOR_TABLE_BORDER}; "
                    f"padding: 8px 12px; "
                    f"background-color: {COLOR_TABLE_HEAD_BG}; "
                    f"font-weight: bold; "
                    f"text-align: left;"
                )
            for td in tag.find_all("td"):
                td["style"] = (
                    f"border: 1px solid {COLOR_TABLE_BORDER}; "
                    f"padding: 8px 12px; "
                    f"text-align: left;"
                )

    def _style_images(self, soup: BeautifulSoup) -> None:
        for tag in soup.find_all("img"):
            tag["style"] = (
                "max-width: 100%; "
                "height: auto; "
                "display: block; "
                "margin: 15px auto; "
                "border-radius: 4px;"
            )

    def _style_hr(self, soup: BeautifulSoup) -> None:
        for tag in soup.find_all("hr"):
            tag["style"] = (
                f"border: none; "
                f"border-top: 1px solid {COLOR_HR}; "
                f"margin: 20px 0;"
            )


def markdown_to_wechat_html(md_text: str) -> tuple[dict, str]:
    """Convert Markdown text to WeChat-compatible styled HTML.

    Returns (front_matter_dict, styled_html_string).
    """
    meta, body = parse_front_matter(md_text)
    body = convert_obsidian_images(body)

    md = markdown.Markdown(extensions=[
        "extra",
        "codehilite",
        "toc",
        "sane_lists",
        "nl2br",
    ], extension_configs={
        "codehilite": {
            "noclasses": True,
            "pygments_style": "monokai",
        }
    })

    html = md.convert(body)
    styled_html = WeChatStyler().style_html(html)
    return meta, styled_html


# ---------------------------------------------------------------------------
# Image extraction & processing
# ---------------------------------------------------------------------------

def extract_images(html: str) -> list[str]:
    """Return list of image src values from HTML."""
    soup = BeautifulSoup(html, "html.parser")
    return [img.get("src", "") for img in soup.find_all("img") if img.get("src")]


def download_image(url: str, timeout: int = 30) -> tuple[bytes, str]:
    """Download image from URL, return (bytes, content_type)."""
    resp = requests.get(url, timeout=timeout, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
    })
    resp.raise_for_status()
    return resp.content, resp.headers.get("Content-Type", "image/jpeg")


def load_local_image(path: str) -> bytes:
    """Load image from local file path, return bytes."""
    with open(path, "rb") as f:
        return f.read()


def resize_image_if_needed(
    image_bytes: bytes, max_size_bytes: int = 1024 * 1024
) -> bytes:
    """If image is larger than max_size_bytes, resize/compress it.

    Uses PIL to re-encode at lower quality until under the limit.
    Returns bytes (JPEG format).
    """
    if len(image_bytes) <= max_size_bytes:
        return image_bytes

    img = Image.open(io.BytesIO(image_bytes))
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")

    for quality in [85, 75, 65, 50, 35]:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_size_bytes:
            return data

    # Still too large — shrink dimensions
    while True:
        w, h = img.size
        img = img.resize((w // 2, h // 2), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=60, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_size_bytes or w < 200:
            return data


def get_image_format(image_bytes: bytes) -> str:
    """Detect image format from bytes, return file extension (without dot)."""
    img = Image.open(io.BytesIO(image_bytes))
    fmt = (img.format or "JPEG").upper()
    return {"JPEG": "jpg", "PNG": "png", "GIF": "gif"}.get(fmt, "jpg")


def get_image_metadata(image_bytes: bytes) -> tuple[str, int, int]:
    """Return (format, width, height) for image bytes."""
    img = Image.open(io.BytesIO(image_bytes))
    fmt = (img.format or "JPEG").upper()
    width, height = img.size
    return fmt, width, height


# ---------------------------------------------------------------------------
# WeChat API Client
# ---------------------------------------------------------------------------

class WeChatClient:
    """Thin wrapper around WeChat Official Account APIs."""

    def __init__(
        self, app_id: str, app_secret: str, token_cache_path: Optional[str] = None
    ) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self.token_cache_path = token_cache_path
        self._token: Optional[str] = None
        self._token_expires: float = 0

    # -- access token -------------------------------------------------

    def get_access_token(self) -> str:
        """Get access_token, using in-memory and file cache if available."""
        if self._token and time.time() < self._token_expires - 300:
            return self._token

        if self.token_cache_path and os.path.exists(self.token_cache_path):
            try:
                with open(self.token_cache_path) as f:
                    data = json.load(f)
                if data.get("expires_at", 0) > time.time() + 300:
                    self._token = data["access_token"]
                    self._token_expires = data["expires_at"]
                    return self._token
            except (json.JSONDecodeError, KeyError):
                pass

        resp = requests.post(
            f"{WECHAT_API_BASE}/stable_token",
            json={
                "grant_type": "client_credential",
                "appid": self.app_id,
                "secret": self.app_secret,
            },
            timeout=10,
        )
        data = resp.json()

        if "access_token" not in data:
            raise RuntimeError(
                f"Failed to get access_token: [{data.get('errcode')}] "
                f"{data.get('errmsg', 'unknown error')}"
            )

        self._token = data["access_token"]
        self._token_expires = time.time() + data.get("expires_in", 7200)

        if self.token_cache_path:
            with open(self.token_cache_path, "w") as f:
                json.dump({
                    "access_token": self._token,
                    "expires_at": self._token_expires,
                }, f)

        return self._token

    # -- image upload -------------------------------------------------

    def upload_content_image(self, image_bytes: bytes) -> str:
        """Upload image for use inside article content.

        API: POST /cgi-bin/media/uploadimg
        Limit: jpg/png only, <1MB
        Returns WeChat URL for <img src>.
        """
        token = self.get_access_token()
        image_bytes = resize_image_if_needed(image_bytes)
        ext = get_image_format(image_bytes)
        files = {"media": (f"image.{ext}", image_bytes, f"image/{ext}")}
        resp = requests.post(
            f"{WECHAT_API_BASE}/media/uploadimg?access_token={token}",
            files=files,
            timeout=30,
        )
        data = resp.json()

        if "url" not in data:
            raise RuntimeError(
                f"upload_content_image failed: [{data.get('errcode')}] "
                f"{data.get('errmsg')}"
            )
        return data["url"]

    def upload_permanent_material(self, image_bytes: bytes) -> tuple[str, str]:
        """Upload image as permanent material (for cover/thumbnail).

        API: POST /cgi-bin/material/add_material?type=image
        Limit: bmp/png/jpeg/jpg/gif, <10MB
        Returns (media_id, url).
        """
        token = self.get_access_token()
        ext = get_image_format(image_bytes)
        files = {"media": (f"cover.{ext}", image_bytes, f"image/{ext}")}
        resp = requests.post(
            f"{WECHAT_API_BASE}/material/add_material"
            f"?access_token={token}&type=image",
            files=files,
            timeout=30,
        )
        data = resp.json()

        if "media_id" not in data:
            raise RuntimeError(
                f"upload_permanent_material failed: [{data.get('errcode')}] "
                f"{data.get('errmsg')}"
            )
        return data["media_id"], data.get("url", "")

    # -- draft management ----------------------------------------------

    def add_draft(self, article: dict) -> str:
        """Create a draft in the WeChat draft box. Returns media_id."""
        token = self.get_access_token()
        payload = {
            "articles": [{
                "article_type": "news",
                "title": article["title"],
                "content": article["content"],
                "thumb_media_id": article["thumb_media_id"],
                "author": article.get("author", ""),
                "digest": article.get("digest", ""),
                "content_source_url": article.get("content_source_url", ""),
                "need_open_comment": article.get("need_open_comment", 0),
                "only_fans_can_comment": article.get("only_fans_can_comment", 0),
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        resp = requests.post(
            f"{WECHAT_API_BASE}/draft/add?access_token={token}",
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=30,
        )
        data = resp.json()

        if "media_id" not in data:
            raise RuntimeError(
                f"add_draft failed: [{data.get('errcode')}] "
                f"{data.get('errmsg')}"
            )
        return data["media_id"]

    # -- publishing ---------------------------------------------------

    def publish(self, media_id: str) -> str:
        """Submit a draft for publishing. Returns publish_id (async task ID)."""
        token = self.get_access_token()
        resp = requests.post(
            f"{WECHAT_API_BASE}/freepublish/submit?access_token={token}",
            json={"media_id": media_id},
            timeout=30,
        )
        data = resp.json()

        if data.get("errcode", -1) != 0:
            raise RuntimeError(
                f"publish failed: [{data.get('errcode')}] "
                f"{data.get('errmsg')}"
            )
        return data.get("publish_id", "")

    def get_publish_status(self, publish_id: str) -> dict:
        """Check the status of a publish task."""
        token = self.get_access_token()
        resp = requests.post(
            f"{WECHAT_API_BASE}/freepublish/get?access_token={token}",
            json={"publish_id": publish_id},
            timeout=10,
        )
        return resp.json()


# ---------------------------------------------------------------------------
# Image upload orchestration
# ---------------------------------------------------------------------------

def process_and_upload_images(
    html: str, client: WeChatClient, base_dir: str, auto_resize: bool = True
) -> str:
    """Find all <img> in HTML, upload to WeChat, replace src with WeChat URLs.

    - Local images (relative path or absolute) are loaded from disk.
    - Remote images (http/https) are downloaded.
    - Already-uploaded images (mmbiz.qpic.cn) are skipped.
    - Same src is uploaded only once (dedup via cache).

    Returns updated HTML with WeChat URLs.
    """
    soup = BeautifulSoup(html, "html.parser")
    uploaded_cache: dict[str, str] = {}

    for img in soup.find_all("img"):
        src = img.get("src", "")
        if not src or "mmbiz.qpic.cn" in src:
            continue

        if src in uploaded_cache:
            img["src"] = uploaded_cache[src]
            continue

        try:
            if src.startswith(("http://", "https://")):
                logger.info("Downloading remote image: %s...", src[:60])
                image_bytes, _ = download_image(src)
            else:
                local_path = src if os.path.isabs(src) else os.path.join(base_dir, src)
                if not os.path.exists(local_path):
                    logger.warning("Image file not found, skipping: %s", src)
                    continue
                logger.info("Loading local image: %s", src)
                image_bytes = load_local_image(local_path)

            if auto_resize:
                image_bytes = resize_image_if_needed(image_bytes)

            wechat_url = client.upload_content_image(image_bytes)
            logger.info("Uploaded image -> %s...", wechat_url[:60])
            image_format, width, height = get_image_metadata(image_bytes)
            secure_url = wechat_url.replace("http://", "https://", 1)
            img["src"] = secure_url
            img["data-src"] = secure_url
            img["data-type"] = image_format.lower()
            img["data-w"] = str(width)
            if width > 0:
                img["data-ratio"] = f"{height / width:.6f}".rstrip("0").rstrip(".")
            uploaded_cache[src] = wechat_url

        except Exception as e:
            logger.error("Failed to upload image %s: %s", src[:60], e)

    return str(soup)


# ---------------------------------------------------------------------------
# Preview HTML wrapper
# ---------------------------------------------------------------------------

PREVIEW_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title} - Preview</title>
<style>
  body {{
    background: #f5f5f5;
    margin: 0;
    padding: 20px;
  }}
  .wechat-preview {{
    max-width: 420px;
    margin: 0 auto;
    background: #fff;
    padding: 20px;
    min-height: 600px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    border-radius: 8px;
  }}
  .preview-label {{
    max-width: 420px;
    margin: 0 auto 12px;
    color: #999;
    font-size: 12px;
    font-family: -apple-system, sans-serif;
  }}
</style>
</head>
<body>
<div class="preview-label">WeChat Article Preview (mobile width simulation)</div>
<div class="wechat-preview">
{content}
</div>
</body>
</html>"""


def generate_preview_html(title: str, content_html: str) -> str:
    return PREVIEW_TEMPLATE.format(title=title, content=content_html)


# ---------------------------------------------------------------------------
# Main orchestration helpers
# ---------------------------------------------------------------------------

def load_config(config_path: Optional[str]) -> dict:
    """Load config from JSON file, merge with defaults."""
    config = dict(DEFAULT_CONFIG)
    if config_path and os.path.exists(config_path):
        with open(config_path) as f:
            config.update(json.load(f))
    return config


def derive_title_from_markdown(md_text: str) -> str:
    """Extract title from front matter, first H1, or first non-empty line."""
    meta, body = parse_front_matter(md_text)
    if "title" in meta:
        return meta["title"]
    for line in body.strip().splitlines():
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip()
        if line and not line.startswith("#"):
            return line[:32]
    return "Untitled"


def derive_digest_from_html(html: str, max_bytes: int = 54) -> str:
    """Extract plain text from HTML as digest, truncated to max_bytes UTF-8.

    WeChat digest limit is 64 bytes. Using 54 to leave headroom.
    """
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(separator=" ", strip=True)
    text = re.sub(r"\s+", " ", text)
    return truncate_utf8(text, max_bytes)


def _resolve_cover(
    html: str, args, meta: dict, base_dir: str, client: WeChatClient
) -> str:
    """Resolve cover image and return thumb_media_id.

    Priority:
    1. --cover CLI arg
    2. cover field in front matter
    3. First image in content (download + re-upload as permanent material)
    """
    cover_path = args.cover or meta.get("cover")

    if cover_path:
        if not os.path.isabs(cover_path):
            cover_path = os.path.join(base_dir, cover_path)
        cover_bytes = load_local_image(cover_path)
        cover_bytes = resize_image_if_needed(cover_bytes, 10 * 1024 * 1024)
        thumb_media_id, _ = client.upload_permanent_material(cover_bytes)
        logger.info("Cover media_id: %s", thumb_media_id)
        return thumb_media_id

    # No cover specified — try first content image (uses uploaded WeChat URLs)
    logger.warning("No cover image specified. Using first content image as cover.")
    soup = BeautifulSoup(html, "html.parser")
    first_img = soup.find("img")
    if first_img and first_img.get("src"):
        try:
            img_bytes, _ = download_image(first_img["src"])
            thumb_media_id, _ = client.upload_permanent_material(img_bytes)
            logger.info("Cover (from content) media_id: %s", thumb_media_id)
            return thumb_media_id
        except Exception as e:
            logger.error("Could not use content image as cover: %s", e)

    logger.error(
        "No images found in content and no cover specified. "
        "Please provide --cover <image.jpg>"
    )
    sys.exit(1)


# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------

def cmd_preview(args: argparse.Namespace) -> str:
    """Generate local HTML preview, return output path."""
    md_path = args.article
    with open(md_path, "r", encoding="utf-8") as f:
        md_text = f.read()

    meta, html = markdown_to_wechat_html(md_text)
    title = args.title or meta.get("title") or derive_title_from_markdown(md_text)

    preview = generate_preview_html(title, html)
    output_path = args.output or md_path.rsplit(".", 1)[0] + "_preview.html"
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(preview)

    logger.info("Preview saved to: %s", output_path)
    logger.info("Title: %s", title)
    return output_path


def cmd_draft(args: argparse.Namespace, publish: bool = False) -> str:
    """Create draft (and optionally publish) via WeChat API. Returns media_id."""
    config = load_config(args.config)

    if not config["app_id"] or not config["app_secret"]:
        logger.error(
            "app_id and app_secret are required. "
            "Create config.json with: %s",
            json.dumps({"app_id": "YOUR_APPID", "app_secret": "YOUR_SECRET"}, indent=2)
        )
        sys.exit(1)

    md_path = args.article
    base_dir = os.path.dirname(os.path.abspath(md_path))
    with open(md_path, "r", encoding="utf-8") as f:
        md_text = f.read()

    meta, html = markdown_to_wechat_html(md_text)

    # Build article metadata
    title = args.title or meta.get("title") or derive_title_from_markdown(md_text)
    title = title.strip()
    title_bytes = len(title.encode("utf-8"))
    if title_bytes > 64:
        logger.warning(
            "Title is %d bytes (limit: 64) — API may reject it.", title_bytes
        )
    author = args.author or meta.get("author") or config.get("default_author", "")
    digest = meta.get("digest") or derive_digest_from_html(html)

    logger.info("Title:  %s (%d bytes)", title, title_bytes)
    logger.info("Author: %s", author)
    logger.info("Digest: %s...", digest[:50])

    # Initialize client
    client = WeChatClient(
        config["app_id"], config["app_secret"],
        config.get("token_cache", ".wechat_token_cache.json")
    )

    # Step 1: Get access token
    print("\n[1/4] Getting access token...")
    token = client.get_access_token()
    print(f"  Token: {token[:20]}... (expires in ~2h)")

    # Step 2: Upload content images
    print("\n[2/4] Uploading content images...")
    auto_resize = config.get("auto_resize_images", True)
    html = process_and_upload_images(html, client, base_dir, auto_resize)

    # Step 3: Upload cover & create draft
    print("\n[3/4] Uploading cover image & creating draft...")
    thumb_media_id = _resolve_cover(html, args, meta, base_dir, client)

    article = {
        "title": title,
        "content": html,
        "thumb_media_id": thumb_media_id,
        "author": author,
        "digest": digest,
        "content_source_url": meta.get("content_source_url", ""),
        "need_open_comment": int(meta.get("need_open_comment", 0)),
    }

    draft_media_id = client.add_draft(article)
    print(f"  Draft created! media_id: {draft_media_id}")
    print("\n  >> Check your draft box at: https://mp.weixin.qq.com")
    print("     草稿箱 -> 找到草稿 -> 可以编辑/预览/发布")

    # Step 4: Publish (optional)
    if publish:
        print("\n[4/4] Submitting for publish...")
        publish_id = client.publish(draft_media_id)
        print(f"  Publish submitted! publish_id: {publish_id}")
        print("  (Publishing is async — check status in your WeChat admin panel)")
    else:
        print("\n[4/4] Skipped publish (draft only). Use 'publish' command to publish.")

    return draft_media_id


# ---------------------------------------------------------------------------
# CLI setup
# ---------------------------------------------------------------------------

def _add_common_draft_args(parser: argparse.ArgumentParser) -> None:
    """Add arguments shared by 'draft' and 'publish' subcommands."""
    parser.add_argument("article", help="Path to Markdown file")
    parser.add_argument("--config", help="Path to config.json (default: ./config.json)")
    parser.add_argument("--cover", help="Path to cover image")
    parser.add_argument("--author", help="Override author name")
    parser.add_argument("--title", help="Override article title")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(message)s",
    )

    parser = argparse.ArgumentParser(
        prog="md2wechat",
        description="Convert Markdown to WeChat Official Account articles.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Preview locally (no API needed)
  python md2wechat.py preview article.md -o preview.html

  # Create draft in WeChat draft box
  python md2wechat.py draft article.md --cover cover.jpg --author "张三"

  # Create draft AND publish
  python md2wechat.py publish article.md --cover cover.jpg --author "张三"
        """,
    )

    subparsers = parser.add_subparsers(dest="mode", help="Operation mode")

    # preview
    p_preview = subparsers.add_parser("preview", help="Generate local HTML preview")
    p_preview.add_argument("article", help="Path to Markdown file")
    p_preview.add_argument("-o", "--output", help="Output HTML path (default: <article>_preview.html)")
    p_preview.add_argument("--title", help="Override article title")

    # draft
    p_draft = subparsers.add_parser("draft", help="Create draft in WeChat draft box")
    _add_common_draft_args(p_draft)

    # publish
    p_publish = subparsers.add_parser("publish", help="Create draft AND publish")
    _add_common_draft_args(p_publish)

    args = parser.parse_args()

    if args.mode == "preview":
        cmd_preview(args)
    elif args.mode == "draft":
        cmd_draft(args, publish=False)
    elif args.mode == "publish":
        cmd_draft(args, publish=True)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
