# 浏览器内批量排版

适用于同款导语框、分节标题、正文段落、图片和图注需要反复填充的稿件。脚本所处理的是当前秀米页面中正在编辑的原生模板组件。标题、摘要、封面、预览和保存使用秀米界面。传图可用图库界面，或按 [Edge 接入](edge-cdp.md#上传本稿配图)批量选择文件。

## 接入已打开的编辑器

1. 用能连接用户当前浏览器会话的工具，确认目标是具体的可编辑图文。记录地址栏里的完整 `#/paper/for/…/cube/…` 片段和原稿标题，画布中保留至少一个实际的原生模板组。若只在侧栏看到缩略图，先按[秀米操作](xiumi.md)插一组，再接入。保留原始文案和图序，按需通过「我的图库」上传本稿配图，核对文件名和上传结果。
2. 读取 [xiumi_batch.js](../scripts/xiumi_batch.js)，优先通过浏览器工具在目标标签页的页面上下文中执行，然后调用 `XiumiBatch.open(实际地址片段)`。DSH 等环境可通过 [Windows Edge 接入](edge-cdp.md)从 shell 预检和运行同一脚本。有桌面控制时也可以在当前页 DevTools Console 中执行，先核对所选上下文为秀米顶层页面。接入失败或无法确认目标时，改用页面控件。
3. `describe()` 返回顶层组顺序、模板类型和文字、图片槽位。槽位含组内序号、类型、完整路径和最近的 `items` 项路径，文本另有字符数和 HTML 段落数。复杂组用 `inspect(组下标)` 查看单组。例如一个 12 项作品组可以包含标题、一个内含三段的简介文本，以及交替排列的五张图和五条图注。以真实画布和路径确认写入位置。把 `snapshot()` 返回的正文组件写入本次任务的临时文件，并单独记录现有标题、摘要和封面。Console 可用 `copy(JSON.stringify(batch.snapshot()))` 取回数据后落盘。分享技能时只带技能文件，稿件数据与快照留在本次任务中。

脚本自动记录 `open`、`describe`、`inspect`、`snapshot`、`clone`、`apply`、`batch`、`rollback` 的结果。每次试排、批量写入或故障处理后，把 `XiumiBatch.log()` 导入[本次运行日志](runlog.md)。捕获脚本异常后仍可读取它，切页或重新加载脚本前先导出。画布、预览和保存状态由 Agent 核对后分别记录。

## 先试一组，再替换目标范围

在同一个页面上下文中加载脚本后运行以下步骤。示例索引和路径只说明用法。根据 `describe()` 的结果选择真实模板和正文位置。

```js
const batch = XiumiBatch.open("#/paper/for/实际编号/cube/0");
batch.describe();
```

把 `snapshot()` 导出后，为每个需要的新组单独 `clone` 一次。带外框的版式应克隆完整的外框组，沿 `describe()` 给出的字段路径，对照画布和快照确认图文槽位位于实际带边框的同一内层内容区。顶层索引相同仍需检查两条路径是否都在边框覆盖的分支下。下面假设第二个组的 `col1.items[0].col1` 是框内内容区，`verifiedImageUrl` 是已核对的本稿图库图片地址。

```js
const trial = batch.clone(1);
const framedContent = trial.col1.items[0].col1;
framedContent.items[0].txt1.text = `<p style="text-indent: 2em">${
  XiumiBatch.escapeText("此处替换为原稿里的代表性段落")
}</p>`;
framedContent.items[1].img1.src = verifiedImageUrl;
// 在前两个组之后插入试排组，保留现有组件。
batch.apply(2, 0, [trial]);
```

检查试排组在正文画布的实际位置、外层和文字样式，打开手机预览检查图文和换行，再回到编辑器。原文字有上标、链接或加粗时，按原稿核验需要保留的格式。试排确认后，可以用 `batch.rollback()` 移除它并恢复原始范围，再重新 `open` 生成全篇方案。若试排后已有人修改正文，旧会话的回退会停止。此时先检查当前画布，保留其他改动，再通过页面处理试排组。

全篇方案按原稿顺序为每组指定模板、文字、配图与图注。逐个克隆并填写，保留原生组件的布局和装饰。替换文本时沿用角色对应的段落样式，按[正文和图注样式](xiumi.md#正文和图注样式)检查含英文段落的换行、正文行间距与图注字号及颜色。带框组批量写入前，逐组核对正文、对应照片和图注的路径，确保都留在预定外框内，纯文字组也保留外框。

单段用 `apply(start, removeCount, groups)`。多段用 `batch(operations)`。所有下标都取自本次 `open` 的原始正文，从 0 开始。每个范围必须有待写入的克隆组，纯插入用 `removeCount: 0`，追加到文末时 `start` 取原组数。范围重叠或共用起点时先合并计划。

```js
const edit = XiumiBatch.open(location.hash);
const groupCount = edit.describe().length;
// 示例假设要替换原来的第 17 组。replacement、ending 已分别 clone 并填好。
edit.batch([
  { start: 16, removeCount: 1, groups: [replacement] },
  { start: groupCount, removeCount: 0, groups: ending },
]);
```

每个会话成功写入一次。脚本先校验所有范围、当前快照和组件标识，再一并更新画布。保留这次会话可调用 `rollback()` 整批恢复。写入后若页面已发生其他修改，旧会话的回退会停止。

## 浏览器版本与交付核验

- 脚本适配曾实测过的秀米 v5 AngularJS 组件结构。它用画布所属的组件数组和当前草稿数据交叉确认目标，通过 `$apply` 使画布随组件更新，克隆时重新分配 `_$uuid`。若当前页面的编辑器或字段结构不同，先按当前画布确认组件与数据的映射，无法确认时走页面控件。打开后发现草稿地址、组件引用或原正文变化时，脚本会停止写入。
- 结果要在三处核对。组件数据里的文字、图顺序正确。正文画布可选中并编辑组内内容。手机预览首屏、中段和末屏的样式一致，原稿、图片、图注逐项对得上。尤其核对模板示例、试排残留和原稿重复段。
- 按[保存与重开核验](xiumi.md#保存与重开核验)在独立页记录已保存基线、检查并发变化，再通过秀米界面保存。脚本可在相应页面运行 `await XiumiBatch.open(location.hash).fingerprint()`，返回组数与正文 SHA-256。它忽略对象字段顺序及运行时组件标识，保留正文组顺序和组件内容。每次读取重新 `open`，标题、摘要和分享封面通过界面核对。
