# Contributing

[English](#english) | [中文](#中文说明)

---

<a name="english"></a>

Documentation in this repo is intentionally minimal. Read the code for implementation details. Written explanations are reserved for things that require real operational experience to understand.

## Setup

```bash
git clone https://github.com/xixiaofinland/viikkoja.git
cd viikkoja
uv sync
cp .env.example .env
```

Requires Python 3.12+ and `ffmpeg`.

## Required Secrets

- `NEWSBOT_OPENAI_API_KEY` — collection, analysis, and several text generation steps
- `NEWSBOT_ANTHROPIC_API_KEY` — daily podcast script generation (default)
- `NEWSBOT_VOLCENGINE_APP_ID` and `NEWSBOT_VOLCENGINE_ACCESS_TOKEN` — daily audio synthesis

Optional for local use:

- `NEWSBOT_RESEND_API_KEY` — email delivery
- `NEWSBOT_SUBSCRIBE_API` — subscription form
- `NEWSBOT_UNSPLASH_KEY` — homepage cover image
- `NEWSBOT_WECHAT_*` — WeChat publishing steps

## Validation

```bash
uv run ruff check src/ tests/
uv run pytest
```

## Running Locally

```bash
uv run newsbot collect --region finland
uv run newsbot run --region finland
uv run newsbot site --region finland
python -m http.server 8000 --directory data/output
```

`newsbot run` executes the full daily pipeline. `newsbot site` only rebuilds the site files from stored data without calling any LLM.

Email and WeChat publishing are disabled by default; pass `--email` and `--wechat` flags respectively to enable them. Production deployment also uses Cloudflare Workers, Resend, and several additional secrets.

## Production Notes

- GitHub Actions scheduled jobs currently run at 06:25 and 19:00 EEST (UTC+3).
- Cloudflare Workers serves the public site.
- `gh-pages` is used as a deployment cache branch, storing recent reports and publish state.

Non-obvious design decisions are in [docs/architecture-decisions.md](docs/architecture-decisions.md).

---

## 中文说明

本仓库文档有意保持精简。需要了解实现细节时请直接读代码。文字说明只保留那些需要实际运维经验才能掌握的内容。

### 环境搭建

```bash
git clone https://github.com/xixiaofinland/viikkoja.git
cd viikkoja
uv sync
cp .env.example .env
```

需要 Python 3.12+ 和 `ffmpeg`。

### 所需密钥

- `NEWSBOT_OPENAI_API_KEY` — 采集分析和多个文本生成步骤
- `NEWSBOT_ANTHROPIC_API_KEY` — 默认每日播客脚本生成
- `NEWSBOT_VOLCENGINE_APP_ID` 和 `NEWSBOT_VOLCENGINE_ACCESS_TOKEN` — 每日音频合成

可选本地功能：

- `NEWSBOT_RESEND_API_KEY` — 邮件发送
- `NEWSBOT_SUBSCRIBE_API` — 订阅表单
- `NEWSBOT_UNSPLASH_KEY` — 首页封面图
- `NEWSBOT_WECHAT_*` — 微信发布步骤

### 验证

```bash
uv run ruff check src/ tests/
uv run pytest
```

### 本地运行

```bash
uv run newsbot collect --region finland
uv run newsbot run --region finland
uv run newsbot site --region finland
python -m http.server 8000 --directory data/output
```

`newsbot run` 执行完整的每日流程。`newsbot site` 只从已存储的数据重建站点文件，不调用 LLM。

邮件和微信发布默认关闭，需分别传入 `--email` 和 `--wechat` 标志启用。生产部署还用到 Cloudflare Workers、Resend 以及若干额外密钥。

### 生产环境说明

- GitHub Actions 定时任务目前在 EEST 时间 06:25 和 19:00 运行。
- Cloudflare Workers 提供公开站点服务。
- `gh-pages` 用作部署缓存分支，存储近期报告和发布状态。

非显而易见的设计决策见 [docs/architecture-decisions.md](docs/architecture-decisions.md)。
