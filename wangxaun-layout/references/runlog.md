# 运行日志

快速入口记录阶段与 `elapsed_ms`，仅计方法执行时间。报错时另记可识别的错误码，保留每一次失败和恢复记录。两条日志之间还可能包含 Agent 看稿、看图、判断和等待用户回复等时间。建稿包含接入，阶段耗时不能直接相加。自动截图和重开比对完成后仍需记录人工核验结果。凭据不进日志或任务脚本。

每次使用技能排版时，`start` 创建独立任务目录及其中的 `run.jsonl` 和 `cache/`。日志每行记录带 UTC 时间的阶段、结果、计数或观察现象。画布、手机预览及 DevTools 的临时截图，调试导出，临时 PowerShell 或 JavaScript 脚本，Word 提取副本、组件备份及图片匹配清单，都写入本次 `cache/`。用户的原始素材与需保留的交付文件放在缓存目录之外。

## 创建与追加

以下是 PowerShell 示例，从技能目录运行。其他环境同样可用 Python 3，记住 `start` 返回的路径并在后续命令中复用。没有可用的文件写入工具时，在聊天中用同样的字段保留操作结果和失败原因。

```powershell
$log = python -X utf8 scripts/xiumi_runlog.py start
$cache = Join-Path (Split-Path -Parent $log) 'cache'
python -X utf8 scripts/xiumi_runlog.py note $log target ok --detail '已核对目标为当前可编辑草稿'
python -X utf8 scripts/xiumi_runlog.py note $log compose start
```

若系统临时目录在 DSH 等环境中不可写，用 `start --dir '已有可写的父目录'`。每次仍创建独立的任务目录。

对可能中断的操作先记 `start`，看到结果再记 `ok` 或 `error`。可选环节跳过时用 `skipped` 并注明理由。失败后另记重试或改走页面操作的结果，让旧错误和恢复记录都保留下来。

| 阶段 | 日志需要说明的内容 |
| --- | --- |
| `target`、`template` | 记录指定或自动选模、当前标签、会员资格核对、放宽原因、所选模板是否进入目标稿。候选图只放本次缓存，不建跨任务选模记录，不读取过往日志查重。 |
| `assets` | 图片预期数量、上传或复用成功的数量、缺失位置。 |
| `prepare`、`compose` | 使用脚本或页面控件。原稿覆盖、批量写入的范围、组数和可编辑性，失败后是否回退或切换方式。 |
| `audit`、`coverage` | 脚本执行结果和实际问题数分开记录。首轮与重开核对分别看 `audit.json` 和 `audit-reopened.json`，结合实稿检查警告。 |
| `metadata` | 标题、摘要和分享封面是否换成稿件信息，是否发现模板示例仍在。 |
| `preview` | 手机预览是否打开，首屏、中段、末屏是否通过。查看 `widths.json` 里的标题行数及横向溢出，记录实际目检结果。采用外框版式时，记录图文是否同框、边线是否连续，以及漏框或断框的位置。 |
| `save`、`reopen` | 分别记录保存前基线比对、保存回执，以及独立重开后的内容和图片情况。 |
| `mcp_coverage`、`mcp_result` | 只在[已保存稿核对或小改](mcp.md)时记录。检查已定位、未定位、空白差异和画布额外项目，区分收到回执与独立读回。未核实的 `mcp-pending.json` 会阻止清理。 |

