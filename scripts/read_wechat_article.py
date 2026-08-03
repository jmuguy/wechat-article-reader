#!/usr/bin/env python3
"""Read a public WeChat Official Account article and export clean Markdown.

Fetch strategy: static-first, with optional fallback to a local CDP proxy when
a plain HTTP request is blocked. When no proxy is available the script exits
with code 4 so Codex can escalate to its Browser or Chrome integration.

Only ``beautifulsoup4`` is required; every network call uses the standard
library, so the CDP fallback adds no extra dependency. Compatible with
Python 3.9+.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import gzip
import html
import json
import mimetypes
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen

try:
    from bs4 import BeautifulSoup, NavigableString, Tag
except ImportError:
    print(
        "缺少 beautifulsoup4。请运行：python3 -m pip install beautifulsoup4",
        file=sys.stderr,
    )
    raise SystemExit(2)


USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/138.0.0.0 Safari/537.36"
)

# Optional local CDP proxy. Codex browser fallback remains external to this CLI.
CDP_PROXY = os.environ.get(
    "WECHAT_ARTICLE_CDP_PROXY", "http://localhost:3456"
).rstrip("/")

# Text that only appears on WeChat's verification / rate-limit interstitials.
BLOCK_MARKERS = (
    "环境异常",
    "完成验证",
    "访问过于频繁",
    "去验证",
    "验证一下",
    "系统繁忙",
    "需要登录",
    "登录后可查看全文",
    "扫码登录",
)


class ArticleError(RuntimeError):
    """A recoverable failure while reading or saving an article."""


class BlockedError(ArticleError):
    """WeChat anti-scraping blocked the fetch; a real browser is needed."""


# --------------------------------------------------------------------------- #
# Fetch layer
# --------------------------------------------------------------------------- #
def validate_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or parsed.hostname != "mp.weixin.qq.com":
        raise ArticleError("只支持 https://mp.weixin.qq.com 的公众号文章链接。")
    if parsed.path != "/s" and not parsed.path.startswith("/s/"):
        raise ArticleError("链接不是公众号文章地址（应为 /s/... 或 /s?...）。")
    return url.strip()


def http_get(url: str, timeout: int, referer: Optional[str] = None) -> "tuple[bytes, str]":
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
    }
    if referer:
        headers["Referer"] = referer
    try:
        with urlopen(Request(url, headers=headers), timeout=timeout) as response:
            data = response.read()
            if response.headers.get("Content-Encoding", "").lower() == "gzip":
                data = gzip.decompress(data)
            return data, response.headers.get("Content-Type", "")
    except HTTPError as exc:
        if exc.code in {403, 429}:
            raise BlockedError(f"网页请求被微信限制（HTTP {exc.code}）。") from exc
        raise ArticleError(f"网页请求失败（HTTP {exc.code}）。") from exc
    except URLError as exc:
        raise ArticleError(f"网页连接失败：{exc.reason}") from exc


def fetch_static(url: str, timeout: int) -> str:
    raw, _ = http_get(url, timeout)
    return raw.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# Optional CDP fallback (talks to a compatible local proxy over plain HTTP)
# --------------------------------------------------------------------------- #
def cdp_available(timeout: int = 3) -> bool:
    """The proxy answers /targets with 200 only when Chrome debugging is live."""
    try:
        with urlopen(CDP_PROXY + "/targets", timeout=timeout) as response:
            return response.getcode() == 200
    except (HTTPError, URLError, OSError):
        return False


def cdp_eval(target: str, expression: str, timeout: int) -> str:
    request = Request(
        CDP_PROXY + "/eval?target=" + quote(target, safe=""),
        data=expression.encode("utf-8"),
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        payload = json.load(response)
    if isinstance(payload, dict) and payload.get("value") is not None:
        return str(payload["value"])
    detail = payload.get("error") if isinstance(payload, dict) else payload
    raise ArticleError(f"CDP 求值失败：{detail}")


def fetch_via_cdp(url: str, timeout: int) -> str:
    """Open the article in the user's Chrome and return its rendered HTML."""
    with urlopen(CDP_PROXY + "/new?url=" + quote(url, safe=""), timeout=timeout) as response:
        opened = json.load(response)
    target = opened.get("targetId") if isinstance(opened, dict) else None
    if not target:
        raise ArticleError(f"CDP 打开页面失败：{opened}")
    try:
        # Nudge lazy media into loading, then grab the whole document.
        try:
            cdp_eval(target, "window.scrollTo(0, document.body.scrollHeight); 'ok'", timeout)
            time.sleep(0.8)
        except ArticleError:
            pass
        return cdp_eval(target, "document.documentElement.outerHTML", timeout)
    finally:
        try:
            urlopen(CDP_PROXY + "/close?target=" + quote(target, safe=""), timeout=timeout).close()
        except (HTTPError, URLError, OSError):
            pass


