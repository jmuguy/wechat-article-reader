# WeChat Article Reader

一个用于读取**公开**微信公众号文章的 Claude Code / Codex Skill。输入 `mp.weixin.qq.com/s/...` 链接，输出干净的 Markdown（标题、作者、公众号、发布时间、正文、链接、图片）。

> A skill that extracts public WeChat Official Account articles into clean Markdown, with metadata and optional local image downloads. **Static-first fetch, with automatic fallback to a CDP browser when WeChat blocks the plain request.**

## 功能

- 读取 `mp.weixin.qq.com` 的公开文章，输出 Markdown
- 提取标题、作者、公众号、发布时间
- 保留标题层级、段落、强调、引用、列表、表格、链接、图片、小程序卡片
- 可将正文图片下载到本地并改为相对路径
- **静态优先 + CDP 兜底**：先用轻量 HTTP 抓取；被微信反爬拦截时，自动回退到本机 [web-access](https://github.com/) CDP 代理（你日常的 Chrome，带登录态、天然过反爬）
- 识别微信验证页和失效页面，不把错误页当成文章

## 抓取策略

脚本按顺序自动尝试：

1. **静态 HTTP** —— 快、无浏览器依赖，适合多数新分享的公开文章。
2. **CDP 浏览器兜底** —— 静态被拦截时，脚本探测本机 web-access CDP 代理（`http://localhost:3456`），用你已登录的 Chrome 读取渲染后的页面。可用 `WEB_ACCESS_CDP` 环境变量指向别的地址，或 `--no-cdp` 关闭。

CDP 兜底只在有该代理的机器上生效（通常是你日常浏览的桌面）。其他机器自动降级为纯静态，被拦时以退出码 `4` 明确报错。

## 安装

需要 Python 3.9+。

### 作为 Claude Code Skill

```bash
git clone https://github.com/jmuguy/wechat-article-reader.git
mkdir -p ~/.claude/skills/wechat-article-reader
cp -R wechat-article-reader/. ~/.claude/skills/wechat-article-reader/
python3 -m pip install -r ~/.claude/skills/wechat-article-reader/requirements.txt
```

之后把公众号链接发给 Claude Code 即可，例如：`请读取并总结这篇：https://mp.weixin.qq.com/s/...`

### 直接命令行使用

```bash
python3 scripts/read_wechat_article.py "https://mp.weixin.qq.com/s/..."                       # 打印到终端
python3 scripts/read_wechat_article.py "<URL>" --output article.md                            # 存 Markdown
python3 scripts/read_wechat_article.py "<URL>" --output article.md --images-dir images         # 存 Markdown + 本地图片
```

参数：`--timeout` 请求超时秒数（默认 25）；`--no-cdp` 禁用浏览器兜底。

## 退出码

| 码 | 含义 |
|----|------|
| 0 | 成功 |
| 1 | 读取或保存失败 |
| 2 | 缺少依赖（`pip install -r requirements.txt`） |
| 3 | 文章已保存，但部分图片下载失败 |
| 4 | 被反爬拦截且无 CDP 代理可用（需启动浏览器兜底或改用浏览器读取） |

## 使用边界

只处理无需登录即可访问的公开文章，不提供批量采集、登录态爬取或验证码绕过。请遵守微信平台规则、原作者版权与适用法律，仅在授权或合理使用范围内保存和处理内容。

## 测试

```bash
python3 tests/test_extract.py    # 无需 pytest，离线跑抽取逻辑
# 或： pytest tests/
```

## 致谢

抓取与 Markdown 抽取思路学习自 [yxdsun/wechat-article-reader](https://github.com/yxdsun/wechat-article-reader)（MIT）。本项目在其基础上重写，并新增了静态失败时的 CDP 浏览器兜底。

## License

[MIT](LICENSE)
