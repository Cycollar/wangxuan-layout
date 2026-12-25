"""Interactive fast path for one Xiumi job. Keep the same Edge context until review finishes."""

import code
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
import json
from pathlib import Path
import re
from time import monotonic

from xiumi_assets import match_assets
from xiumi_controls import Controls, IMAGE_KEY, TOP
from xiumi_design import arrange
from xiumi_edge import Session, edge
from xiumi_layout import template_brief
import xiumi_mcp as mcp
from xiumi_plan import PlanError, bind_images, catalog, check_components, from_word, make_plan, slots_in
from xiumi_proofs import phone_sheets, photo_sheets
from xiumi_reader import capture_albums, phone_widths
from xiumi_runlog import append_entries, now
from xiumi_sections import propose, reading, summarize
from xiumi_templates import DRAFT, TemplateShop


def changed_paths(a, b, path=()):
    """Point to differences without printing manuscript content or treating URL changes as equal."""
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted((a.keys() | b.keys()) - {"$$hashKey", "_$uuid"}):
            if not path and key == "fingerprint":
                continue
            if key not in a or key not in b:
                yield (*path, key)
            else:
                yield from changed_paths(a[key], b[key], (*path, key))
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            yield (*path, "length")
        for i, (left, right) in enumerate(zip(a, b)):
            yield from changed_paths(left, right, (*path, i))
    elif a != b or type(a) is not type(b):
        yield path


def difference_kind(path, before, after):
    """Hints for explicit review only. Never change the strict comparison or server baseline."""
    item = path[:1] == ("items",)
    cover = path == ("cover",) or (len(path) == 2 and path[0] == "covers" and path[1] in (0, 1))
    if not item and not cover:
        return "other"
    if item and path[-2:] in (("_comp", "$$tnEditingAttr"), ("$$tnEditingAttr", "selected")):
        if path[-1] == "selected" and path[-3:] != ("_comp", "$$tnEditingAttr", "selected"):
            return "other"
        try:
            for key in path[:-1]:
                before, after = before[key], after[key]
            values = [d[path[-1]] for d in (before, after) if path[-1] in d]
        except (KeyError, IndexError, TypeError):
            return "other"
        if path[-1] == "$$tnEditingAttr":
            if not all(isinstance(d, dict) and set(d) == {"selected"} for d in values):
                return "other"
            values = [d["selected"] for d in values]
        return "selection" if values and all(type(v) is bool for v in values) else "other"
    for key in path:
        try:
            before, after = before[key], after[key]
        except (KeyError, IndexError, TypeError):
            return "other"
    if not isinstance(before, str) or not isinstance(after, str):
        return "other"
    if path[-3:] == ("_comp", "_viewport", "_FRONTVIEW") and all(
            re.fullmatch(r"b\d+:[\da-f:]+", s) for s in (before, after)):
        return "frontView"
    if ((cover or path[-1] == "src" and re.fullmatch(r"img\d+", str(path[-2]))) and
            before == "https:" + after and re.fullmatch(r"//img\.xiumi\.us/xmi/[^\s\\]+", after)):
        return "imageProtocol"
    return "other"


def render_rows(bound, inventory):
    """One shared group and item numbering for the editor, phone and targeted repair."""
    rows = []
    for block in bound["blocks"]:
        original = inventory["groups"][block["source"]]["slots"]
        row = []
        for index, slot in enumerate(slots_in(block)):
            if slot is None:
                row.append({"kind": original[index]["kind"], "decoration": True})
            elif slot["kind"] == "text":
                row.extend(slot["paragraphs"])
            else:
                row.append(slot)
        rows.append(row)
    return rows


def phone_refs(bound, inventory):
    refs = []
    for index, row in enumerate(render_rows(bound, inventory)):
        block = bound["blocks"][index]
        design = inventory["groups"][block["source"]].get("design", {})
        framed = bool(design.get("bordered") and (block.get("frame") or block.get("flow")))
        for part, value in enumerate(row):
            if value.get("decoration"):
                continue
            ref = {"group":bound["replace"][0]+index, "part":part, "framed":framed}
            if value.get("kind") == "image":
                ref.update(url=value["url"], role="image")
            else:
                ref.update(text="".join(r["text"] for r in value["runs"]), role=value["role"])
            refs.append(ref)
    return refs