微信快速转存按[条目进度](wechat-fast.md#条目进度)导入计时事件，复用 report 统计。转存微信时沿用同一份日志，单独转存也从 `start` 开始。先用 `wechat_login` 记录登录检查结果和目标账号，未通过时记录原因，恢复后追加复核结果。不要记录登录二维码、验证码或凭据。用 `wechat_target`、`wechat_paste`、`wechat_cover`、`wechat_save`、`wechat_reopen` 区分两端进度。记录账号、草稿编号、正文差异、图片加载与图序、封面来源、保存回执和重开结果。按[转存公众号草稿](wechat-draft.md)说明实看范围，不写登录参数、剪贴板全文或预览收件人。

## 合并脚本事件

默认 Edge 管道的 `editor.run()`、`editor.state()` 和核验页会自动导入批量事件。开始时的 `before-*.json`、保存前的 `expected-*.json` 和重开的 `reopened-*.json` 在本次缓存。仍需记录素材回执、全文组装、保存结果、手机预览和重开差异。结束管道会话后再执行清理。独立浏览器配置保留在本机，不放进缓存、仓库或交付包。

浏览器批量脚本自动记录组件定位、探查、快照、克隆、写入和回退。读取 `XiumiBatch.log()` 并把返回的 JSON 数组传给现有浏览器工具，或在 Console 执行 `copy(JSON.stringify(XiumiBatch.log()))`。把结果写入本次的 `cache/browser-events.json`，再导入同一日志。可以重复导入，同一条浏览器事件只写一次。刷新或关闭标签页前导出，浏览器事件暂存在当前页面内存中。

```powershell
python -X utf8 scripts/xiumi_runlog.py import-browser $log $browserEventsFile
Get-Content -LiteralPath $log -Encoding UTF8 -Tail 20
```

出现 `WRONG_DRAFT` 时检查 URL 与前台标签页。`EDITOR_UNRECOGNIZED` 或 `MODEL_MISMATCH` 时看已匹配的组件数，确认是否打开了编辑器、是否已插入模板、画布和模型是否一致。`STALE_DRAFT` 时重新读取正文并检查现有改动。`INVALID_RANGE`、`OVERLAPPING_RANGES`、`TEMPLATE_GROUP_INVALID` 或组件标识报错时核对原始组下标并重建相应组件。脚本载入或连接阶段本身失败时，Agent 用 `note` 记录错误表现及后来采取的操作。

交付时给出日志路径及最后一个完成阶段。未完成时说明当前卡在哪个阶段、最近的错误码或页面现象，并注明重试或退出前可确认的草稿状态。

## 复盘耗时

需要优化速度时，读取指定任务的一份日志。此命令只读，清理缓存后仍可用。

```powershell
python -B -X utf8 scripts/xiumi_runlog.py report $log
```

`wall_ms` 从最早记录或可推算的调用开始算到末条 Agent 记录。`timed_ms` 合并有耗时记录的重叠区间，建稿里包含的接入、传图和扫描只计一次。`preview_ms` 统计手机预览采集，`outside_preview_ms` 是其余已计时部分。`untimed_ms` 包括判断、没有计时的准备、等待回复和手动修复，不能直接当作可节省时间。报告不输出稿件正文、图片路径或备注。

先看 `errors`、`longest_calls` 和 `longest_gaps`。用 `stage_ms` 核对各环节，按阶段各自合并，**不同阶段可能重叠，不可求和**。启动读 Word 和生成编号图看 `read_word`，选款可同时跑 `cover_options`，`upload` 只计选择上传文件，`collect` 另计等待队列和匹配。保存分开看 `save_baseline`、`receipt` 和 `server_read`，分别是点击前核对、保存到回执、重新读取服务器稿件。旧日志没有这些字段时不要按耗时为零解读。

## 完成清理

- 本次新开的只读核对页、预览页和测试窗口用完即关。编辑页在保存、独立重开及预览核验结束后关闭。在独立交互终端执行 `exit()`，等到终端返回退出码，让 `edge()` 的 `finally` 完成 `context.close()`。连接用户浏览器时只关闭自己新建的临时页，保留原窗口和用户接手的页面。
- 退出后检查本次启动的进程及顶层窗口。用启动时间、进程号、父子关系及独立配置路径核对归属。发现残留先正常关闭，再复查。不能只看任务栏或主窗口标题，也不要按浏览器名称批量结束进程。
- Windows 上即使浏览器进程已退出，Alt+Tab 也可能保留旧标题或空白卡片。结束独立排版会话后，在不打断用户操作时用 Ctrl+Alt+Tab 查看切换器，按 Esc 退出并恢复原窗口状态。无法查看时如实说明核验范围。发现残留先区分真实窗口与失效卡片，处理后重新打开切换器确认。不要例行重启资源管理器。有未保存内容、仍在使用或归属不明时保留并说明。确认关闭后在本次日志记录核验结果，再执行清理。
- GitHub 同步使用临时克隆时，核实远端提交、工作区干净且无待保留文件后，检查本次创建的临时目录绝对路径和链接，只清理本次临时克隆与归档。不得清除登录配置或用户仓库。

完成本次任务要求的预览及保存核验后，先导入最后一批浏览器事件，并交付或留存用户明确要求保留的文件。如果工具已在工作区的共享 `.tmp/` 生成截图、临时脚本或提取副本，先核对路径和来源，将本次生成的中间文件移入本次 `cache/`。交付前由 Agent 主动运行以下命令，移除本次 `cache/`，保留 `run.jsonl` 及其清理记录。

```powershell
python -X utf8 scripts/xiumi_runlog.py finish $log
```

保存或重开验收失败、仍需续排或回退时，保留本次缓存。遇到文件占用先关闭本次使用的临时文件后重试。任务日志和缓存留在本机，分享技能时只带技能文件。
