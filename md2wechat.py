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
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, NavigableString
import markdown
from PIL import Image

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_CONFIG = {
    "app_id": "",
    "app_secret": "",
    # Optional: cache token here so you don't hit the rate limit between runs
    "token_cache": ".wechat_token_cache.json",
    # Default article metadata (can be overridden via CLI flags or front-matter)
    "default_author": "",
    # If true, images larger than 1 MB are automatically resized before upload
    "auto_resize_images": True,
}

WECHAT_API_BASE = "https://api.weixin.qq.com/cgi-bin"


# ---------------------------------------------------------------------------
# Markdown front-matter parser
# ---------------------------------------------------------------------------

def parse_front_matter(text):
    """Parse simple YAML-like front matter (--- delimited) from Markdown text.

    Returns (metadata_dict, body_text).
    Only supports simple key: value lines.
    """
    meta = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    key, _, val = line.partition(":")
                    meta[key.strip()] = val.strip().strip('"').strip("'")
            body = parts[2].lstrip("\n")
    return meta, body


# ---------------------------------------------------------------------------
# Markdown -> WeChat HTML conversion
# ---------------------------------------------------------------------------

class WeChatStyler:
    """Convert generic HTML (from markdown lib) to WeChat-compatible HTML
    with all styles inlined (WeChat strips <style> and class attributes).
    """

    # Color palette — clean, modern, readable on mobile
    COLOR_TEXT = "#333333"
    COLOR_HEADING = "#1a1a1a"
    COLOR_LINK = "#576b95"          # WeChat's signature blue-purple
    COLOR_QUOTE_BG = "#f7f7f7"
    COLOR_QUOTE_BORDER = "#dddddd"
    COLOR_CODE_BG = "#fff5f5"       # light pink for inline code
    COLOR_CODE_TEXT = "#c7254e"
    COLOR_PRE_BG = "#2d2d2d"        # dark background for code blocks
    COLOR_PRE_TEXT = "#cccccc"
    COLOR_HR = "#dddddd"
    COLOR_TABLE_BORDER = "#e0e0e0"
    COLOR_TABLE_HEAD_BG = "#f2f2f2"

    def __init__(self):
        pass

    def style_html(self, html):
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

    def _set_style(self, tag, style_str):
        tag["style"] = style_str

    def _style_headings(self, soup):
        sizes = {"h1": "24px", "h2": "20px", "h3": "18px",
                 "h4": "16px", "h5": "15px", "h6": "14px"}
        for tag_name, size in sizes.items():
            for tag in soup.find_all(tag_name):
                self._set_style(tag,
                    f"margin: 24px 0 12px 0; "
                    f"font-size: {size}; "
                    f"font-weight: bold; "
                    f"color: {self.COLOR_HEADING}; "
                    f"line-height: 1.4;")

    def _style_paragraphs(self, soup):
        for tag in soup.find_all("p"):
            self._set_style(tag,
                f"margin: 0 0 15px 0; "
                f"font-size: 15px; "
                f"color: {self.COLOR_TEXT}; "
                f"line-height: 1.8; "
                f"letter-spacing: 0.5px;")

    def _style_links(self, soup):
        for tag in soup.find_all("a"):
            self._set_style(tag,
                f"color: {self.COLOR_LINK}; "
                f"text-decoration: none; "
                f"border-bottom: 1px solid {self.COLOR_LINK};")

    def _style_bold_italic(self, soup):
        for tag in soup.find_all("strong"):
            self._set_style(tag, "font-weight: bold; color: #1a1a1a;")
        for tag in soup.find_all("em"):
            self._set_style(tag, "font-style: italic;")

    def _style_code(self, soup):
        # Inline code (not inside <pre>)
        for tag in soup.find_all("code"):
            if tag.parent and tag.parent.name == "pre":
                continue
            self._set_style(tag,
                f"background-color: {self.COLOR_CODE_BG}; "
                f"color: {self.COLOR_CODE_TEXT}; "
                f"padding: 2px 6px; "
                f"border-radius: 3px; "
                f"font-size: 13px; "
                f"font-family: Menlo, Monaco, 'Courier New', monospace;")

        # Code blocks — horizontal scroll + preserved indentation
        #
        # WeChat constraints:
        #   - Strips whitespace inside <pre>
        #   - Strips <span> tags that contain ONLY whitespace
        #   - Keeps &nbsp; entities, CSS overflow-x, display:inline-block
        #
        # Strategy:
        #   1. \n → <br/> (explicit line breaks survive)
        #   2. Unwrap whitespace-only <span> (spaces become bare text, not
        #      stripped by WeChat)
        #   3. Replace ALL text-node spaces with \xa0 (→ &nbsp; in output)
        #   4. Inner <section display:inline-block; white-space:nowrap>
        #      shrinks to fit content → long lines overflow → scroll
        #   5. Outer <section overflow-x:auto> is the scroll container
        for tag in list(soup.find_all("pre")):
            # 1. Serialize & replace newlines
            raw = str(tag)
            raw = raw.replace("\n", "<br/>").replace("\r", "")
            temp = BeautifulSoup(raw, "html.parser")
            temp_pre = temp.find("pre")
            if not temp_pre:
                continue
            temp_code = temp_pre.find("code")
            if not temp_code:
                temp_pre["style"] = (
                    f"background-color: {self.COLOR_PRE_BG}; "
                    f"color: {self.COLOR_PRE_TEXT}; "
                    f"padding: 16px; border-radius: 5px; "
                    f"overflow-x: auto; margin: 15px 0; "
                    f"font-size: 13px; line-height: 1.6; "
                    f"font-family: Menlo, Monaco, 'Courier New', monospace; "
                    f"white-space: nowrap; ")
                tag.replace_with(temp_pre)
                continue

            # 2. Unwrap whitespace-only <span> tags
            #    WeChat strips these entirely, losing their spaces.
            #    Unwrapping converts them to bare text nodes.
            for span in temp_code.find_all("span"):
                if not span.get_text(strip=True):
                    span.unwrap()

            # 3. Replace ALL text-node spaces with \xa0
            #    \xa0 → &nbsp; in final output, survives WeChat
            for text_node in list(temp_code.find_all(string=True)):
                text = str(text_node)
                if " " in text:
                    text_node.replace_with(
                        NavigableString(text.replace(" ", "\xa0")))

            # 4. Strip leading/trailing <br/> (from trailing newlines)
            while (temp_code.contents and
                   getattr(temp_code.contents[0], "name", None) == "br"):
                temp_code.contents[0].extract()
            while (temp_code.contents and
                   getattr(temp_code.contents[-1], "name", None) == "br"):
                temp_code.contents[-1].extract()

            # 5. Build inner section — inline-block shrinks to fit content,
            #    nowrap prevents wrapping, min-width:100% keeps short code
            #    blocks full-width.  Long lines overflow → parent scrolls.
            inner_section = soup.new_tag("section")
            inner_section["style"] = (
                "display: inline-block; "
                "white-space: nowrap; "
                "min-width: 100%; "
            )
            for child in list(temp_code.children):
                inner_section.append(child)

            # Ensure blank lines (consecutive <br/>) have height by
            # inserting &nbsp; between them
            children = list(inner_section.children)
            for i in range(len(children) - 1, 0, -1):
                cur = children[i]
                prev = children[i - 1]
                cur_is_br = getattr(cur, "name", None) == "br"
                prev_is_br = getattr(prev, "name", None) == "br"
                if prev_is_br and cur_is_br:
                    inner_section.insert(i, NavigableString("\xa0"))

            # 6. Build outer scrollable container
            container = soup.new_tag("section")
            container["style"] = (
                f"background-color: {self.COLOR_PRE_BG}; "
                f"color: {self.COLOR_PRE_TEXT}; "
                f"padding: 16px; border-radius: 5px; "
                f"margin: 15px 0; "
                f"font-size: 13px; line-height: 1.6; "
                f"font-family: Menlo, Monaco, 'Courier New', monospace; "
                f"overflow-x: auto; "
                f"-webkit-overflow-scrolling: touch; "
            )
            container.append(inner_section)

            tag.replace_with(container)

        # Unwrap codehilite wrapper divs (their bg conflicts with our section)
        for div in soup.find_all("div", class_="codehilite"):
            div.unwrap()

    def _style_blockquotes(self, soup):
        for tag in soup.find_all("blockquote"):
            self._set_style(tag,
                f"margin: 15px 0; "
                f"padding: 12px 16px; "
                f"background-color: {self.COLOR_QUOTE_BG}; "
                f"border-left: 3px solid {self.COLOR_QUOTE_BORDER}; "
                f"color: #888; "
                f"font-size: 14px; "
                f"line-height: 1.7;")
            # Style paragraphs inside
            for p in tag.find_all("p"):
                p["style"] = (
                    f"margin: 0 0 8px 0; "
                    f"font-size: 14px; "
                    f"color: #666; "
                    f"line-height: 1.7;")
                if p == tag.find_all("p")[-1]:
                    p["style"] = (
                        f"margin: 0; "
                        f"font-size: 14px; "
                        f"color: #666; "
                        f"line-height: 1.7;")

    def _style_lists(self, soup):
        # WeChat's renderer mangles BOTH <ul> and <ol> — it inserts phantom
        # empty items between real <li> elements.
        # Solution: convert every list into a <section> of manual <p> tags.
        # Ordered lists get "1. " / "2. " numbering; unordered get "• ".
        P_COMMON_STYLE = (
            f"margin: 0 0 6px 0; "
            f"padding-left: 24px; "
            f"font-size: 15px; "
            f"color: {self.COLOR_TEXT}; "
            f"line-height: 1.8; "
            f"letter-spacing: 0.5px; "
            f"text-indent: -24px; "
        )

        for list_tag in list(soup.find_all(["ol", "ul"])):
            container = soup.new_tag("section")
            container["style"] = "margin: 0 0 15px 0;"
            is_ordered = list_tag.name == "ol"

            for idx, li in enumerate(list_tag.find_all("li"), 1):
                p = soup.new_tag("p")
                p["style"] = P_COMMON_STYLE

                # Build the bullet or number prefix
                prefix = soup.new_tag("strong")
                prefix["style"] = "font-weight: bold; color: #1a1a1a; margin-right: 8px;"
                if is_ordered:
                    prefix.string = f"{idx}. "
                else:
                    prefix.string = "• "
                p.append(prefix)

                # Move all children from <li> into the new <p>
                for child in list(li.children):
                    p.append(child.extract())
                container.append(p)

            list_tag.replace_with(container)

    def _style_tables(self, soup):
        for tag in soup.find_all("table"):
            self._set_style(tag,
                f"width: 100%; "
                f"border-collapse: collapse; "
                f"margin: 15px 0; "
                f"font-size: 14px;")
            for th in tag.find_all("th"):
                th["style"] = (
                    f"border: 1px solid {self.COLOR_TABLE_BORDER}; "
                    f"padding: 8px 12px; "
                    f"background-color: {self.COLOR_TABLE_HEAD_BG}; "
                    f"font-weight: bold; "
                    f"text-align: left;")
            for td in tag.find_all("td"):
                td["style"] = (
                    f"border: 1px solid {self.COLOR_TABLE_BORDER}; "
                    f"padding: 8px 12px; "
                    f"text-align: left;")

    def _style_images(self, soup):
        for tag in soup.find_all("img"):
            self._set_style(tag,
                "max-width: 100%; "
                "height: auto; "
                "display: block; "
                "margin: 15px auto; "
                "border-radius: 4px;")

    def _style_hr(self, soup):
        for tag in soup.find_all("hr"):
            self._set_style(tag,
                f"border: none; "
                f"border-top: 1px solid {self.COLOR_HR}; "
                f"margin: 20px 0;")