def audit_canvas(editor, bound, inventory):
    """Compare the rendered text, formatting and editable pictures with the source plan."""
    editor._guard()
    rows = render_rows(bound, inventory)
    script = Path(__file__).with_name("xiumi_audit.js").read_text(encoding="utf-8")
    result = editor.page.locator(TOP).evaluate_all(script.replace("__IMAGE_KEY__", IMAGE_KEY), {
        "start": bound["replace"][0], "rows": rows, "lineHeight": bound["lineHeight"]})
    editor._guard()
    return result


def timed(stage):
    def decorate(fn):
        @wraps(fn)
        def call(self, *args, **kwargs):
            start = monotonic()
            self.note(stage, "start")
            try:
                result = fn(self, *args, **kwargs)
            except Exception as exc:
                code = re.match(r"(?:PAGE_SCRIPT_FAILED )?([A-Z][A-Z_0-9]{2,63})\b", str(exc))
                details = exc.context if isinstance(exc, PlanError) else {}
                reason = code[1] if code else stage.upper() + "_INPUT" if isinstance(exc, ValueError) else None
                self.note(stage, "error", error=type(exc).__name__, code=reason, **details,
                          elapsed_ms=round((monotonic()-start)*1000))
                raise
            self.note(stage, "ok", elapsed_ms=round((monotonic()-start)*1000))
            return result
        return call
    return decorate


