# 短 spec：wechat-article-reader skill

日期：2026-07-22 · 定级：简单件（单自包含脚本，不碰钱/鉴权/数据/删除）

## 问题
需要一个 Claude Code skill：发我 `mp.weixin.qq.com/s/...` 链接，直接读成干净 Markdown。
参考项目 [yxdsun/wechat-article-reader](https://github.com/yxdsun/wechat-article-reader)（MIT）只用静态
HTTP，遇到微信反爬（限流/老文章/环境异常）会失败。

## 改法（文件级）
- `scripts/read_wechat_article.py`：核心单文件。静态优先抓取 → 被拦截时自动回退本机 web-access CDP
  代理（`localhost:3456`，用户日常 Chrome，带登录态）→ 共用一套 BeautifulSoup 抽取 + Markdown 渲染。
  仅依赖 `beautifulsoup4`；CDP 调用走标准库 urllib，不加依赖。Python 3.9+ 兼容。
- `SKILL.md`：触发条件、调用方式、退出码 4 的兜底升级指引、防提示注入。
- `requirements.txt` / `README.md` / `LICENSE`(MIT) / `.gitignore`
- `tests/test_extract.py` + `fixtures/`：离线测抽取/渲染/阻断识别/URL 校验，pytest 可选。

## 影响面
- 新建独立仓库，不改动任何现有项目。
- 发布：GitHub `jmuguy/wechat-article-reader`（gh 建）+ Gitee 同名（手动建空仓）双端推送（PLAYBOOK §5）。
- 安装：`~/.claude/skills/wechat-article-reader/` 于 MacBook 本机 + mac mini（`ssh mini`，Python 3.9，装 bs4）。
- CDP 兜底仅在有代理的机器生效；无代理自动降级纯静态。

## 验收
1. `python3 tests/test_extract.py` 全绿。
2. 目标文章 `https://mp.weixin.qq.com/s/zxjYSGzgEoDyrcpdupEQ-w` 走**已安装的 skill** 读出完整正文。
3. 双端仓库可访问；两台机器均能调用。