def load_article(url: str, timeout: int, use_cdp: bool) -> "tuple[dict, Tag, str]":
    """Return (metadata, content node, source) trying static then CDP."""
    try:
        metadata, _, content = extract_article(fetch_static(url, timeout), url)
        return metadata, content, "static"
    except BlockedError:
        if not (use_cdp and cdp_available()):
            raise
        print("静态请求被反爬拦截，回退到 CDP 浏览器…", file=sys.stderr)
        metadata, _, content = extract_article(fetch_via_cdp(url, timeout), url)
        return metadata, content, "cdp"


# --------------------------------------------------------------------------- #
# Extraction helpers
# --------------------------------------------------------------------------- #
def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(value or "")).strip()


def first_text(soup: BeautifulSoup, selectors: "list[str]") -> str:
    for selector in selectors:
        node = soup.select_one(selector)
        if node:
            value = clean_text(node.get_text(" ", strip=True))
            if value:
                return value
    return ""


def meta_content(soup: BeautifulSoup, *keys: str) -> str:
    for key in keys:
        node = soup.find("meta", attrs={"property": key}) or soup.find(
            "meta", attrs={"name": key}
        )
        if node and node.get("content"):
            return clean_text(str(node["content"]))
    return ""


def publish_time(raw_html: str, soup: BeautifulSoup) -> str:
    visible = first_text(soup, ["#publish_time"])
    if visible:
        return visible
    for pattern in (
        r"create_time\s*:\s*['\"]([^'\"]+)['\"]",
        r"var\s+createTime\s*=\s*['\"]([^'\"]+)['\"]",
    ):
        match = re.search(pattern, raw_html)
        if match:
            value = clean_text(match.group(1))
            if re.fullmatch(r"\d{10}", value):
                try:
                    china_tz = timezone(timedelta(hours=8))
                    return datetime.fromtimestamp(int(value), tz=china_tz).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    )
                except (OSError, OverflowError, ValueError):
                    pass
            return value
    return ""


def image_url(tag: Tag) -> str:
    local = str(tag.get("data-local-src") or "").strip()
    if local:
        return local
    for attr in ("data-src", "data-original", "src"):
        value = str(tag.get(attr) or "").strip()
        if value.startswith("//"):
            value = "https:" + value
        if value.startswith(("https://", "http://")):
            return value
    return ""


def extension_for(url: str, content_type: str) -> str:
    wx_fmt = (parse_qs(urlparse(url).query).get("wx_fmt") or [""])[0].lower()
    aliases = {"jpeg": ".jpg", "jpg": ".jpg", "png": ".png", "gif": ".gif", "webp": ".webp"}
    if wx_fmt in aliases:
        return aliases[wx_fmt]
    media_type = content_type.split(";", 1)[0].strip().lower()
    guessed = mimetypes.guess_extension(media_type) if media_type else None
    if guessed == ".jpe":
        return ".jpg"
    if guessed:
        return guessed
    path = urlparse(url).path.lower()
    for ext in (".jpg", ".jpeg", ".png", ".gif", ".webp"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    if "/mmbiz_png/" in path:
        return ".png"
    if "/mmbiz_gif/" in path:
        return ".gif"
    return ".jpg"


def extract_article(text: str, source_url: str) -> "tuple[dict, BeautifulSoup, Tag]":
    soup = BeautifulSoup(text, "html.parser")
    content = soup.select_one("#js_content")
    if content is None:
        page_text = clean_text(soup.get_text(" ", strip=True))
        if any(marker in page_text for marker in BLOCK_MARKERS):
            raise BlockedError("微信要求验证，静态请求被拦截。")
        if "JsDecode(" in text or meta_content(soup, "og:title"):
            raise BlockedError("静态页面未包含正文，需要使用浏览器渲染。")
        raise ArticleError("未找到公众号正文（#js_content），链接可能失效或页面结构已变化。")

    title = first_text(soup, ["#activity-name .js_title_inner", "#activity-name"]) or meta_content(
        soup, "og:title"
    )
    body_preview = clean_text(content.get_text(" ", strip=True))
    if not title or not body_preview:
        raise ArticleError("已获取页面，但标题或正文为空，无法确认提取成功。")

    metadata = {
        "title": title,
        "author": first_text(soup, ["#js_author_name_text", "#js_author_name", "#meta_content .rich_media_meta_text"]),
        "account": first_text(soup, ["#js_name"]),
        "published": publish_time(text, soup),
        "source": source_url,
    }
    return metadata, soup, content


# --------------------------------------------------------------------------- #
# Markdown rendering
# --------------------------------------------------------------------------- #
def escape_table_cell(value: str) -> str:
    return clean_text(value).replace("\\", "\\\\").replace("|", "\\|")


def render_table(tag: Tag) -> str:
    rows = []
    for tr in tag.find_all("tr"):
        cells = [escape_table_cell(cell.get_text(" ", strip=True)) for cell in tr.find_all(["th", "td"])]
        if cells:
            rows.append(cells)
    if not rows:
        return clean_text(tag.get_text(" ", strip=True))
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(row) + " |" for row in rows]
    lines.insert(1, "| " + " | ".join(["---"] * width) + " |")
    return "\n".join(lines)