def convert_obsidian_images(text):
    """Convert Obsidian-style image embeds (![[filename]]) to Markdown img tags.

    Handles:
      ![[image.png]]          -> ![image.png](image.png)
      ![[image.png|100]]      -> ![image.png](image.png)  (width stripped)
      ![[folder/image.jpg]]   -> ![image.jpg](folder/image.jpg)
    """
    def _replacer(m):
        filename = m.group(1)
        # Strip Obsidian size suffix: "image.png|100" -> "image.png"
        if "|" in filename:
            filename = filename.split("|")[0]
        alt = filename.split("/")[-1]  # just the basename as alt text
        return f"![{alt}]({filename})"

    return re.sub(r'!\[\[([^\]]+)\]\]', _replacer, text)



def truncate_utf8(text, max_bytes):
    """Truncate text so its UTF-8 byte length does not exceed max_bytes,
    taking care not to split a multi-byte character in the middle."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    # Walk backwards from max_bytes to find a valid cut point
    truncated = encoded[:max_bytes]
    return truncated.decode("utf-8", errors="ignore").rstrip()


def markdown_to_wechat_html(md_text):
    """Convert Markdown text to WeChat-compatible styled HTML."""
    meta, body = parse_front_matter(md_text)

    # Pre-process: convert Obsidian ![[...]] embeds to standard markdown images
    body = convert_obsidian_images(body)

    md = markdown.Markdown(extensions=[
        "extra",        # tables, fenced_code, abbreviations, etc.
        "codehilite",   # code highlighting (we override with inline styles)
        "toc",          # table of contents (not used but harmless)
        "sane_lists",   # better list handling
        "nl2br",        # newline to <br>
    ], extension_configs={
        "codehilite": {
            "noclasses": True,      # inline styles instead of CSS classes
            "pygments_style": "monokai",
        }
    })

    html = md.convert(body)
    styler = WeChatStyler()
    styled_html = styler.style_html(html)

    return meta, styled_html


# ---------------------------------------------------------------------------
# Image extraction & processing
# ---------------------------------------------------------------------------

def extract_images(html):
    """Return list of image src values from HTML."""
    soup = BeautifulSoup(html, "html.parser")
    return [img.get("src", "") for img in soup.find_all("img") if img.get("src")]


def download_image(url, timeout=30):
    """Download image from URL, return (bytes, content_type)."""
    resp = requests.get(url, timeout=timeout, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
    })
    resp.raise_for_status()
    return resp.content, resp.headers.get("Content-Type", "image/jpeg")


def load_local_image(path):
    """Load image from local file path, return bytes."""
    with open(path, "rb") as f:
        return f.read()


def resize_image_if_needed(image_bytes, max_size_bytes=1024 * 1024):
    """If image is larger than max_size_bytes, resize/compress it.
    Uses PIL to re-encode at lower quality until under the limit.
    Returns bytes (jpg or png)."""
    if len(image_bytes) <= max_size_bytes:
        return image_bytes

    img = Image.open(io.BytesIO(image_bytes))

    # Convert RGBA to RGB for JPEG
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")

    # Try progressively lower quality
    for quality in [85, 75, 65, 50, 35]:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_size_bytes:
            return data

    # If still too large, resize
    while True:
        w, h = img.size
        img = img.resize((w // 2, h // 2), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=60, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_size_bytes or w < 200:
            return data


def get_image_format(image_bytes):
    """Detect image format from bytes, return file extension."""
    img = Image.open(io.BytesIO(image_bytes))
    fmt = (img.format or "JPEG").upper()
    if fmt == "JPEG":
        return "jpg"
    if fmt == "PNG":
        return "png"
    if fmt == "GIF":
        return "gif"
    return "jpg"


# ---------------------------------------------------------------------------
# WeChat API Client
# ---------------------------------------------------------------------------

class WeChatClient:
    """Thin wrapper around WeChat Official Account APIs."""

    def __init__(self, app_id, app_secret, token_cache_path=None):
        self.app_id = app_id
        self.app_secret = app_secret
        self.token_cache_path = token_cache_path
        self._token = None
        self._token_expires = 0

    # -- access token -------------------------------------------------------

    def get_access_token(self):
        """Get access_token, using cache if available and not expired."""
        # Try cache
        if self._token and time.time() < self._token_expires - 300:
            return self._token

        # Try cached file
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

        # Fetch new token using stable_token endpoint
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

        # Cache to file
        if self.token_cache_path:
            with open(self.token_cache_path, "w") as f:
                json.dump({
                    "access_token": self._token,
                    "expires_at": self._token_expires,
                }, f)

        return self._token

    # -- image upload -------------------------------------------------------

    def upload_content_image(self, image_bytes):
        """Upload image for use inside article content.
        Returns a WeChat URL that can be used in <img src>.

        API: POST /cgi-bin/media/uploadimg
        Limit: jpg/png only, <1MB
        """
        token = self.get_access_token()
        image_bytes = resize_image_if_needed(image_bytes)
        ext = get_image_format(image_bytes)
        filename = f"image.{ext}"

        files = {"media": (filename, image_bytes, f"image/{ext}")}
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

    def upload_permanent_material(self, image_bytes):
        """Upload image as permanent material (for cover/thumbnail).
        Returns (media_id, url).

        API: POST /cgi-bin/material/add_material?type=image
        Limit: bmp/png/jpeg/jpg/gif, <10MB
        """
        token = self.get_access_token()
        ext = get_image_format(image_bytes)
        filename = f"cover.{ext}"

        files = {"media": (filename, image_bytes, f"image/{ext}")}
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

    # -- draft management ---------------------------------------------------

    def add_draft(self, article):
        """Create a draft in the WeChat draft box.

        article: dict with keys:
            title, content (HTML), thumb_media_id, author, digest,
            content_source_url, need_open_comment

        Returns media_id of the draft.
        """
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

    # -- publishing ---------------------------------------------------------

    def publish(self, media_id):
        """Submit a draft for publishing.

        Returns publish_id (task ID, not final success).
        The actual publish result is pushed via webhook or can be polled.
        """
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

    def get_publish_status(self, publish_id):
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

def process_and_upload_images(html, client, base_dir, auto_resize=True):
    """Find all <img> in HTML, upload to WeChat, replace src.

    - Local images (relative path or /path) are loaded from disk.
    - Remote images (http/https) are downloaded.
    - Images are resized if >1MB and auto_resize is True.

    Returns updated HTML with WeChat URLs.
    """
    soup = BeautifulSoup(html, "html.parser")
    uploaded_cache = {}  # src -> wechat_url (dedup)

    for img in soup.find_all("img"):
        src = img.get("src", "")
        if not src:
            continue

        # Already a WeChat URL? Skip.
        if "mmbiz.qpic.cn" in src:
            continue

        # Dedup: if we already uploaded this src, reuse the URL
        if src in uploaded_cache:
            img["src"] = uploaded_cache[src]
            continue

        try:
            if src.startswith(("http://", "https://")):
                print(f"  [image] Downloading remote: {src[:60]}...")
                image_bytes, _ = download_image(src)
            else:
                # Local file
                local_path = os.path.join(base_dir, src) if not os.path.isabs(src) else src
                if not os.path.exists(local_path):
                    print(f"  [image] WARNING: file not found, skipping: {src}")
                    continue
                print(f"  [image] Loading local: {src}")
                image_bytes = load_local_image(local_path)

            if auto_resize:
                image_bytes = resize_image_if_needed(image_bytes)

            wechat_url = client.upload_content_image(image_bytes)
            print(f"  [image] Uploaded -> {wechat_url[:60]}...")
            img["src"] = wechat_url
            uploaded_cache[src] = wechat_url

        except Exception as e:
            print(f"  [image] ERROR uploading {src[:60]}: {e}")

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


def generate_preview_html(title, content_html):
    return PREVIEW_TEMPLATE.format(title=title, content=content_html)


# ---------------------------------------------------------------------------
# Main orchestration
# ---------------------------------------------------------------------------

def load_config(config_path):
    """Load config from JSON file, merge with defaults."""
    config = dict(DEFAULT_CONFIG)
    if config_path and os.path.exists(config_path):
        with open(config_path) as f:
            config.update(json.load(f))
    elif os.path.exists("config.json"):
        with open("config.json") as f:
            config.update(json.load(f))
    return config


def derive_title_from_markdown(md_text):
    """Extract title from first H1 in markdown, or first non-empty line."""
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


def derive_digest_from_html(html, max_bytes=54):
    """Extract text from HTML as digest, truncating to max_bytes UTF-8 bytes.

    WeChat digest limit is 64 bytes. We use 54 to leave headroom for the
    trailing '...' and any multi-byte cut (which can overshoot by ~6 bytes).
    """
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(separator=" ", strip=True)
    text = re.sub(r"\s+", " ", text)
    return truncate_utf8(text, max_bytes)


def cmd_preview(args):
    """Generate local HTML preview."""
    md_path = args.article
    with open(md_path, "r", encoding="utf-8") as f:
        md_text = f.read()

    title = args.title or derive_title_from_markdown(md_text)
    meta, html = markdown_to_wechat_html(md_text)

    if args.title:
        title = args.title
    elif "title" in meta:
        title = meta["title"]

    preview = generate_preview_html(title, html)

    output_path = args.output or md_path.rsplit(".", 1)[0] + "_preview.html"
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(preview)

    print(f"\nPreview saved to: {output_path}")
    print(f"Title: {title}")
    return output_path


def cmd_draft(args, publish=False):
    """Create draft (and optionally publish) via WeChat API."""
    config = load_config(args.config)

    if not config["app_id"] or not config["app_secret"]:
        print("ERROR: app_id and app_secret are required.")
        print("Create config.json with:")
        print(json.dumps({"app_id": "YOUR_APPID", "app_secret": "YOUR_SECRET"}, indent=2))
        sys.exit(1)

    md_path = args.article
    base_dir = os.path.dirname(os.path.abspath(md_path))
    with open(md_path, "r", encoding="utf-8") as f:
        md_text = f.read()

    # Parse markdown
    meta, html = markdown_to_wechat_html(md_text)

    # Determine article metadata
    title = args.title or meta.get("title") or derive_title_from_markdown(md_text)
    title = title.strip()
    if len(title.encode("utf-8")) > 64:
        print(f"  ⚠️  Warning: title is {len(title.encode('utf-8'))} bytes (limit: 64) — API may reject it.")
    author = args.author or meta.get("author") or config.get("default_author", "")
    digest = meta.get("digest") or derive_digest_from_html(html)

    print(f"Title:  {title} ({len(title.encode('utf-8'))} bytes)")
    print(f"Author: {author}")
    print(f"Digest: {digest[:50]}...")

    # Initialize WeChat client
    token_cache = config.get("token_cache", ".wechat_token_cache.json")
    client = WeChatClient(config["app_id"], config["app_secret"], token_cache)

    # Step 1: Get access token
    print("\n[1/4] Getting access token...")
    token = client.get_access_token()
    print(f"  Token: {token[:20]}... (expires in ~2h)")

    # Step 2: Upload images in content
    print("\n[2/4] Uploading content images...")
    auto_resize = config.get("auto_resize_images", True)
    html = process_and_upload_images(html, client, base_dir, auto_resize)

    # Step 3: Upload cover image and create draft
    print("\n[3/4] Uploading cover image & creating draft...")
    cover_path = args.cover or meta.get("cover")
    if cover_path:
        if not os.path.isabs(cover_path):
            cover_path = os.path.join(base_dir, cover_path)
        cover_bytes = load_local_image(cover_path)
        # Cover can be larger (up to 10MB for permanent material)
        # but we still resize if needed for safety
        cover_bytes = resize_image_if_needed(cover_bytes, 10 * 1024 * 1024)
        thumb_media_id, _ = client.upload_permanent_material(cover_bytes)
        print(f"  Cover media_id: {thumb_media_id}")
    else:
        print("  WARNING: No cover image specified. Using first content image as cover.")
        # Try to use first uploaded image
        soup = BeautifulSoup(html, "html.parser")
        first_img = soup.find("img")
        if first_img and first_img.get("src"):
            # Download the WeChat URL image and re-upload as permanent material
            try:
                img_bytes, _ = download_image(first_img["src"])
                thumb_media_id, _ = client.upload_permanent_material(img_bytes)
                print(f"  Cover (from content) media_id: {thumb_media_id}")
            except Exception as e:
                print(f"  ERROR: Could not use content image as cover: {e}")
                print("  Please provide --cover <image.jpg>")
                sys.exit(1)
        else:
            print("  ERROR: No images found in content. Please provide --cover <image.jpg>")
            sys.exit(1)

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
    print(f"\n  >> Check your draft box at: https://mp.weixin.qq.com")
    print(f"     草稿箱 -> 找到草稿 -> 可以编辑/预览/发布")

    # Step 4: Publish (optional)
    if publish:
        print("\n[4/4] Submitting for publish...")
        publish_id = client.publish(draft_media_id)
        print(f"  Publish submitted! publish_id: {publish_id}")
        print(f"  (Publishing is async — check status in your WeChat admin panel)")
    else:
        print("\n[4/4] Skipped publish (draft only). Use 'publish' command to publish.")

    return draft_media_id


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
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
    p_draft.add_argument("article", help="Path to Markdown file")
    p_draft.add_argument("--config", help="Path to config.json (default: ./config.json)")
    p_draft.add_argument("--cover", help="Path to cover image")
    p_draft.add_argument("--author", help="Override author name")
    p_draft.add_argument("--title", help="Override article title")

    # publish
    p_publish = subparsers.add_parser("publish", help="Create draft AND publish")
    p_publish.add_argument("article", help="Path to Markdown file")
    p_publish.add_argument("--config", help="Path to config.json (default: ./config.json)")
    p_publish.add_argument("--cover", help="Path to cover image")
    p_publish.add_argument("--author", help="Override author name")
    p_publish.add_argument("--title", help="Override article title")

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
