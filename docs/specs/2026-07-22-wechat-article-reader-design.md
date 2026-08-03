# 短 spec：wechat-article-reader skill

日期：2026-07-22 · 定级：简单件（单自包含脚本，不碰钱/鉴权/数据/删除）

## 问题
需要一个 Codex skill：提供 `mp.weixin.qq.com/s/...` 链接后，直接读取为干净 Markdown。
参考项目 [yxdsun/wechat-article-reader](https://github.com/yxdsun/wechat-article-reader)（MIT）只用静态
HTTP，遇到微信反爬（限流/老文章/环境异常）会失败。

## 改法（文件级）
- `scripts/read_wechat_article.py`：核心单文件。静态优先抓取 → 被拦截时可回退兼容的本地 CDP
  代理（默认探测 `localhost:3456`）→ 共用一套 BeautifulSoup 抽取 + Markdown 渲染。
  仅依赖 `beautifulsoup4`；CDP 调用走标准库 urllib，不加依赖。Python 3.9+ 兼容。
- `SKILL.md`：触发条件、基于 Skill 绝对路径的调用方式、退出码 4 的 Codex Browser/Chrome
  兜底指引、防提示注入。
- `agents/openai.yaml`：Codex 技能列表、快捷提示和隐式调用元数据。
- `requirements.txt` / `README.md` / `LICENSE`(MIT) / `.gitignore`
- `tests/test_extract.py` + `fixtures/`：离线测抽取/渲染/阻断识别/URL 校验，pytest 可选。

## 影响面
- 新建独立仓库，不改动任何现有项目。
- 发布：GitHub `jmuguy/wechat-article-reader`（gh 建）+ Gitee 同名（手动建空仓）双端推送（PLAYBOOK §5）。
- 安装：`~/.codex/skills/wechat-article-reader/`，使用 Skill 内部 `.venv` 安装 bs4，避免污染全局 Python。
- CDP 兜底仅在有代理的机器生效；无代理自动降级纯静态。

## 验收
1. `python3 tests/test_extract.py` 全绿。
2. 目标文章 `https://mp.weixin.qq.com/s/zxjYSGzgEoDyrcpdupEQ-w` 走**已安装的 skill** 读出完整正文。
3. 双端仓库可访问；两台机器均能调用。