def render_list(tag: Tag, depth: int) -> str:
    ordered = tag.name.lower() == "ol"
    try:
        start = int(str(tag.get("start") or "1"))
    except ValueError:
        start = 1
    lines = []
    for offset, item in enumerate(tag.find_all("li", recursive=False)):
        try:
            number = int(str(item.get("value") or start + offset))
        except ValueError:
            number = start + offset
        marker = f"{number}. " if ordered else "- "
        inline_parts = []
        nested_lists = []
        for child in item.children:
            if isinstance(child, Tag) and child.name.lower() in {"ul", "ol"}:
                nested_lists.append(render_list(child, depth + 1))
            else:
                inline_parts.append(render_node(child, depth))
        item_text = normalize_markdown("".join(inline_parts)).replace("\n", " ")
        lines.append(f"{'  ' * depth}{marker}{item_text}".rstrip())
        for nested in nested_lists:
            lines.extend(nested.splitlines())
    return "\n".join(lines)


def render_node(node, list_depth: int = 0) -> str:
    if isinstance(node, NavigableString):
        return re.sub(r"\s+", " ", str(node))
    if not isinstance(node, Tag):
        return ""
    name = node.name.lower()
    if name in {"script", "style", "noscript", "svg"}:
        return ""
    if name == "br":
        return "\n"
    if name == "img":
        src = image_url(node)
        if not src:
            return ""
        alt = clean_text(str(node.get("alt") or "图片")) or "图片"
        return f"\n\n![{alt}]({src})\n\n"
    if name == "mp-common-miniprogram":
        title = clean_text(str(node.get("data-miniprogram-title") or "微信小程序"))
        link = clean_text(str(node.get("data-miniprogram-applink") or ""))
        return f"\n\n[小程序：{title}]({link})\n\n" if link else f"\n\n小程序：{title}\n\n"
    if name == "mp-common-profile":
        return ""
    if name == "table":
        return "\n\n" + render_table(node) + "\n\n"

    children = "".join(render_node(child, list_depth) for child in node.children)
    text = children.strip()
    if not text:
        return children if "\n" in children else ""
    if name in {"strong", "b"}:
        return f"**{text}**"
    if name in {"em", "i"}:
        return f"*{text}*"
    if name == "a":
        href = str(node.get("href") or "").strip()
        return f"[{text}]({href})" if href.startswith(("http://", "https://")) else text
    if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        return f"\n\n{'#' * int(name[1])} {text}\n\n"
    if name == "blockquote":
        quoted = "\n".join("> " + line for line in text.splitlines())
        return f"\n\n{quoted}\n\n"
    if name in {"ul", "ol"}:
        return f"\n{render_list(node, list_depth)}\n"
    if name == "p":
        style = re.sub(r"\s+", "", str(node.get("style") or "").lower())
        if "font-weight:700" in style and "font-size:19px" in style:
            return f"\n\n## {text}\n\n"
        if "font-weight:700" in style and "font-size:17px" in style:
            return f"\n\n### {text}\n\n"
        return f"\n\n{text}\n\n"
    if name in {"section", "article", "div", "figure", "figcaption"}:
        return f"\n\n{text}\n\n"
    return children


