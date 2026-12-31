"""Interactive fast path for one Xiumi job. Keep the same Edge context until review finishes."""

import code
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
import json
from pathlib import Path
import re
from time import monotonic

from xiumi_assets import match_assets
from xiumi_controls import CARDS, Controls, IMAGE_KEY, TOP
from xiumi_covers import compare_covers
from xiumi_design import arrange
from xiumi_edge import Session, edge
from xiumi_layout import STYLES, template_brief
import xiumi_mcp as mcp
from xiumi_plan import PlanError, bind_images, catalog, check_components, from_word, make_plan, slots_in
from xiumi_proofs import cover_proof, phone_sheets, photo_sheets
from xiumi_reader import capture_albums, phone_widths
from xiumi_runlog import append_entries, now
from xiumi_sections import propose, reading, summarize
from xiumi_templates import DRAFT, PAPERS, TemplateShop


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
    if item and path[-3:] == ("_comp", "_viewport", "_FRONTVIEW"):
        if all(re.fullmatch(r"b\d+:[\da-f:]+", s) for s in (before, after)):
            return "frontView"
        # Older favorites can acquire a versioned viewport when the server renders them.
        # The one-way migration still needs explicit review and a fresh content audit.
        if (re.fullmatch(r"(?:[0-9]{1,10}:){5}[0-9]{1,4}", before) and
                re.fullmatch(r"b3:(?:[0-9]{1,16}:){5}[0-9]{1,4}:[0-9a-f]{40}", after)):
            return "legacyFrontView"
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
        for index, slot in enumerate(block["slots"]):
            if slot is None:
                row.append({"kind": original[index]["kind"], "decoration": True})
            elif slot["kind"] == "text":
                row.extend(slot["paragraphs"])
            elif slot["kind"] == "pair":
                start = len(row)
                row.extend(dict(image, pair=start) for image in slot["images"])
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
                if "pair" in value:
                    ref["pair"] = value["pair"]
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


