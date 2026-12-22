# 浏览器内批量排版

先用[快速排版](fast.md)的编号计划、同框原型和整批回退。复杂组件或局部修复才需要以下底层接口。在已建立基线的快速会话中直接取 `editor = fast.editor`，无需另开窗口或再做一次 `begin()`。

适用于同款导语框、分节标题、正文段落、图片和图注需要反复填充的稿件。脚本所处理的是当前秀米页面中正在编辑的原生模板组件。标题、摘要、封面、预览和保存使用秀米界面。传图可用图库界面，或按 [Edge 接入](edge-cdp.md#上传本稿配图)批量选择文件。

## 接入已打开的编辑器

Windows 默认在 [Edge CDP 管道会话](edge-cdp.md)中运行。执行 `session.begin()` 后，`editor.run(脚本体)` 会加载 `xiumi_batch.js`，并将批量事件自动并入本次日志。脚本体可直接使用下文示例中的 JavaScript，返回值用 `return`。同一标签页可跨调用保留 `globalThis` 上的批量会话。下文手动注入、Console 和日志导入步骤供其他接入方式使用。

1. 用能连接用户当前浏览器会话的工具，确认目标是具体的可编辑图文。记录地址栏里的完整 `#/paper/for/…/cube/…` 片段和原稿标题，画布中保留至少一个实际的原生模板组。若只在侧栏看到缩略图，先按[秀米操作](xiumi.md)插一组，再接入。保留原始文案和图序，按需通过「我的图库」上传本稿配图，核对文件名和上传结果。
2. 读取 [xiumi_batch.js](../scripts/xiumi_batch.js)，优先通过浏览器工具在目标标签页的页面上下文中执行，然后调用 `XiumiBatch.open(实际地址片段)`。DSH 等环境可通过 [Windows Edge 接入](edge-cdp.md)从 shell 预检和运行同一脚本。有桌面控制时也可以在当前页 DevTools Console 中执行，先核对所选上下文为秀米顶层页面。接入失败或无法确认目标时，改用页面控件。
3. `describe()` 返回顶层组顺序、模板类型和文字、图片槽位。槽位含组内序号、类型、完整路径和最近的 `items` 项路径，文本另有字符数和 HTML 段落数。复杂组用 `inspect(组下标)` 查看单组。例如一个 12 项作品组可以包含标题、一个内含三段的简介文本，以及交替排列的五张图和五条图注。以真实画布和路径确认写入位置。把 `snapshot()` 返回的正文组件写入本次任务的 `cache/`，并单独记录现有标题、摘要和封面。Console 可用 `copy(JSON.stringify(batch.snapshot()))` 取回数据后落盘。

脚本自动记录 `open`、`describe`、`inspect`、`snapshot`、`clone`、`apply`、`batch`、`rollback` 的结果。每次批量写入或故障处理后，把 `XiumiBatch.log()` 导入[本次运行日志](runlog.md)。捕获脚本异常后仍可读取它，切页或重新加载脚本前先导出。画布、预览和保存状态由 Agent 核对后分别记录。

## 一次组装并替换目标范围

在同一个页面上下文中加载脚本后运行以下步骤。示例索引和路径只说明用法。根据 `describe()` 的结果选择真实模板和正文位置。

```js
const batch = XiumiBatch.open("#/paper/for/实际编号/cube/0");
batch.describe();
```

遇到[框内多次图文交替](xiumi.md#图文放进同一个外框)时，先按原稿列出每框的内容顺序，例如「两段正文 → 三张照片 → 正文 → 两张照片 → 结语」。连续段落可以共用文字槽，照片之间穿插的文字需在对应位置有文字槽。若槽位不足，先保留原快照，在画布内补齐该框的子组件并核对图序。画布变动后重新 `open`、`describe` 并另存新快照，再克隆完整组。已填好内容的原组计入全文，避免重复插入或将多出的照片追加到框外。

把 `snapshot()` 导出后，为每个需要的新组单独 `clone` 一次。带外框的版式应克隆完整的外框组，沿 `describe()` 给出的字段路径，对照画布和快照确认图文槽位位于实际带边框的同一内层内容区。顶层索引相同仍需检查两条路径是否都在边框覆盖的分支下。下面假设第二个组的 `col1.items[0].col1` 是框内内容区，`verifiedImageUrl` 是已核对的本稿图库图片地址。

```js
// sections 为已核实的各组正文 HTML 和图库地址，start、removeCount 对应原画布。
const groups = sections.map(({paragraphHtml, verifiedImageUrl}) => {
  const group = batch.clone(1);
  const framedContent = group.col1.items[0].col1;
  framedContent.items[0].txt1.text = paragraphHtml;
  framedContent.items[1].img1.src = verifiedImageUrl;
  return group;
});
batch.apply(start, removeCount, groups);
```

正文 HTML 只用经过转义的原文和已核实的格式生成，纯文字使用 `XiumiBatch.escapeText`。写入后检查各组实际位置、外框和文字样式，按手机宽度检查图文和换行，核对上标、链接及加粗。秀米「预览」可能自动保存，留到全文核对并保存重开后再打开。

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
- 结果要在三处核对。组件数据里的文字、图顺序正确。正文画布可选中并编辑组内内容。手机预览首屏、中段和末屏的样式一致，原稿、图片、图注逐项对得上。尤其核对模板示例和原稿重复段。
- 按[保存与重开核验](xiumi.md#保存与重开核验)在独立页记录已保存基线、检查并发变化，再通过秀米界面保存。脚本可在相应页面运行 `await XiumiBatch.open(location.hash).fingerprint()`，返回组数与正文 SHA-256。它忽略对象字段顺序及运行时组件标识，保留正文组顺序和组件内容。每次读取重新 `open`，标题、摘要和分享封面通过界面核对。
