"""Offline tests for the extraction and Markdown-rendering logic.

Runs with pytest (`pytest tests/`) or standalone (`python3 tests/test_extract.py`),
so no network and no third-party test runner are required.
"""
import pathlib
import sys
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import read_wechat_article as reader  # noqa: E402

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"
URL = "https://mp.weixin.qq.com/s/zxjYSGzgEoDyrcpdupEQ-w"


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_extract_metadata():
    metadata, _, _ = reader.extract_article(load("sample_article.html"), URL)
    assert metadata["title"] == "测试文章标题"
    assert metadata["author"] == "测试作者"
    assert metadata["account"] == "测试公众号"
    assert metadata["published"] == "2026-07-22 08:00"
    assert metadata["source"] == URL


def test_markdown_rendering():
    metadata, _, content = reader.extract_article(load("sample_article.html"), URL)
    md = reader.make_markdown(metadata, content)
    assert md.startswith("---")
    assert '"测试文章标题"' in md
    assert "## 这是二级标题" in md
    assert "**加粗**" in md
    assert "[链接](https://example.com)" in md
    assert "- 项目一" in md
    assert "嵌套项" in md
    assert "> 这是一段引用。" in md
    assert "| 列A | 列B |" in md
    assert "![配图](https://mmbiz.qpic.cn/mmbiz_png/abc/640?wx_fmt=png)" in md
    assert "小程序卡片" in md


def test_blocked_page_raises_blocked_error():
    try:
        reader.extract_article(load("blocked.html"), URL)
    except reader.BlockedError:
        return
    raise AssertionError("阻断页应抛出 BlockedError")


def test_validate_url():
    assert reader.validate_url("https://mp.weixin.qq.com/s/abc") == "https://mp.weixin.qq.com/s/abc"
    assert reader.validate_url("https://mp.weixin.qq.com/s?__biz=abc") == "https://mp.weixin.qq.com/s?__biz=abc"
    for bad in (
        "https://example.com/s/x",
        "http://mp.weixin.qq.com/s/x",
        "http://mp.weixin.qq.com.evil.com/s/x",
        "ftp://mp.weixin.qq.com/s/x",
        "https://mp.weixin.qq.com/mp/profile_ext?__biz=abc",
    ):
        try:
            reader.validate_url(bad)
        except reader.ArticleError:
            continue
        raise AssertionError(f"应拒绝非法链接：{bad}")


def test_extension_for():
    assert reader.extension_for("https://x/640?wx_fmt=png", "") == ".png"
    assert reader.extension_for("https://x/640?wx_fmt=jpeg", "") == ".jpg"
    assert reader.extension_for("https://x/mmbiz_gif/abc/640", "") == ".gif"


def test_publish_time_converts_unix_timestamp():
    html = '<html><script>var createTime = "1767225600";</script></html>'
    soup = reader.BeautifulSoup(html, "html.parser")
    assert reader.publish_time(html, soup) == "2026-01-01 08:00:00"


def test_dynamic_page_requires_browser():
    html = '<html><meta property="og:title" content="动态文章"><script>JsDecode("正文")</script></html>'
    try:
        reader.extract_article(html, URL)
    except reader.BlockedError:
        return
    raise AssertionError("动态页面应请求浏览器兜底")


def test_http_rate_limit_requires_browser():
    error = HTTPError(URL, 429, "Too Many Requests", {}, None)
    with patch.object(reader, "urlopen", side_effect=error):
        try:
            reader.http_get(URL, timeout=1)
        except reader.BlockedError:
            return
    raise AssertionError("HTTP 429 应请求浏览器兜底")


def _run_standalone() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    failures = 0
    for test in tests:
        try:
            test()
            print(f"  ok  {test.__name__}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL  {test.__name__}: {exc}")
    print(f"\n{len(tests) - failures}/{len(tests)} 通过")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_run_standalone())