class FastLayout:
    def __init__(self, context, log):
        self.context, self.log = context, Path(log)
        self.cache = self.log.parent / "cache"
        self.shop = self.session = self.controls = self.editor = self.page = None
        self.parts, self.assets = [], {}
        self.outline, self.reading, self.design = {}, "", {}
        self.plan = self.inventory = self.saved = None
        self.composed = self.signed = self.fields = False
        self.reviewable = self.reopened_checked = False
        self._resumed = False
        self._revision = None
        self._pending_patch = self._undo_patch = None
        self._trial = None

    def note(self, stage, status, **details):
        append_entries(self.log, [{"time": now(), "source": "agent", "stage": stage,
                                   "status": status, **details}])

    def _cache(self, name, value):
        path = self.cache / name
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @timed("labels")
    def labels(self):
        if (self.cache / "mcp-pending.json").exists():
            raise RuntimeError("MCP_PENDING 请用原稿编号接入，只读核对上次提交")
        if self.session or self.shop:
            raise RuntimeError("请复用当前会话")
        self.shop = TemplateShop(self.context, self.log)
        self.page = self.shop.page
        return self.shop.open()

    @timed("sheet")
    def sheet(self, tags):
        self.shop.outline = self.outline
        return self.shop.select(tags)

    @property
    def fit(self):
        return template_brief(self.outline, self.shop.batch) if self.shop and self.shop.batch else {}

    @timed("pick")
    def pick(self, number):
        return self.shop.pick(number)

    @timed("create")
    def create(self, *, reviewed, button="另存给自己", images=()):
        if self.session or reviewed is not True or not self.shop.member_free():
            raise RuntimeError("请先核对单套预览、账号与免费使用权益，仅新稿可建稿")
        return self.connect(self.shop.create(button), images=images)

    def connect(self, created, *, images=()):
        match = DRAFT.fullmatch(created.url)
        if (not match or not self.shop.attempted or created.url in self.shop.existing or
                self.shop.created_pages() != [created]):
            raise RuntimeError("请核对本次新建的唯一草稿")
        return self.open(match.group(1), created, images=images)

    @timed("target")
    def open(self, draft, created=None, *, images=()):
        if self.session:
            raise RuntimeError("请核对已有目标稿，不重复打开")
        self.session = Session(self.context, draft, self.log, created_page=created)
        self.editor = self.session.editor
        self.page = self.editor.page
        self.controls = Controls(self.editor)
        baseline = self.session.begin()
        if (self.cache / "mcp-pending.json").exists():
            self.session.baseline = None
            record = json.loads((self.cache / "mcp-pending.json").read_text(encoding="utf-8"))
            if record["canvas"]["draft"] != draft:
                raise RuntimeError("MCP_TARGET 槽位记录与目标稿不一致，请使用原稿号")
            return {"draft": draft, "resume": "已有槽位提交记录，只读执行 fast.mcp_verify(reader)"}
        if (self.cache / "save-attempt.json").exists():
            self._resumed = True
            self.session.baseline = None
            record = json.loads((self.cache / "save-attempt.json").read_text(encoding="utf-8"))
            if record.get("draft") != draft:
                raise RuntimeError("WRONG_DRAFT 保存记录与目标稿不一致，请使用本稿的任务日志")
            return {"draft": draft, "resume": "已尝试保存，只读执行 fast.recheck_save()"}
        selected = self.upload(images) if images else None
        return {"draft": draft, "title": baseline["title"], "upload": selected,
                "components": self.scan() if baseline["fingerprint"]["groups"] else "空稿，请先插入模板"}

    @timed("scan")
    def scan(self):
        if self.session.baseline is None:
            raise RuntimeError("请先核对双页基线")
        self.design = {}
        self.inventory = self.editor.plan("inventory")
        self._cache("components.json", self.inventory)
        return catalog(self.inventory["groups"])

    @timed("mcp_check")
    def mcp_check(self, reader, *, reopened=False):
        """Cross-check the saved draft. Unsubmitted canvas edits stay in the Edge workflow."""
        if reopened:
            if not self.saved or not self.reopened_checked:
                raise RuntimeError("MCP_BASELINE 请先核对已保存稿的独立重开页")
            editor, baseline = self.session.check, self.saved["reopened"]
        else:
            if not self.session or self.session.baseline is None:
                raise RuntimeError("MCP_BASELINE 需要已核实的保存版本")
            editor, baseline = self.editor, self.session.baseline
        if editor.state()!=baseline:
            raise RuntimeError("MCP_STALE 编辑页已有变化，请保留现场并核对")
        server,canvas,info = mcp.review(editor,reader)
        if editor.state()!=baseline:
            raise RuntimeError("MCP_STALE 核对期间画布发生变化")
        result = mcp.summary(server,canvas,info)
        self.note("mcp_coverage","ok",**result)
        self._cache("mcp-alignment.json",info)
        return result

    @timed("mcp_preflight")
    def mcp_preflight(self, reader, replacements):
        """Return arguments only. The connected Xiumi tool must perform the remote dry run."""
        self._trial = None
        if (not self.session or self.composed or self.saved or self.controls.uploading or
                self.session.baseline is None or self.editor.state()!=self.session.baseline or
                (self.cache / "mcp-pending.json").exists()):
            raise RuntimeError("MCP_BASELINE 需要独立接入的已保存稿，禁止两边同时写稿")
        server,canvas,info = mcp.review(self.editor,reader)
        request = mcp.preflight(server,canvas,replacements)
        self._trial = (server,canvas,dict(replacements))
        self.note("mcp_coverage","ok",**mcp.summary(server,canvas,info))
        return request

    @timed("mcp_submission")
    def mcp_submission(self, reader, raw, *, checked):
        """Lock the browser before returning a reviewed payload. Never dispatch or retry it here."""
        if (checked is not True or not self._trial or self.composed or self.controls.uploading or
                self.session.baseline is None or self.editor.state()!=self.session.baseline):
            raise RuntimeError("MCP_REVIEW 请核对授权、稿号、原文、预检结果和未保存改动")
        server,canvas,replacements = self._trial
        self._trial = None
        request = mcp.check_submission(reader,self.editor,self.session.check,server,canvas,replacements,raw)
        with (self.cache / "mcp-pending.json").open("x",encoding="utf-8") as out:
            json.dump({"server":server,"canvas":canvas,"replacements":replacements},out,ensure_ascii=False)
        self.session.baseline = None
        return request

    def _mcp_record(self, reader):
        marker = self.cache / "mcp-pending.json"
        if not marker.is_file() or not self.session or self.session.baseline is not None:
            raise RuntimeError("MCP_NO_RECORD 请检查本次槽位提交记录")
        record = json.loads(marker.read_text(encoding="utf-8"))
        server, canvas = record["server"], record["canvas"]
        if reader.account!=server["account"] or self.session.check.url!=(
                "https://xiumi.us/studio/v5"+canvas["draft"]):
            raise RuntimeError("MCP_TARGET 恢复记录的账号或稿号不匹配")
        return marker, record

    @timed("mcp_verify")
    def mcp_verify(self, reader, updated_slots=None):
        marker, record = self._mcp_record(reader)
        server, canvas = record["server"], record["canvas"]
        receipt = marker.with_suffix(".receipt")
        if updated_slots is not None:
            valid = (isinstance(updated_slots, list) and all(isinstance(n, str) for n in updated_slots)
                     and sorted(updated_slots) == sorted(record["replacements"]))
            # Store the verdict before navigation. An interrupted reload must not erase a receipt.
            receipt.write_text("match" if valid else "mismatch", encoding="utf-8")
        self.session.check._guard()
        self.session.check.navigate()
        latest,current,_ = mcp.review(self.session.check, reader)
        result = mcp.verify_change(server,canvas,latest,current,record["replacements"])
        result["receipt"] = receipt.is_file()
        if result["receipt"] and receipt.read_text(encoding="utf-8") != "match":
            result["verified"] = False
            result["checks"]["receipt"] = False
        self.note("mcp_result","ok" if result["verified"] else "error", **result)
        if result["verified"]:
            self.session.backup("mcp-verified",record)
            marker.unlink()
            receipt.unlink(missing_ok=True)
        return result

    @timed("mcp_unsent")
    def mcp_unsent(self, reader, *, confirmed):
        """Release an explicitly abandoned payload only if the server never moved."""
        marker, record = self._mcp_record(reader)
        if confirmed is not True or marker.with_suffix(".receipt").exists():
            raise RuntimeError("MCP_PENDING 未能确认请求从未发出，只读核对提交结果")
        check = self.session.check
        check._guard()
        check.navigate()
        _, current, _ = mcp.review(check, reader, expected=record["server"])
        if current != record["canvas"] or mcp.native(self.editor) != current:
            raise RuntimeError("MCP_STALE 双页与原记录不一致，保留现场")
        self.session.backup("mcp-unsent", record)
        marker.unlink()
        return {"submitted": False, "changed": []}

    @timed("source")
    def source(self, parts, *, genre=None):
        if self.composed or self.controls and self.controls.uploading:
            raise RuntimeError("已写入正文或有待确认的上传，请先核对或回退")
        parts = [dict(p, file=str(p["file"])) if p.get("file") else p for p in parts]
        rows, outline = summarize(parts, genre)
        self.parts, self.outline, self.design = parts, outline, {}
        if self.shop:
            self.shop.outline = outline
        self.plan = None
        self._cache("source.json", self.parts)
        self.reading = reading(self.parts, rows)
        return rows

    @timed("arrange")
    def arrange(self, *, replace, outline=None, **options):
        """Use only cached component information. Review design and plan before stage."""
        if self.composed:
            raise RuntimeError("正文已写入，请先核对当前画布")
        self.design = {}
        plan, self.design = arrange(self.parts, self.inventory, self.outline if outline is None else outline,
                                    replace=replace, **options)
        self._cache("design.json", self.design)
        self.note("components", "ok", group=self.design["body"], rejected=self.design["rejected"][:12])
        return plan

    @timed("propose")
    def propose(self, *, outline=None, **options):
        """Return ordinary stage arguments. No implicit upload, write, or account selection."""
        if self.composed:
            raise RuntimeError("正文已写入，请先核对当前画布")
        return propose(self.parts, self.inventory, self.outline if outline is None else outline, **options)

    @timed("photo_sheets")
    def photos(self):
        return photo_sheets(self.parts, self.cache)

    def _accept(self, matches):
        self._cache("matches.json", matches)
        missing = [Path(row["file"]).name for row in matches if row["status"] != "matched"]
        if not missing:
            self.assets.update({row["file"]: row["url"] for row in matches})
        self.note("assets", "error" if missing else "ok", expected=len(matches), missing=len(missing))
        return {"matched": len(matches)-len(missing), "unconfirmed": missing}

    def reuse(self, receipts):
        """Import already-verified file/URL pairs. Never guess from filenames."""
        return self._accept(match_assets([Path(f) for f in receipts], {
            "receipts": [{"file": str(f), "url": url} for f, url in receipts.items()]}))

    @timed("upload")
    def upload(self, images):
        if not images or self.session.baseline is None or self.composed:
            raise ValueError("请在已核验的草稿中选择本稿的图片编号")
        paths = {}
        for i in images:
            if type(i) is not int or not 1 <= i <= len(self.parts) or not self.parts[i-1].get("file"):
                raise ValueError(f"原稿图片编号有误 {i}")
            path = Path(self.parts[i-1]["file"]).resolve(strict=True)
            if str(path) not in self.assets:
                paths[path] = None
        return self.controls.upload(list(paths)) if paths else {"selected": 0}

    @timed("prepare")
    def stage(self, groups, replace, *, upload=False, **options):
        if self.composed or self.session.baseline is None or not self.inventory:
            raise RuntimeError("请确认模板组和当前写入状态")
        self.plan = None
        plan = make_plan(self.parts, groups, replace, **options)
        check_components(plan, self.inventory, groups)
        plan["fingerprint"] = self.inventory["fingerprint"]
        files = list(dict.fromkeys(s["file"] for b in plan["blocks"] for s in slots_in(b)
                                  if s and s["kind"] == "image" and s["file"] not in self.assets))
        if upload and files:
            self.controls.upload(files)
        # The browser continues the transfer while Python persists the plan and
        # the editor checks component paths. Playwright itself stays on one thread.
        self._cache("plan.json", plan)
        self.plan = plan
        if self.controls.uploading:
            if self.editor.state()["fingerprint"] != plan["fingerprint"]:
                self.plan = None
                raise RuntimeError("STALE_DRAFT 请核对画布，传图可能已完成，勿重传")
        return {"groups": len(groups), "unbound": len(files),
                "uploadPending": bool(self.controls.uploading)}

    @timed("collect")
    def collect(self, receipts=(), *, verified_batch=False):
        return self._accept(self.controls.collect(receipts, verified_batch=verified_batch))

    @timed("compose")
    def compose(self, *, checked):
        if (checked is not True or not self.plan or self.composed or
                self.controls.uploading or self.session.baseline is None):
            raise RuntimeError("请核对原文、字重、图片与计划，确保上传已确认且正文尚未写入")
        result = self.editor.plan("compose", bind_images(self.plan, self.assets))
        self.composed = True
        self._pending_patch = self._undo_patch = None
        return result

    def rollback(self):
        if not self.composed or self.signed or self.fields or self.session.baseline is None:
            raise RuntimeError("请检查当前稿及备份，不能自动回退")
        result = self.editor.plan("rollback")
        self.composed = False
        return result

    @timed("audit")
    def audit(self, *, reopened=False):
        if not self.composed or not self.plan or (reopened and not self.saved):
            raise RuntimeError("请在全文写入后检查画布，重开核对须先保存成功")
        editor = self.session.check if reopened else self.editor
        if reopened:
            self.reopened_checked = False
            if editor.state() != self.saved["reopened"]:
                raise RuntimeError("STALE_DRAFT 重开页已变化，请重新核对")
        bound = self.plan if self._resumed else bind_images(self.plan, self.assets)
        result = audit_canvas(editor, bound, self.inventory)
        self._cache("audit-reopened.json" if reopened else "audit.json", result)
        self.note("coverage", "error" if result["issues"] else "ok", reopened=reopened,
                  issues=len(result["issues"]), warnings=len(result["warnings"]),
                  problems=result["issues"][:12])
        if reopened:
            self.reopened_checked = not result["issues"]
        return result

    @timed("plan_repairs")
    def plan_repairs(self, changes):
        """Review native style deltas. Never take a raw DOM path or manuscript from preview notes."""
        self._pending_patch = None
        if not self.composed or self.saved or self.session.baseline is None:
            raise RuntimeError("REPAIR_BASELINE 已保存稿请先通过重开核验，再开始返修")
        if not isinstance(changes, list) or not changes:
            raise ValueError("REPAIR_EMPTY 请提供要核对的组号、项号及样式")
        bound = self.plan if self._resumed else bind_images(self.plan, self.assets)
        refs = {(r["group"],r["part"]):r["role"] for r in phone_refs(bound,self.inventory)}
        selected, edits = set(), []
        for edit in changes:
            if not isinstance(edit, dict) or set(edit) != {"group","part","style"}:
                raise ValueError("REPAIR_FIELDS 每项只提供 group、part、style")
            key = (edit["group"],edit["part"])
            style = edit["style"]
            if (any(type(n) is not int for n in key) or key not in refs or key in selected or
                    not isinstance(style, dict) or not style or not set(style) <= {
                        "group_before","group_after","gap","caption_px","caption_color",
                        "heading_width","natural","wrap"}):
                raise ValueError("REPAIR_LOCATION 请检查组号、项号、样式和重复目标")
            # Never send arbitrary objects, paths or executable expressions.
            if any(type(v) not in (int,float,bool,str) or isinstance(v,str) and len(v)>12
                   for v in style.values()):
                raise ValueError("REPAIR_STYLE 样式值应为短字符串、布尔值或数字")
            selected.add(key)
            edits.append(dict(edit, role=refs[key], style=dict(style)))
        before = self.editor.state()
        if self.audit()["issues"]:
            raise RuntimeError("REPAIR_CONTENT 先核实原文、图序和编辑性，未改样式")
        data = {"fingerprint":before["fingerprint"], "changes":edits, "apply":False}
        result = self.editor.plan("repair",data)
        if self.editor.state() != before:
            raise RuntimeError("STALE_DRAFT 画布发生变化，请重新核对")
        self._pending_patch = (before,data)
        self._cache("repair-review.json",result)
        return result

    @timed("repair")
    def repair(self, *, checked):
        if checked is not True or not self._pending_patch or self.saved or self.session.baseline is None:
            raise RuntimeError("REPAIR_REVIEW 请先检查本次 plan_repairs 的差异")
        before, data = self._pending_patch
        self._pending_patch = None
        snapshot = self.editor.state(snapshot=True)
        if {k:v for k,v in snapshot.items() if k!="items"} != before:
            raise RuntimeError("STALE_DRAFT 画布已变化，未返修")
        self.session.backup("before-repair", snapshot)
        result = self.editor.plan("repair", dict(data,apply=True))
        self._undo_patch = self.editor.state()
        try:
            if self.audit()["issues"]:
                raise RuntimeError("REPAIR_VERIFY 样式修改后正文核验失败")
        except Exception:
            self.undo_repair()
            raise
        return result

    @timed("undo_repair")
    def undo_repair(self):
        if (not self._undo_patch or self.saved or self.session.baseline is None or
                self.editor.state() != self._undo_patch):
            raise RuntimeError("REPAIR_STALE 没有可撤销的本次返修，或画布已有其他修改")
        result = self.editor.plan("undoRepair")
        self._undo_patch = self._pending_patch = None
        return result

    @timed("footer")
    def insert_footer(self, account, names=None):
        if not self.composed or self.signed or self.session.baseline is None:
            raise RuntimeError("请在全文排好后插入一次落款和用户指定的名片")
        result = self.controls.insert_footer(account, {} if names is None else names)
        self.signed = True
        return result

    @timed("metadata")
    def metadata(self, title, desc, cover_file=None):
        if not self.composed or self.session.baseline is None:
            raise RuntimeError("请在组装正文后核对标题、摘要和分享封面")
        url = self.assets[str(Path(cover_file).resolve())] if cover_file else None
        result = self.controls.metadata(title, desc, url)
        self.fields = True
        return result

    @timed("save")
    def save(self, *, checked, skip_own_recovery=False):
        if (self.cache / "save-attempt.json").exists():
            raise RuntimeError("SAVE_ATTEMPTED 已尝试保存，请只读执行 fast.recheck_save()")
        if checked is not True or not (self.composed and self.signed and self.fields):
            raise RuntimeError("需核对全文、可编辑性、落款名片及分享信息后再保存")
        audited = self.editor.state()
        if self._revision is not None and audited == self._revision:
            raise RuntimeError("UNCHANGED_DRAFT 尚无新改动，未重复保存")
        report = self.audit()
        if report["issues"]:
            problem = report["issues"][0]
            raise RuntimeError(f"AUDIT_FAILED 组 {problem['group']} 项 {problem['item']} "
                               f"{problem['code']}，未保存，请检查 audit.json")
        self._cache("before-save.json", self.plan if self._resumed else bind_images(self.plan, self.assets))
        return self._comparison(self.session.save(skip_own_recovery=skip_own_recovery, audited=audited))

    @timed("recheck_save")
    def recheck_save(self):
        if not self.session:
            raise RuntimeError("NO_TARGET 请用原日志接入同一草稿")
        self.saved = None
        saved = self.session.recheck_save()
        if self._resumed:
            self.plan = json.loads((self.cache / "before-save.json").read_text(encoding="utf-8"))
            self.inventory = json.loads((self.cache / "components.json").read_text(encoding="utf-8"))
            self.composed = True
        return self._comparison(saved)

    def _comparison(self, saved):
        self.saved = saved
        self._editor_baseline = saved["reopened" if self._resumed and self._revision is None else "expected"]
        self.reviewable = self.reopened_checked = False
        before, after = self.saved["expected"], self.saved["reopened"]
        diff = sorted(k for k in before.keys() | after.keys()
                      if k not in before or k not in after or before[k] != after[k])
        result = {"identical": self.saved["identical"], "different": diff, "receipt": saved["receipt"],
                  "groups": after["fingerprint"]["groups"]}
        if not result["identical"]:
            snapshots = [json.loads(p.read_text(encoding="utf-8")) for p in
                         (self.session.expected_file, self.session.reopened_file)]
            paths = list(changed_paths(*snapshots))
            self._cache("differences.json", paths)
            kinds = {}
            for path in paths:
                kind = difference_kind(path, *snapshots)
                kinds[kind] = kinds.get(kind, 0) + 1
            item_change = any(path[:1] == ("items",) for path in paths)
            self.reviewable = (bool(paths) and "other" not in kinds and
                               item_change == ("fingerprint" in diff) and
                               before["fingerprint"]["groups"] == after["fingerprint"]["groups"])
            result.update(changes=len(paths), first=paths[:6], kinds=kinds,
                          reviewable=self.reviewable)
        self.note("reopen", "error" if diff else "ok", different=diff, receipt=saved["receipt"],
                  kinds=result.get("kinds", {}), reviewable=self.reviewable)
        return result

    def _verified_pages(self, reviewed_differences):
        if not self.saved or not (self.saved["identical"] or (
                self.reviewable and reviewed_differences is True and self.reopened_checked)):
            raise RuntimeError("请先核对保存与重开差异，勿重复点击保存")
        reader = self.session.check
        if reader.state() != self.saved["reopened"] or self.editor.state() != self._editor_baseline:
            raise RuntimeError("STALE_DRAFT 保存后页面已变化，请重新核对")
        if not self.reopened_checked:
            raise RuntimeError("REOPEN_AUDIT_REQUIRED 请先通过 fast.audit(reopened=True)")
        return reader

    @timed("revision")
    def begin_revision(self, *, checked, reviewed_differences=False):
        """A confirmed, verified save can be followed by a real style correction."""
        if checked is not True:
            raise RuntimeError("REVISION_UNCONFIRMED 请先核对上一版和待修位置")
        reader = self._verified_pages(reviewed_differences)
        reader.navigate()
        self._verified_pages(reviewed_differences)
        marker = self.cache / "save-attempt.json"
        record = json.loads(marker.read_text(encoding="utf-8"))
        if record.get("expected") != self.session.expected_file.name:
            raise RuntimeError("STALE_DRAFT 保存记录有变化，保留原记录")
        # Retain the original snapshots. Release this attempt only after the fresh server check.
        marker.rename(self.session.expected_file.with_suffix(".verified.json"))
        self.session.baseline = self.saved["reopened"]
        self._revision = self._editor_baseline
        self._undo_patch = self._pending_patch = None
        self.saved = None
        self.signed = self.fields = True
        self.reopened_checked = self.reviewable = False
        return {"draft": self._revision["draft"], "groups": self._revision["fingerprint"]["groups"]}

    @timed("preview_capture")
    def preview(self, *, reviewed_differences=False, widths=(320, 360, 375, 414), grouped=False,
                focus=True):
        reader = self._verified_pages(reviewed_differences)
        # Preview can auto-save. Use the verified server copy after reviewing renderer changes.
        reader.page.bring_to_front()
        frame = 'iframe[src^="https://v.xiumius.cn/board/"]:visible'
        if not reader.page.locator(frame).count():
            reader.page.locator(".btn-img.op-btn.preview").click(timeout=4000)
        reader.page.frame_locator(frame).locator(".tn-reader-paper").wait_for(timeout=12000)
        refs = phone_refs(self.plan if self._resumed else bind_images(self.plan, self.assets), self.inventory)
        labels = {role:[r["text"] for r in refs if r["role"] == role] for role in ("heading", "caption")}
        self.shots = reader.preview_shots(self.cache)
        self.albums = capture_albums(reader, self.cache)
        self._cache("albums.json", self.albums)
        self.widths = phone_widths(reader, labels["heading"], widths, labels["caption"],
                                   expected=refs, evidence=self.cache if focus else None)
        self.focus = list(dict.fromkeys(self.cache / n["shot"] for row in self.widths
                                        for n in row["visual"]["notes"] if "shot" in n))
        self.note("phone_check", "ok", widths=[row["width"] for row in self.widths],
                  review=[row["width"] for row in self.widths if row["check"]], shots=len(self.focus),
                  albums=len(self.albums), album_review=[a["shot"] for a in self.albums
                      if not a["last"] or a["missed"] or a["clipped"]])
        self._cache("widths.json", self.widths)
        return phone_sheets(self.shots) if grouped else self.shots


