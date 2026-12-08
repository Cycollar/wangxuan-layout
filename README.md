# wangxuan-layout 秀米图文排版技能

把 Word 或图文初稿排进已打开的秀米编辑器，沿用选定模板，交付可继续编辑的微信公众号图文草稿。适合学院网宣中的科研新闻、活动简报和获奖喜报。

[下载 ZIP](https://github.com/Cycollar/wangxuan-layout/archive/refs/heads/main.zip) · [快速开始](#快速开始) · [试排示例](examples/README.md) · [使用说明与常见问题](docs/usage.md) · [反馈问题](https://github.com/Cycollar/wangxuan-layout/issues/new/choose)

## 能做什么

- 按 Word 原稿整理标题、段落、配图和图注，沿用秀米模板的颜色和组件样式。
- 默认把稿件标题填进秀米标题栏，正文从导语、首节或配图开始。需要时可保留指定刊头、横滑相册和署名尾图。
- 检查秀米手机预览，保存草稿，再重开核对。同步、推送和发布由活动或公众号负责人另行处理。

## 快速开始

1. 下载 ZIP 并解压，或运行 `git clone https://github.com/Cycollar/wangxuan-layout.git`。把仓库里面整个 `wangxaun-layout/` 复制到 Agent 识别的技能目录。技能目录和调用名使用 **wangxaun-layout**。
2. 登录秀米，选好模板并打开可编辑草稿。把 Word 初稿和单独的配图、署名等补充材料交给 Agent。
3. 调用技能，先让 Agent 核对当前草稿标题，再开始排版。首次使用可以拿[示例稿](examples/first-layout.docx)试一遍。

| Agent | 项目级安装与调用 | 秀米操作验证 |
| --- | --- | --- |
| Codex | 放到当前工作区的 `.agents/skills/wangxaun-layout/`，在对话中选择 `$wangxaun-layout` | 已验证 Windows 上操作 Edge 中的秀米草稿 |
| DeepSeek Harness | 放到当前工作区的 `.agents/skills/wangxaun-layout/`，输入 `/wangxaun-layout` | 安装和调用方式依据官方文档，秀米排版待实测 |
| 其他 Agent | 将完整目录放到该 Agent 支持的技能路径，按它的方式调用 | 先确认能识别并操作已登录的秀米编辑器 |

DeepSeek Harness 官方文档提供了目录和调用方式的细节。[技能目录](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/skill/skill-filesystem/README.md) · [技能调用](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/client/ui-skill/README.md)

### 可直接复制的提示词

> 请使用 wangxaun-layout 排版附件。我已登录秀米并打开可编辑草稿《填写草稿标题》。沿用当前模板，按原稿放置正文、配图和图注，标题填在秀米标题栏。完成后检查手机预览，保存并重新打开同一草稿核对。这次只处理秀米草稿。

## 试排示例

[首次试排.docx](examples/first-layout.docx) 是一份虚构的图文样稿，含标题、正文、一张内嵌图和图注。[示例说明](examples/README.md) 给出操作步骤和验收结果。

```mermaid
flowchart LR
  A["准备 Word 原稿"] --> B["打开秀米可编辑草稿"]
  B --> C["套用模板并核对图文"]
  C --> D["检查手机预览"]
  D --> E["保存并重开核对"]
```

Agent 需要能操作**已登录秀米的那个浏览器会话**。如果它只能读稿，可以让它给出图文顺序和人工排版清单。上传、缩略图、首屏和文末的检查见[使用说明](docs/usage.md)。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| [wangxaun-layout/](wangxaun-layout/) | 技能入口、秀米操作参考和 Word 提取脚本 |
| [docs/usage.md](docs/usage.md) | 使用前准备、交付检查和故障排查 |
| [examples/](examples/) | 首次试排稿和验收步骤 |
| [LICENSE](LICENSE) | MIT 许可证 |
