# Windows Edge 接入

适用于 DeepSeek Harness 等能运行 shell、缺少浏览器页面脚本工具的环境。安装时复制整个 `wangxaun-layout` 目录，调用名同为 `wangxaun-layout`。本页命令从技能目录执行，需 Node.js 22.4 或更新版本。

## 连接和预检

已有启用本机调试端口的 Edge 时直接预检。普通启动的 Edge 需要用调试参数另开实例。若需关闭现有窗口，先保存手头工作，再正常退出 Edge。可用独立的持久目录保留该调试实例的登录状态。首次打开时由用户登录秀米并打开目标草稿。

```powershell
$edge = 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
$profileDir = Join-Path $env:LOCALAPPDATA 'XiumiLayout\EdgeDebug'
& $edge "--user-data-dir=$profileDir" --remote-debugging-port=9222
```

从地址栏复制实际的完整 `#/paper/for/…/cube/…` 片段。预检会读页面标题、草稿片段和顶层组数，并使用批量脚本核对编辑器与组件模型。先把返回值与实际打开的草稿比对。

```powershell
$draft = '#/paper/for/实际编号/cube/0'
node scripts/xiumi_cdp.mjs probe --draft $draft
```

| 结果 | 检查 |
| --- | --- |
| `CDP_UNAVAILABLE` | 检查独立 Edge 实例是否以调试端口启动。若端口不同，传 `--port`。受组织管理时，可在 `edge://policy` 查看开发者工具和远程调试策略。 |
| `DRAFT_NOT_FOUND`、`WRONG_DRAFT` | 在调试实例打开登录后的实际草稿，检查完整地址片段和页面是否发生导航。 |
| `AMBIGUOUS_DRAFT` | 核对编辑标签页，必要时使用先前预检返回的 `target` 值加 `--target ID`。保留原编辑页的未保存内容。 |
| `EDITOR_UNRECOGNIZED`、`MODEL_MISMATCH` | 等画布加载完毕，确认目标是 v5 编辑器且有实际模板组，再预检。仍不匹配时改用页面控件。 |

## 执行批量脚本

在任务临时目录写 UTF-8 脚本文件。脚本体支持 `await`，用 `return` 返回所需的 JSON 数据。以下用 `location.hash` 取已由接入脚本核对的草稿片段。

```js
const batch = XiumiBatch.open(location.hash);
return batch.describe();
```

```powershell
node scripts/xiumi_cdp.mjs run --draft $draft --script $taskScript
```

标准输出是含 `target` 和 `value` 的 JSON，错误输出带错误码。同一页面的多次调用共用页面上下文，可把待回退的试排会话显式存入 `globalThis`。切换、刷新或关闭页面前，用独立脚本体 `return XiumiBatch.log();` 收集 `value` 数组并导入[运行日志](runlog.md)。组件快照及任务脚本放在本次任务目录，日志只记录结果。超时后先检查画布和日志，再决定是否重试写入。

通过预检后，按[浏览器内批量排版](browser-batch.md)试排、核对预览和保存。调试连接不可用时，继续用可用的页面控件处理。

## 上传本稿配图

在已确认的编辑标签页打开目标图库。个人图库用 `--library personal`，匹配 `#imageFileUploadInput`。团队素材用 `--library team`，匹配 `#teamImageFileUploadInput`，以当前页面实际存在的控件为准。

```powershell
node scripts/xiumi_cdp.mjs upload --draft $draft --library personal -- $files
```

`$files` 是本批本地文件路径数组。返回 `selected` 表示 CDP 已将文件交给图库输入框。等待秀米上传队列结束，再按回执核对实际成功的图片。批次大小随图库反馈调整，重试前先确认具体缺哪几张。文件控件不可用时用图库界面上传。

## 核对本地文件和线上地址

能从秀米回执逐项确认时，在任务目录把对应的本地路径和线上地址记入 `receipts`。缺少逐项回执时，可用同一图库范围内的上传前、上传后地址列表 `before` 和 `after`。从本批上传成功提示、图库列表或缩略图取得地址，并确认新增条目来自本批，避免把历史图库、其他编辑者上传的图片或画布图片混进来。

```json
{
  "receipts": [{"file": "D:/任务/image-01.jpg", "url": "https://example.invalid/image-01.jpg"}],
  "before": [],
  "after": ["https://example.invalid/image-02-sz_117437.jpg"]
}
```

```powershell
python -X utf8 scripts/xiumi_assets.py $observedJson $files
```

脚本优先用逐项回执，其次只用本批新增 URL 中唯一匹配的 `-sz_<字节数>`。`batch_unique_size` 适用于已确认来自本批且按原始字节数命名的地址。重名、同大小冲突、压缩或缺少大小标记时，从图库逐项核对 `ambiguous` 和 `unconfirmed` 的文件。确认后才写入组件的 `img.src`。完整 URL 与素材清单留在任务目录，运行日志记录计数即可。
