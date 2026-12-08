# wangxuan-layout

`wangxaun-layout` 用于把 Word 或图文初稿排进秀米的可编辑草稿，沿用你选好的模板。

## 安装与调用

- 解压后，把整个 `wangxaun-layout/` 文件夹放进当前 Agent 能识别的技能目录，保留 `SKILL.md`、`scripts/`、`references/` 和 `agents/` 的相对位置。
- DeepSeek Harness 可放到当前工作区的 `.agents/skills/wangxaun-layout/`，然后在对话中输入 `/wangxaun-layout`。其他 Agent 用各自的技能入口，通用提示词见下方。[Harness 技能目录](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/skill/skill-filesystem/README.md) · [调用方式](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/client/ui-skill/README.md)

## 开始前

1. 登录秀米，打开要排版的可编辑草稿，并选好模板。手上只有模板预览时，先点「使用模板」进入副本。若同时开了多个草稿，告诉 Agent 本次的草稿标题。
2. 提供完整 Word（`.docx`）或图文初稿。正文外的原图、封面、图注、署名和审核信息一并给出。必须保留的头图、刊头或旧正文可以在消息里标明。
3. 先请 Agent 确认能识别当前草稿标题并操作这个编辑器。首次使用可选一篇测试草稿。若 Agent 只能读稿，可请它整理图文顺序和排版清单，再手动填入秀米。鼠标键盘由 Agent 操作时，等它结束后再切换窗口或编辑同一篇草稿。

## 可直接复制的提示词

> 请使用 `wangxaun-layout` 排版附件。我已登录秀米并打开可编辑草稿《填写目标草稿标题》，请沿用当前模板，按原稿放置配图和图注。标题填在秀米标题栏，正文从导语或首节开始。排完请检查手机预览、保存草稿，并重新打开同一草稿核对保存结果。此次只处理秀米草稿。

## 交付前核对

- 在手机预览里看一遍首屏、图片和文末。检查标题有无重复、图文顺序、图注、缺图或裁切，以及署名和二维码是否对应本稿。有横滑相册时，滑到最后一张。
- 看到秀米的「保存成功」后，再从列表或另一个标签页打开同一草稿，核对更新内容。若反馈缺失或重开内容不一致，先保留当前编辑页，再检查保存状态。同步公众号、推送和发布由负责人另行处理。

已有 Windows 上使用 Codex 操作 Edge 中的秀米草稿的验证。DeepSeek Harness 的安装与调用示例参考上方官方文档，实际排版取决于当前会话的浏览器或桌面操作能力。
