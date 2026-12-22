# 微信草稿快速操作

仅在用户要求转存时启用。先读[登录确认](wechat-draft.md#登录确认)。下面的函数运行在已获准的 Edge 扩展标签页会话中，页面内只读，控件写入仅限当前获准的稿件。不要把脚本粘贴进网页控制台。控制工具不支持某个操作时，按[页面流程](wechat-draft.md)核验后继续，不放宽权限。

## 会话与预检

1. 读取 [wechat_draft.js](../scripts/wechat_draft.js)，在支持该标签页 API 的持久 JavaScript 会话中一次定义其中的四个函数。使用电脑操作工具时，将函数声明作为会话代码，遵循当次工具文档，不从浏览器读取本机文件。复用已连接的 Edge、秀米标签页 `xm` 和微信后台 `home`，不要反复接管窗口。首次检查用 `await home.playwright.evaluate(wxLogin, expectedAccount)`，传入本次目标公众号全名。仅 `ready` 表示匹配。首页未识别、登录过期或需验证时按登录确认处理。仅靠网页出现账号文字不能判定登录。
2. 本次日志第一次运行或中断恢复时先查[条目进度](#条目进度)。已有关联稿号先核实同稿同条，不按标题自动新建。实际登录名和用户目标一致后，核对原稿标题、摘要、封面、首尾、署名和[名片图样](xiumi.md)。名片不能用落款里的 OEI-HUST 推断。只转存时遇到不符先确认，不改秀米原稿。
3. 同时有多个后台页面时按页面内容区分首页、草稿箱和文章编辑器，不能凭标签标题或路径认稿。首页通知中心可能带未读数。使用已核实的编辑器账号和「保存为草稿」入口也可验证登录。没有明确新建需求时先排除重复稿。

## 分步转存与中断恢复

- 只用当前允许的 Edge 扩展标签页接口。外层每次调用单独设置足够的时间，例如 120000 ms。控件的 timeoutMs 只限制单次控件等待。只读检查可并行，每次最多一个写操作。接管标签、检查编辑器、点击导出、截图和保存分别执行。扩展响应慢时先用列表辨认标签，再对已接入页按 ID 取回，避免重复接管。不要转用桌面窗口控制浏览器。
- **先查进度，再查实页。** 会话中断或日志仅有 start 时也要检查现有编辑页、近期草稿和未命名文章。正文已存在时，对照账号、稿号、条目、完整正文、图片顺序和名片，核实唯一对应后用 fresh=false 续做。手动保存记录可能来自用户。用户已自行另存、接手或要求停止时立即停止写入，不能自动补字段或另存。未确认归属前不动已有内容。
- 新稿点击「文章」前执行下方 --before create。已有稿跳过。打开秀米「导出」并核实选区，已在导出态不要再点。正文粘贴后不能刷新未保存的编辑页。输入下列变量时只使用本次已核实值，progress 为写入前读取的上次进度。

```js
const target = {
  account: expectedAccount, paper: paperId, channel: requestedChannel,
  card: observedCard, draft: verifiedDraftId, fresh: isNewBlankArticle,
  paste_attempted: progress.paste_attempted, test: useTestPrefix, reviewed: false
}
const transfer = wxFlow(xm, wx, target)
```

channel 和 card 分别为目标渠道和实看名片。draft 用数字字符串，新建尚无编号用 null。fresh 只用于刚建且确认空白的单篇稿。仅明确试稿使用 test。每个条目单独建会话。下表每步单独调用并查看 next，执行后及时导入 events。

| 现场 | 单步操作 | 后续 |
| --- | --- | --- |
| 续做、已有稿或多图文 | await transfer.scan() | 只读比对，核实当前条目。正文已有内容则跳过复制和粘贴 |
| 确认空白的新稿 | await transfer.copy() | 仅 copied 后记 --before paste，复用本次会话，避免复制其他文字 |
| 已核实复制结果 | await transfer.pasteOnce() | verify-paste 仅代表已发出，独立执行 await transfer.check() |
| metadata | await transfer.field('title') 或 await transfer.field('desc') | 每次只补一个空项，随后 check()，跳过已填项 |
| 封面 | await transfer.cover() | 每次只推进一个控件，按下文核对双比例 |
| 已目检并核对缩略图 | target.reviewed=true 后 await transfer.saveOnce() | verify-save 仅表示已点击。另查新回执并重开，不连点 |

超时后先只读核实，不重放写入。会话仍在用 check()，已重置就重取实时标签、核实账号和稿号并重新 scan()。发现 pending 以现场为准，无法确认就保留原页。确认确实无写入且原编辑器仍为空时，按页面流程单步恢复并记录依据。工具明确拒绝时遵循工具的停止要求，不绕过，不推断平台全面禁止操作。区分调用超时、用户中断、工具访问限制、平台报错和实际保存结果。

## 按结果继续

- `paste()` 并行读两端，核对账号、名片、稿号、选区和空白状态。复制后并行核对剪贴板与微信编辑区。正文只粘贴一次。一次读回正文、图片尺寸、图床、加载状态和封面状态。通过后 `fillFields:true` 会接着补空标题和摘要并读回，有冲突不覆盖。不并发执行剪贴板或焦点写入。
- `check-*`、`inspect-*` 或异常时停止本步写入。优先看当前页面。超时不等于失败。若自动保存分配编号，`check-draft` 的 `observed` 只作提示，核实当前账号、条目、内容和编号后更新 `target.draft`，再 `await transfer.check()`。禁止根据提示自动认领其他草稿。切换标签页、源稿更新或重连时重新登录检查、核对来源并重建会话。已粘贴时只做比对，不能再次粘贴。若明确尚未写入，修复原因后再继续。
- `wait-images` 或 `check-images` 先检查加载与报错，等实际变化后用 `check()`，不循环重贴。脚本只把加载成功的微信图床图片计作已转存，未知域名另核实。`check-text.at` 从 0 开始，表示去空白后首个差异；`check-order.changed` 从 1 开始，标记宽高比差异超过 2% 的图。相同比例无法证明图序，仍要看图、背景、图注和连续边框。`metadata` 时调用 `await transfer.metadata()` 补空项。
- 封面先按用户指定，其次原封面、正文活动主图或合影，最后才用已确认可用的学院通用封面。`coverIndex` 只提示与源封面路径唯一匹配的正文图序号（从 1 开始），微信选图器还会混入背景图，禁止按同一序号盲点。仅从正文选图时，`review-empty` 或 `review-menu` 用 `await transfer.cover()` 推进一个步骤。已在 `review-picker` 或 `review-crop` 时直接看图选取或检查双比例裁剪。控件重复、状态未知或超时只看新截图决定下一步。已有缩略图先核实，不自动替换。
- `review-thumbnail` 仅表示检测到缩略图候选。对照源图目检封面和首中末屏，检查实际标题、摘要、段落、图序、名片、缺失项以及当前条目。确认无误后设置 `target.reviewed=true` 并调用 `await transfer.saveOnce()`。每次保存前都要重新核验。历史记录可能属于旧版本，`receipt` 仅为提示。检查本次新增的手动保存记录或成功提示。**先确认保存，再重开**。同标签页重开同一条目后用 `await transfer.reopened()` 比对，另核对实际封面和图序。新标签页需重新绑定并 `scan()`。不自动发送预览或发表。

## 条目进度

在技能目录运行。点击新建、粘贴、填字段、选封面和保存前分别记 create、paste、metadata、cover、save。pending 只代表即将操作，不代表成功。有已核实微信稿号才追加 --draft $draft。重复建稿或粘贴被拒绝时回到只读核查。用本次 `run.jsonl`、秀米编号和微信条目序号（头条为 1）。在每个关键阶段及异常时读取 `nodeRepl.write(JSON.stringify(transfer.events))`，将事件数组原样作为下方 `$events` 的 JSON 字符串。日志导入会过滤额外字段、去重并拒绝混入其他草稿编号。无需等待全部完成，不导出选择区文字或剪贴板。

```powershell
python -B -X utf8 scripts/wechat_progress.py $log $paper $slot
# 仅在对应操作前单独执行，将 create 换为实际阶段
python -B -X utf8 scripts/wechat_progress.py $log $paper $slot --before create
$events | python -B -X utf8 scripts/wechat_progress.py $log $paper $slot --import-events
python -B -X utf8 scripts/xiumi_runlog.py report $log
```

进度里的 `last` 是最后一次观察，`paste_attempted` 表示已调用过粘贴流程，不代表粘贴成功。中断恢复时以实时编辑区和草稿箱为准。记录账号、登录检查、选图决定、实际保存回执和重开验收另用[运行日志](runlog.md)的 `note`。计时为操作耗时，包含工具等待；自动补标题摘要计入粘贴阶段。不要将离线测试耗时当作线上速度。