def prepare_word(docx, cache):
    """Overlap a single sheet of source photos with Edge startup. Larger sets stay on demand."""
    parts, warnings = from_word(docx, cache / "word")
    proofs = None
    if 0 < sum("file" in p for p in parts) <= 12:
        try:
            proofs = photo_sheets(parts, cache)
        except (ImportError, OSError) as exc:
            warnings.append(f"未生成原稿照片预览，请查看原图 ({type(exc).__name__})")
    return parts, warnings, proofs


def console(args):
    # Only local DOCX parsing and photo review run on a worker. Keep tabs on one thread.
    cache = args.log.parent / "cache"
    with ThreadPoolExecutor(max_workers=1) as worker:
        source = worker.submit(prepare_word, args.docx, cache) if args.docx else None
        with edge(args.visible) as context:
            fast = FastLayout(context, args.log)
            print(fast.open(args.draft) if args.draft else fast.labels(), flush=True)
            if source:
                parts, warnings, proofs = source.result()
                fast.source(parts)
                print(fast.reading if len(fast.reading) <= 5000 else
                      fast.reading[:5000] + "\n…请用 print(fast.reading) 核对全文", flush=True)
                print("共", len(parts), "项，结构建议", fast.outline, warnings, flush=True)
                if proofs:
                    print("原稿照片", proofs, flush=True)
                elif fast.outline["images"]:
                    print("用 fast.photos() 分页检查原稿照片，或逐张查看原图。", flush=True)
            code.interact(banner="使用 fast、cache。fast.page 为当前页。核对原稿和账号后再操作。",
                          local={"fast": fast, "cache": cache}, exitmsg="")
