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
from xiumi_plan import bind_images, catalog, from_word, make_plan, slots_in
from xiumi_proofs import phone_sheets, photo_sheets
from xiumi_reader import phone_widths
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
    if path[:1] != ("items",):
        return "other"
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
    if (path[-1] == "src" and re.fullmatch(r"img\d+", str(path[-2])) and
            before == "https:" + after and after.startswith("//img.xiumi.us/xmi/")):
        return "imageProtocol"
    return "other"


def audit_canvas(editor, bound, inventory):
    """Compare the rendered text, formatting and editable pictures with the source plan."""
    editor._guard()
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
                self.note(stage, "error", error=type(exc).__name__, code=code[1] if code else None,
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

    def note(self, stage, status, **details):
        append_entries(self.log, [{"time": now(), "source": "agent", "stage": stage,
                                   "status": status, **details}])

    def _cache(self, name, value):
        path = self.cache / name
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @timed("labels")
    def labels(self):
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
        if not match or self.shop.created_pages() != [created] or not self.shop.attempted:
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
        plan["fingerprint"] = self.inventory["fingerprint"]
        count = plan["fingerprint"]["groups"]
        if sum(replace) > count or any(b["source"] >= count for b in plan["blocks"]):
            raise ValueError("组号或替换范围超出当前画布")
        for block in plan["blocks"]:
            prototype = self.inventory["groups"][block["source"]]
            candidates = prototype.get("candidates", {})
            if "headingSize" in block and not candidates.get("headingCandidate"):
                raise ValueError("请核对装饰小标题的三栏结构")
            if "frame" in block:
                if any(index not in candidates.get("frameCandidates", {}).get(kind, [])
                       for kind, index in zip(("text", "image", "pair"), block["frame"])):
                    raise ValueError("请核对外框内的子组件下标和类型")
            elif block["flow"] is None:
                actual = prototype["slots"]
                if len(block["slots"]) != len(actual) or any(
                        v and v["kind"] != s["kind"] for v, s in zip(block["slots"], actual)):
                    raise ValueError(f"请核对组 {block['source']} 的文字、图片槽顺序和数量")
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
        result = audit_canvas(editor, bind_images(self.plan, self.assets), self.inventory)
        self._cache("audit-reopened.json" if reopened else "audit.json", result)
        self.note("coverage", "error" if result["issues"] else "ok", reopened=reopened,
                  issues=len(result["issues"]), warnings=len(result["warnings"]))
        if reopened:
            self.reopened_checked = not result["issues"]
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
        if checked is not True or not (self.composed and self.signed and self.fields):
            raise RuntimeError("需核对全文、可编辑性、落款名片及分享信息后再保存")
        self.saved = self.session.save(skip_own_recovery=skip_own_recovery)
        before, after = self.saved["expected"], self.saved["reopened"]
        diff = [k for k in before.keys() | after.keys() if before.get(k) != after.get(k)]
        self.note("reopen", "error" if diff else "ok", different=diff)
        result = {"identical": self.saved["identical"], "different": sorted(diff),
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
            self.reviewable = bool(paths) and "other" not in kinds and diff == ["fingerprint"]
            result.update(changes=len(paths), first=paths[:6], kinds=kinds,
                          reviewable=self.reviewable)
        return result

    @timed("preview_capture")
    def preview(self, *, reviewed_differences=False, widths=(320, 360, 375, 414), grouped=False):
        if not self.saved or not (self.saved["identical"] or (
                self.reviewable and reviewed_differences is True and self.reopened_checked)):
            raise RuntimeError("请先核对保存与重开差异，勿重复点击保存")
        reader = self.session.check
        if reader.state() != self.saved["reopened"] or self.editor.state() != self.saved["expected"]:
            raise RuntimeError("STALE_DRAFT 保存后页面已变化，未打开预览")
        # Preview can auto-save. Use the verified server copy after reviewing renderer changes.
        reader.page.bring_to_front()
        frame = 'iframe[src^="https://v.xiumius.cn/board/"]:visible'
        if not reader.page.locator(frame).count():
            reader.page.locator(".btn-img.op-btn.preview").click(timeout=4000)
        reader.page.frame_locator(frame).locator(".tn-reader-paper").wait_for(timeout=12000)
        labels = {"heading": [], "caption": []}
        for block in self.plan["blocks"]:
            for slot in slots_in(block):
                if slot and slot["kind"] == "text":
                    for p in slot["paragraphs"]:
                        if p["role"] in labels:
                            labels[p["role"]].append("".join(r["text"] for r in p["runs"]).strip())
        self.widths = phone_widths(reader, labels["heading"], widths, labels["caption"])
        self._cache("widths.json", self.widths)
        self.shots = reader.preview_shots(self.cache)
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