def _local_result(task, *args, **kwargs):
    """Record the worker's real finish time, independent of the UI wait."""
    started = monotonic()
    result = task(*args, **kwargs)
    return result, now(), round((monotonic()-started)*1000)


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

    def auto_sheet(self):
        """On a fresh shop only, use a clear genre cue and one exact live purpose."""
        if (not self.outline or not self.shop or self.session or self.shop.tags or
                self.shop.filtered or self.shop.creation.exists()):
            raise RuntimeError("SHEET_STATE 仅在新稿读完原稿、尚未选模时使用")
        genre = self.outline["layout"]["genre"]
        labels = self.shop.labels()
        text = [p["text"][:90] for p in self.parts[:3] if p.get("text")]
        if (not any(re.search(STYLES[genre][0], s) for s in text) or
                labels.get("用途", []).count(genre) != 1 or
                sum(group.count(genre) for group in labels.values()) != 1):
            return {"next":"tags", "genre":genre}
        sheet = self.sheet({"用途":genre})
        return {"next":"pick" if sheet else "check", "tags":self.shop.tags, "sheet":sheet}

    @property
    def fit(self):
        return template_brief(self.outline, self.shop.batch) if self.shop and self.shop.batch else {}

    @timed("pick")
    def pick(self, number, *, covers=None, detect=True):
        """Overlap optional local proofs with exactly one member preview."""
        if covers is None:
            return self.shop.pick(number)
        paths = self._cover_files(covers)
        with ThreadPoolExecutor(max_workers=1) as worker:
            job = worker.submit(_local_result, compare_covers, paths, self.cache, detect=detect)
            result = self.shop.pick(number)
            try:
                result["covers"], end, elapsed = job.result()
            except (ImportError, OSError, ValueError):
                # Keep the selected template. A cover problem is not a reason to reopen it.
                self.note("cover_options","error",code="COVER_IMAGE")
                result["covers"] = {"code":"COVER_IMAGE"}
            else:
                self.note("cover_options","ok",time=end,elapsed_ms=elapsed)
            return result

    @timed("create")
    def create(self, *, reviewed, button="另存给自己", images=()):
        if self.session or reviewed is not True or not self.shop:
            raise RuntimeError("请先核对单套预览、账号及现有权益，仅新稿可建稿")
        # This private tab loads the pre-create list, then navigates to the
        # independent server copy. Never repurpose a tab from the user's session.
        prior = self.context.new_page()
        try:
            created = self.shop.create(button, prior_page=prior)
            reusable = not prior.is_closed() and prior.url.partition("?")[0] == PAPERS
            return self.connect(created, images=images, _check_page=prior if reusable else None)
        finally:
            if not prior.is_closed() and (not self.session or self.session.check.page is not prior):
                prior.close()

    def connect(self, created, *, images=(), _check_page=None):
        match = DRAFT.fullmatch(created.url)
        if (not match or not self.shop.attempted or created.url in self.shop.existing or
                self.shop.created_pages() != [created]):
            raise RuntimeError("请核对本次新建的唯一草稿")
        return self.open(match.group(1), created, images=images, _check_page=_check_page)

    @timed("prepare_article")
    def prepare_article(self, *, replace, create=False, reviewed=False, button="另存给自己",
                        images=(), upload=False, cover_file=None, **layout):
        """Prepare a reviewable article from a chosen template or the current draft.

        Creation and upload are independent opt-ins. Never infer a replacement range
        on an existing draft, retry creation, compose, or approve a batch here.
        """
        if not self.parts or not self.outline or self.composed:
            raise RuntimeError("ARTICLE_SOURCE 请先核对原稿和当前写入状态")
        if type(create) is not bool or type(upload) is not bool:
            raise ValueError("ARTICLE_OPTIONS 建稿和上传须明确指定")
        if not isinstance(images, (list, tuple)) or images and (not create or upload or cover_file is not None):
            raise ValueError("ARTICLE_IMAGES 已核对的提前上传编号仅用于新稿，不能同时要求按计划上传")
        if images:
            self._upload_paths(images)  # Validate the entire explicit batch before creating a draft.
        if not (create and replace == "all") and (
                not isinstance(replace, (list, tuple)) or len(replace) != 2 or
                any(type(n) is not int or n < 0 for n in replace) or not replace[1]):
            raise PlanError("INVALID_RANGE", "请指定已核实的示例起点和数量，只有本次新建才可选 all")
        if cover_file is not None:
            if not upload or not isinstance(cover_file, (str, Path)) or not cover_file or not Path(cover_file).is_file():
                raise ValueError("COVER_FILE 仅在上传时传入已核实的封面文件")
        if create:
            # Reject misspelled layout arguments before any template click.
            from inspect import signature
            signature(arrange).bind(self.parts, None, self.outline, replace=replace,
                                    **{k:v for k,v in layout.items() if k != "outline"})
            try:
                created = self.create(reviewed=reviewed, button=button, images=images)
            except RuntimeError as exc:
                code = str(exc).split(" ", 1)[0]
                if (self.session or code not in {"DRAFT_REVIEW_REQUIRED", "DRAFT_UNCONFIRMED",
                                                "CREATE_ATTEMPTED"}):
                    raise
                return {"next":"draft", "code":code, "candidate":self.shop.pending_link}
            if replace == "all" and self.inventory:
                replace = (0, len(self.inventory["groups"]))
        if not self.session or self.session.baseline is None:
            raise RuntimeError("ARTICLE_TARGET 请先接入并核对同一稿件的双页基线")
        if not self.inventory:
            return {"next":"components", "code":"NO_TEMPLATE", "draft":self.session.baseline["draft"],
                    "uploadPending":bool(self.controls.uploading)}
        if upload and self.controls.uploading:
            raise RuntimeError("UPLOAD_PENDING 请核对先前的上传批次，重新规划时省略 upload")
        self.plan = None
        target = {"draft":self.session.baseline["draft"], "replace":replace}
        if create:
            target.update(title=created["title"], components=created["components"])
        try:
            plan = self.arrange(replace=replace, **layout)
            staged = self.stage(**plan, upload=upload, cover_file=cover_file)
        except PlanError as exc:
            # Offer the existing inventory on structural errors. Bad source order,
            # missing parts and all other input errors still fail without fallback.
            if exc.code not in {"NO_BODY", "NO_HEADING", "FLOW_PATH", "FLOW_SLOTS", "FRAME_TEXT",
                                "FRAME_SHAPE", "HEADING_SHAPE", "SLOT_MISMATCH", "AMBIGUOUS_IMAGE",
                                "BORDER_REQUIRED", "PROTECTED_GROUP", "INVALID_RANGE", "IMAGE_SOURCE",
                                "PAIR_SOURCE"}:
                raise
            return {**target, "next":"components", "code":exc.code, **exc.context,
                    "uploadPending":bool(self.controls.uploading),
                    "components":catalog(self.inventory["groups"])}
        return {**target, "next":"plan", "stage":staged, "design":self.design,
                "sourceCheck":(layout.get("outline") or self.outline).get("check", []),
                **{k:plan[k] for k in ("groups","skip","captions","headings","splits") if k in plan}}

    @timed("target")
    def open(self, draft, created=None, *, images=(), _check_page=None):
        if self.session:
            raise RuntimeError("请核对已有目标稿，不重复打开")
        self.session = Session(self.context, draft, self.log, created_page=created, check_page=_check_page)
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
    def source(self, parts, *, genre=None, _sizes=None):
        if self.composed or self.controls and self.controls.uploading:
            raise RuntimeError("已写入正文或有待确认的上传，请先核对或回退")
        parts = [dict(p, file=str(p["file"])) if p.get("file") else p for p in parts]
        rows, outline = summarize(parts, genre, sizes=_sizes)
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

    def _cover_path(self, image):
        if type(image) is int and 1 <= image <= len(self.parts):
            image = self.parts[image-1].get("file")
        if not isinstance(image, (str, Path)) or not image:
            raise ValueError("COVER_IMAGE 请用原稿图片编号或封面本地路径")
        return Path(image).resolve()

    def _cover_files(self, images):
        if not isinstance(images, (list,tuple)) or not 1 <= len(images) <= 6:
            raise ValueError("COVER_COUNT 请提供 1 至 6 个封面候选")
        return [self._cover_path(image) for image in images]

    @timed("cover_options")
    def cover_options(self, images, *, detect=True):
        """Compare local crops in input order. Do not upload, select or change a cover."""
        return compare_covers(self._cover_files(images), self.cache, detect=detect)

    @timed("cover_preview")
    def cover_preview(self, image):
        """Local crop estimates from a source occurrence or a separate cover file."""
        return cover_proof(self.context.browser, self._cover_path(image), self.cache)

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

    def _upload_paths(self, images):
        paths = {}
        for i in images:
            if type(i) is not int or not 1 <= i <= len(self.parts) or not self.parts[i-1].get("file"):
                raise ValueError(f"原稿图片编号有误 {i}")
            path = Path(self.parts[i-1]["file"]).resolve(strict=True)
            if str(path) not in self.assets:
                if not path.is_file() or path.suffix.lower() not in (".jpg",".jpeg",".png",".gif"):
                    raise ValueError(f"ARTICLE_IMAGES 请核对原稿图片格式 {i}")
                paths[path] = None
        return list(paths)

    @timed("upload")
    def upload(self, images):
        if not images or self.session.baseline is None or self.composed:
            raise ValueError("请在已核验的草稿中选择本稿的图片编号")
        paths = self._upload_paths(images)
        return self.controls.upload(paths) if paths else {"selected": 0}

    @timed("prepare")
    def stage(self, groups, replace, *, upload=False, cover_file=None, **options):
        if self.composed or self.session.baseline is None or not self.inventory:
            raise RuntimeError("请确认模板组和当前写入状态")
        self.plan = None
        plan = make_plan(self.parts, groups, replace, **options)
        check_components(plan, self.inventory, groups)
        plan["fingerprint"] = self.inventory["fingerprint"]
        files = list(dict.fromkeys(s["file"] for b in plan["blocks"] for s in slots_in(b)
                                  if s and s["kind"] == "image" and s["file"] not in self.assets))
        if cover_file is not None:
            if not upload or not isinstance(cover_file, (str, Path)) or not cover_file:
                raise ValueError("COVER_FILE 仅在 upload=True 时将已确认的封面文件随正文上传")
            cover = str(Path(cover_file).resolve(strict=True))
            if cover not in self.assets and cover not in files:
                files.append(cover)
        if upload and files:
            self._stage_upload(files)
        # The browser continues the transfer while Python persists the plan and
        # the editor checks component paths. Playwright itself stays on one thread.
        self._cache("plan.json", plan)
        self.plan = plan
        if self.controls.uploading:
            if self.editor.state()["fingerprint"] != plan["fingerprint"]:
                self.plan = None
                raise RuntimeError("STALE_DRAFT 请核对画布，传图可能已完成，勿重传")
        result = {"groups":len(groups), "unbound":len(files),
                  "uploadPending":bool(self.controls.uploading)}
        if self.controls.uploading:
            pending = set(self.controls.uploading[0])
            missing = {Path(file) for file in files} - pending
            if missing:
                result["outsideBatch"] = [i for i,p in enumerate(self.parts,1)
                                          if p.get("file") and Path(p["file"]).resolve() in missing]
        return result

    @timed("upload")
    def _stage_upload(self, files):
        return self.controls.upload(files)

    @timed("collect")
    def collect(self, receipts=(), *, verified_batch=False):
        return self._accept(self.controls.collect(receipts, verified_batch=verified_batch))

    @timed("assemble")
    def assemble(self, *, checked, title, desc, account, names=None, cover_file=None,
                 receipts=(), verified_batch=False):
        """Complete a reviewed stage up to visual review. Never upload, save or retry."""
        if (checked is not True or not self.plan or self.composed or self.signed or self.fields
                or self.session.baseline is None or self.controls.footer_attempted):
            raise RuntimeError("ASSEMBLY_STATE 请先核对排版计划，已写入的步骤请勿重复")
        if (not isinstance(account, str) or account not in CARDS or
                not isinstance(title, str) or not title.strip() or not isinstance(desc, str)):
            raise ValueError("ARTICLE_FIELDS 请明确名片并核对标题和摘要")
        if names is not None and (not isinstance(names, dict) or any(
                not isinstance(k, str) or not re.fullmatch(r"[\u3400-\u9fff]{1,10}", k)
                or k == "微信公众号" or not isinstance(v, str) for k,v in names.items())):
            raise ValueError("INVALID_ROLE 请核对落款字段和姓名")
        if self.controls.uploading:
            if verified_batch is not True and not receipts:
                raise RuntimeError("RECEIPTS_REQUIRED 请核对本次上传批次或提供逐图回执")
            matches = self.collect(receipts, verified_batch=verified_batch is True)
            if matches["unconfirmed"]:
                return {"next":"receipts", **matches}
        elif receipts:
            raise ValueError("NO_UPLOAD 没有待核对的上传批次，已有图片请先用 reuse 核对")
        if cover_file is not None:
            if not isinstance(cover_file, (str, Path)) or not cover_file:
                raise ValueError("COVER_FILE 请提供已核对的封面文件路径")
            cover_file = Path(cover_file).resolve(strict=True)
            if str(cover_file) not in self.assets:
                raise ValueError("COVER_UNCONFIRMED 封面未匹配，请在写入前确认")
        written = self.compose(checked=True)
        report = self.audit()
        result = {"next":"body", "written":written, "audit":report}
        if report["issues"] or report["warnings"]:
            return result
        # The verified gallery is still visible immediately after collect.
        # Set the cover before switching the sidebar to the original favorites.
        result["metadata"] = self.metadata(title, desc, cover_file)
        result["footer"] = self.insert_footer(account, names)
        result["next"] = "review"
        return result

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

    def save_verified(self, *, checked, skip_own_recovery=False, capture=False):
        """Save once after review. Optional phone capture only for an exact, clean copy."""
        saved = self.save(checked=checked, skip_own_recovery=skip_own_recovery)
        return self._verify_copy(saved, capture=capture)

    def recheck_verified(self):
        """Resume after a save attempt without writing, previewing or saving again."""
        return self._verify_copy(self.recheck_save(), capture=False)

    def _verify_copy(self, saved, *, capture):
        if not saved["receipt"] or not (saved["identical"] or saved.get("reviewable")):
            return {"next":"compare", "save":saved}
        report = self.audit(reopened=True)
        result = {"next":"compare", "save":saved, "audit":report}
        if not saved["identical"] or report["issues"] or report["warnings"]:
            return result
        result["next"] = "preview"
        if capture is True:
            from playwright.sync_api import TimeoutError as BrowserTimeout
            try:
                boards = self.preview(grouped=True)
            except BrowserTimeout:
                return {**result, "code":"PREVIEW_TIMEOUT"}
            except RuntimeError as exc:
                code = str(exc).split(" ", 1)[0]
                if code not in {"PREVIEW_UNAVAILABLE", "PREVIEW_INCOMPLETE", "PREVIEW_UNSTABLE"}:
                    raise
                return {**result, "code":code}
            result.update(next="inspect", boards=boards, focus=self.focus, albums=self.albums,
                          widths=[r["width"] for r in self.widths if r["check"]])
        return result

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
            kinds, locations, unknown = {}, {}, []
            for path in paths:
                kind = difference_kind(path, *snapshots)
                kinds[kind] = kinds.get(kind, 0) + 1
                if kind == "other":
                    unknown.append(path)
                place = path[1] if path[0] == "items" and len(path)>1 else path[0]
                locations.setdefault(kind, {})[place] = None
            item_change = any(path[:1] == ("items",) for path in paths)
            self.reviewable = (bool(paths) and "other" not in kinds and
                               item_change == ("fingerprint" in diff) and
                               before["fingerprint"]["groups"] == after["fingerprint"]["groups"])
            result.update(changes=len(paths), first=(unknown or paths)[:6], kinds=kinds,
                          locations={k:list(v) for k,v in locations.items()}, reviewable=self.reviewable)
        self.note("reopen", "error" if diff else "ok", different=diff, receipt=saved["receipt"],
                  kinds=result.get("kinds", {}), reviewable=self.reviewable)
        return result

    def _verified_pages(self, reviewed_differences):
        if self.saved and not self.saved["receipt"]:
            raise RuntimeError("SAVE_RECEIPT_REQUIRED 缺少保存回执，请只读核对，勿重复保存或触发预览")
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
        # Only stable PNGs leave the browser thread. Wait for the worker even on
        # a failed width check, so a retry cannot overwrite inputs still in use.
        with ThreadPoolExecutor(max_workers=1) as worker:
            boards = worker.submit(phone_sheets, self.shots) if grouped and len(self.shots) > 1 else None
            self.albums = capture_albums(reader, self.cache)
            self._cache("albums.json", self.albums)
            self.widths = phone_widths(reader, labels["heading"], widths, labels["caption"],
                                       expected=refs, evidence=self.cache if focus else None)
            review = boards.result() if boards else self.shots
        self.focus = list(dict.fromkeys(self.cache / n["shot"] for row in self.widths
                                        for n in row["visual"]["notes"] if "shot" in n))
        self.note("phone_check", "ok", widths=[row["width"] for row in self.widths],
                  review=[row["width"] for row in self.widths if row["check"]], shots=len(self.focus),
                  albums=len(self.albums), album_review=[a["shot"] for a in self.albums
                      if not a["last"] or a["missed"] or a["clipped"]])
        self._cache("widths.json", self.widths)
        return review