def normalize_markdown(value: str) -> str:
    value = value.replace("​", "").replace("\xa0", " ")
    lines = []
    for line in value.splitlines():
        line = re.sub(r"[ \t]+$", "", line)
        match = re.match(r"^([ \t]*)(.*)$", line)
        assert match is not None
        leading, body = match.groups()
        if re.match(r"(?:[-+*]|\d+\.)\s", body):
            leading = leading.replace("\t", "  ")
        else:
            leading = ""
        body = re.sub(r"[ \t]{2,}", " ", body)
        lines.append(leading + body)
    value = "\n".join(lines)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def make_markdown(metadata: "dict", content: Tag) -> str:
    frontmatter = ["---"]
    for key in ("title", "author", "account", "published", "source"):
        frontmatter.append(f"{key}: {json.dumps(metadata.get(key, ''), ensure_ascii=False)}")
    frontmatter.extend(["---", ""])
    return "\n".join(frontmatter) + normalize_markdown(render_node(content)) + "\n"


# --------------------------------------------------------------------------- #
# Image download
# --------------------------------------------------------------------------- #
def download_images(
    content: Tag, article_url: str, images_dir: Path, output_file: Path, timeout: int
) -> "tuple[list, int]":
    images_dir.mkdir(parents=True, exist_ok=True)
    failures = []
    seen = {}
    counter = 0
    downloaded = 0
    for tag in content.find_all("img"):
        remote = image_url(tag)
        if not remote:
            continue
        if remote in seen:
            local = seen[remote]
        else:
            counter += 1
            try:
                payload, content_type = http_get(remote, timeout, referer=article_url)
                local = images_dir / f"image-{counter:03d}{extension_for(remote, content_type)}"
                local.write_bytes(payload)
                seen[remote] = local
                downloaded += 1
            except (ArticleError, OSError) as exc:
                failures.append(f"{remote} — {exc}")
                continue
        tag["data-local-src"] = Path(os.path.relpath(local, output_file.parent)).as_posix()
    return failures, downloaded


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="读取微信公众号文章并转换为 Markdown")
    parser.add_argument("url", help="mp.weixin.qq.com 文章链接")
    parser.add_argument("--output", "-o", type=Path, help="Markdown 输出文件；省略时打印到终端")
    parser.add_argument("--images-dir", type=Path, help="下载正文图片并改用本地路径（需同时指定 --output）")
    parser.add_argument("--timeout", type=int, default=25, help="请求超时秒数，默认 25")
    parser.add_argument("--no-cdp", action="store_true", help="禁用 CDP 浏览器兜底，仅用静态抓取")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        url = validate_url(args.url)
        if args.images_dir and not args.output:
            raise ArticleError("使用 --images-dir 时必须同时指定 --output。")

        metadata, content, source = load_article(url, args.timeout, use_cdp=not args.no_cdp)

        failures, downloaded = [], 0
        if args.output:
            args.output = args.output.expanduser().resolve()
            args.output.parent.mkdir(parents=True, exist_ok=True)
        if args.images_dir and args.output:
            failures, downloaded = download_images(
                content, url, args.images_dir.expanduser().resolve(), args.output, args.timeout
            )

        markdown = make_markdown(metadata, content)
        if args.output:
            args.output.write_text(markdown, encoding="utf-8")
            print(f"已保存：{args.output}（来源：{source}）", file=sys.stderr)
            print(f"标题：{metadata['title']}", file=sys.stderr)
            if args.images_dir:
                print(f"图片：成功 {downloaded} 张，失败 {len(failures)} 张", file=sys.stderr)
        else:
            sys.stdout.write(markdown)

        if failures:
            for failure in failures:
                print(f"图片下载失败：{failure}", file=sys.stderr)
            return 3
        return 0
    except BlockedError as exc:
        print(f"读取失败：{exc}", file=sys.stderr)
        print(
            "提示：可配置 WECHAT_ARTICLE_CDP_PROXY 后重试，或让 Codex 使用 Browser/Chrome 读取。",
            file=sys.stderr,
        )
        return 4
    except ArticleError as exc:
        print(f"读取失败：{exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"保存失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
