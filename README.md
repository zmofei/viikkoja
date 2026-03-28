# viikkoja.fi

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

`viikkoja` 是一个 AI 辅助的芬兰新闻中文摘要，面向在芬兰生活的华人。

网站：[viikkoja.fi](https://viikkoja.fi)

## 工作原理

流水线分四个阶段运行：

1. **采集** — 从芬兰 RSS 源和新闻 API 抓取文章
2. **分析** — 用 LLM 对内容评分和筛选，选出当日报道
3. **生成** — 生成中文摘要、音频（TTS）和站点 HTML
4. **分发** — 发布到 Cloudflare Pages，发送邮件/微信，更新 RSS

系统有两种运行模式：

- **每日简报** — 全自动，每天早晚各一次，无需人工干预
- **播客深度报道** — 对话风格，制作频率较低，流水线中设有多个人工审核节点

代码库文档有意保持精简，代码本身是最终依据。非显而易见的设计决策记录在 [docs/architecture-decisions.md](docs/architecture-decisions.md)。

## 参与贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可证

[MIT](LICENSE)