def prepare_word(docx, cache, *, sizes=None):
    """Prepare ordered source sheets during Edge startup, one bounded page at a time."""
    parts, warnings = from_word(docx, cache / "word")
    proofs = None
    if any("file" in p for p in parts):
        try:
            proofs = photo_sheets(parts, cache, sizes=sizes)
        except (ImportError, OSError) as exc:
            warnings.append(f"未生成原稿照片预览，请查看原图 ({type(exc).__name__})")
    return parts, warnings, proofs


def console(args):
    # Only local DOCX parsing and photo review run on a worker. Keep tabs on one thread.
    cache = args.log.parent / "cache"
    with ThreadPoolExecutor(max_workers=1) as worker:
        # Only the first read of this extraction can reuse the sheet's EXIF-aware
        # measurements. Never carry measurements across calls to fast.source().
        sizes = {}
        source = worker.submit(_local_result, prepare_word, args.docx, cache, sizes=sizes) if args.docx else None
        with edge(args.visible) as context:
            fast = FastLayout(context, args.log)
            print(fast.open(args.draft) if args.draft else fast.labels(), flush=True)
            if source:
                (parts, warnings, proofs), end, elapsed = source.result()
                fast.note("read_word","ok",time=end,elapsed_ms=elapsed)
                fast.source(parts, _sizes=sizes)
                print(fast.reading if len(fast.reading) <= 5000 else
                      fast.reading[:5000] + "\n…请用 print(fast.reading) 核对全文", flush=True)
                print("共", len(parts), "项，结构建议", fast.outline, warnings, flush=True)
                if proofs:
                    print("原稿照片", proofs, flush=True)
                elif fast.outline["images"]:
                    print("用 fast.photos() 分页检查原稿照片，或逐张查看原图。", flush=True)
                if args.auto_sheet:
                    from playwright.sync_api import Error as BrowserError
                    try:
                        print(fast.auto_sheet(), flush=True)
                    except (RuntimeError, ValueError, BrowserError) as exc:
                        # Keep the live tab and extracted source available for manual recovery.
                        print("未完成选模，核对页面筛选状态和本轮标签。", str(exc).splitlines()[0], flush=True)
            code.interact(banner="使用 fast、cache。fast.page 为当前页。核对原稿和账号后再操作。",
                          local={"fast": fast, "cache": cache}, exitmsg="")
