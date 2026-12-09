# 运行日志

每次使用技能排版时，`start` 创建独立任务目录及其中的 `run.jsonl` 和 `cache/`。日志每行记录带 UTC 时间的阶段、结果、计数或观察现象。画布、手机预览及 DevTools 的临时截图，调试导出，临时 PowerShell 或 JavaScript 脚本，Word 提取副本、组件备份及图片匹配清单，都写入本次 `cache/`。用户的原始素材与需保留的交付文件放在缓存目录之外。

## 创建与追加

以下是 PowerShell 示例，从技能目录运行。其他环境同样可用 Python 3，记住 `start` 返回的路径并在后续命令中复用。没有可用的文件写入工具时，在聊天中用同样的字段保留操作结果和失败原因。

```powershell
$log = python -X utf8 scripts/xiumi_runlog.py start
$cache = Join-Path (Split-Path -Parent $log) 'cache'
python -X utf8 scripts/xiumi_runlog.py note $log target ok --detail '已核对目标为当前可编辑草稿'
python -X utf8 scripts/xiumi_runlog.py note $log trial start
```

若系统临时目录在 DSH 等环境中不可写，用 `start --dir '已有可写的父目录'`。每次仍创建独立的任务目录。

对可能中断的操作先记 `start`，看到结果再记 `ok` 或 `error`。可选环节跳过时用 `skipped` 并注明理由。失败后另记重试或改走页面操作的结果，让旧错误和恢复记录都保留下来。

| 阶段 | 日志需要说明的内容 |
| --- | --- |
| `target`、`template` | 是否确认了目标草稿。模板来自样刊、收藏或系统组件，是否确实进入正文。 |
| `assets` | 图片预期数量、上传或复用成功的数量、缺失位置。 |
| `trial`、`compose` | 使用脚本或页面控件。试排是否在画布可编辑，批量写入的范围，失败后是否回退或切换方式。 |
| `metadata` | 标题、摘要和分享封面是否换成稿件信息，是否发现模板示例仍在。 |
| `preview` | 手机预览是否打开，首屏、中段、末屏是否通过。采用外框版式时，记录图文是否同框、边线是否连续，以及漏框或断框的位置。 |
| `save`、`reopen` | 分别记录保存前基线比对、保存回执，以及独立重开后的内容和图片情况。 |

## 合并脚本事件

浏览器批量脚本自动记录组件定位、探查、快照、克隆、写入和回退。读取 `XiumiBatch.log()` 并把返回的 JSON 数组传给现有浏览器工具，或在 Console 执行 `copy(JSON.stringify(XiumiBatch.log()))`。把结果写入本次的 `cache/browser-events.json`，再导入同一日志。可以重复导入，同一条浏览器事件只写一次。刷新或关闭标签页前导出，浏览器事件暂存在当前页面内存中。

```powershell
python -X utf8 scripts/xiumi_runlog.py import-browser $log $browserEventsFile
Get-Content -LiteralPath $log -Encoding UTF8 -Tail 20
```

出现 `WRONG_DRAFT` 时检查 URL 与前台标签页。`EDITOR_UNRECOGNIZED` 或 `MODEL_MISMATCH` 时看已匹配的组件数，确认是否打开了编辑器、是否已插入模板、画布和模型是否一致。`STALE_DRAFT` 时重新读取正文并检查现有改动。`INVALID_RANGE`、`OVERLAPPING_RANGES`、`TEMPLATE_GROUP_INVALID` 或组件标识报错时核对原始组下标并重建相应组件。脚本载入或连接阶段本身失败时，Agent 用 `note` 记录错误表现及后来采取的操作。

交付时给出日志路径及最后一个完成阶段。未完成时说明当前卡在哪个阶段、最近的错误码或页面现象，并注明重试或退出前可确认的草稿状态。

## 完成清理

完成本次任务要求的预览及保存核验后，先导入最后一批浏览器事件，并交付或留存用户明确要求保留的文件。如果工具已在工作区的共享 `.tmp/` 生成截图、临时脚本或提取副本，先核对路径和来源，将本次生成的中间文件移入本次 `cache/`。交付前由 Agent 主动运行以下命令，移除本次 `cache/`，保留 `run.jsonl` 及其清理记录。

```powershell
python -X utf8 scripts/xiumi_runlog.py finish $log
```

保存或重开验收失败、仍需续排或回退时，保留本次缓存。遇到文件占用先关闭本次使用的临时文件后重试。任务日志和缓存留在本机，分享技能时只带技能文件。
