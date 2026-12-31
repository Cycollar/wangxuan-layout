"""Use a private Playwright pipe to drive one Xiumi v5 draft in Microsoft Edge."""

import argparse
import code
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from time import monotonic

from xiumi_runlog import append_entries, import_browser, now
from xiumi_reader import capture_reader

STUDIO = "https://xiumi.us/studio/v5"
BATCH = Path(__file__).with_name("xiumi_batch.js")
INPUTS = {"personal": "#imageFileUploadInput", "team": "#teamImageFileUploadInput"}


def draft_url(draft):
    if not re.fullmatch(r"#/paper/for/[0-9]+/cube/[0-9]+", draft):
        raise ValueError("请提供完整的 #/paper/for/编号/cube/序号")
    return STUDIO + draft


def edge_args():
    # Headless Edge can still register tabs with the Windows task switcher.
    # Scope this Edge feature switch to the automation process, never the OS.
    return ["--no-default-browser-check", "--disable-features=msWindowTabManagerPublic"]


@contextmanager
def edge(visible=False):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise RuntimeError("需要 Python Playwright，请先检查当前 Python 环境") from exc

    profile = Path(os.environ["LOCALAPPDATA"]) / "XiumiLayout" / "EdgeDebug"
    with sync_playwright() as pw:
        try:
            context = pw.chromium.launch_persistent_context(
                str(profile), channel="msedge", headless=not visible,
                viewport={"width": 1440, "height": 1000},
                args=edge_args(),
            )
        except Error as exc:
            raise RuntimeError("EDGE_START_FAILED 请检查 Edge 安装及独立配置目录是否被占用") from exc
        try:
            yield context
        finally:
            context.close()


class Draft:
    """The editor and its verification tab share a login but not a DOM or batch."""

    def __init__(self, page, draft, log=None):
        self.url = draft_url(draft)
        self.page = page
        self.log = Path(log) if log else None
        self.cdp = page.context.new_cdp_session(page)
        self._loaded = False
        self._cursor = 0
        self._plan_loaded = False

    def _guard(self):
        if self.page.is_closed() or self.page.url != self.url:
            raise RuntimeError("WRONG_DRAFT 编辑页已关闭或离开指定草稿")

    def navigate(self):
        self._loaded = False
        self._cursor = 0
        self._plan_loaded = False
        if self.page.url == self.url:
            self.page.reload(wait_until="domcontentloaded", timeout=30000)
        else:
            self.page.goto(self.url, wait_until="domcontentloaded", timeout=30000)
        self.ready()

    def ready(self):
        self._guard()
        # A restoration dialog can hide the server version. Report it before reading.
        status = self.page.wait_for_function("""() => {
          const text = document.body?.innerText.slice(0,250) || "";
          if (text.includes("是否恢复")) return "recover";
          if (/账户未登录|请先登录/.test(text)) return "login";
          const desk = document.querySelector('.tn-editing-desk');
          return window.angular && desk && document.querySelector('.tn-paper-document-root') &&
             angular.element(desk).scope()?.deskCtrl?.showData?.cubes?.length && "ready";
        }""", timeout=20000)
        try:
            state = status.json_value()
        finally:
            status.dispose()
        if state == "recover":
            raise RuntimeError("RECOVERY_PROMPT 核对恢复提示的稿件和版本后再继续")
        if state == "login":
            raise RuntimeError("LOGIN_REQUIRED 请执行 login 并在独立 Edge 窗口登录秀米")

    def run(self, body):
        """Execute trusted task JS on this exact page. Keep batch state across calls."""
        self._guard()
        source = "" if self._loaded else BATCH.read_text(encoding="utf-8")
        expression = """(async () => {
          if (location.href !== %s) return {error: 'WRONG_DRAFT'};
          if (!globalThis.XiumiBatch) { %s }
          if (!globalThis.XiumiBatch) return {error: 'PAGE_RELOADED'};
          const cursor = %d;
          try {
            const value = await (async () => { %s
            })();
            return {value, events: XiumiBatch.log(cursor)};
          } catch (e) {
            return {error: (e.code || 'PAGE_SCRIPT_FAILED') + ' ' + e.message,
                    events: XiumiBatch.log(cursor)};
          }
        })()""" % (json.dumps(self.url), source, self._cursor, body)
        response = self.cdp.send("Runtime.evaluate", {
            "expression": expression, "awaitPromise": True, "returnByValue": True,
        })
        if "exceptionDetails" in response:
            raise RuntimeError("PAGE_SCRIPT_FAILED " + response["exceptionDetails"]["text"])
        result = response["result"]["value"]
        self._loaded = "events" in result
        if not self._loaded:
            self._cursor = 0
            self._plan_loaded = False
        if self.log and result.get("events"):
            import_browser(self.log, result["events"])
            self._cursor += len(result["events"])
        if "error" in result:
            raise RuntimeError(result["error"])
        self._guard()
        return result.get("value")

    def state(self, snapshot=False):
        # Use the same metadata for the initial baseline, pre-save check and reopen.
        return self.run("""
          const papers = document.querySelectorAll('.tn-paper-document-root');
          const desks = document.querySelectorAll('.tn-editing-desk');
          if (papers.length !== 1 || desks.length !== 1) throw Error('EDITOR_UNRECOGNIZED');
          const d = angular.element(desks[0]).scope().deskCtrl.showData;
          let b;
          if (papers[0].querySelector('.tn-comp-top-level')) {
            b = XiumiBatch.open(location.hash);
          } else {
            // The batch helper needs a first DOM group. Validate an empty layer separately.
            const c = angular.element(papers[0]).scope()?.comp;
            const layers = c?.pages?.flatMap(p => p.layers || []);
            const items = layers?.[0]?.comps?.items;
            if (!d.cubes?.includes(c) || layers?.length !== 1 ||
                !Array.isArray(items) || items.length) throw Error('MODEL_MISMATCH');
          }
          return {draft: location.hash, title: d.title, desc: d.desc, cover: d.cover,
                  covers: [d.wxcover_1_1, d.wxcover_235_1, d.wxcrop_cover_1_1, d.wxcrop_cover_235_1],
                  fingerprint: b ? await b.fingerprint() : {groups: 0}, items: %s};
        """ % ("(b ? b.snapshot() : [])" if snapshot else "undefined"))

    def plan(self, method, data=None):
        if not re.fullmatch("[a-zA-Z]+", method):
            raise ValueError("未知排版步骤")
        # Source text and URLs are data. No code generation from the manuscript.
        script = "" if self._plan_loaded else BATCH.with_name("xiumi_plan.js").read_text(encoding="utf-8")
        encoded = json.dumps(json.dumps(data, ensure_ascii=False), ensure_ascii=False)
        value = self.run("if (!globalThis.XiumiPlan) {\n" + script + "\n}\n" +
                         f"return XiumiPlan.{method}(JSON.parse({encoded}));")
        self._plan_loaded = True
        return value

    def upload(self, files, library="personal"):
        self._guard()
        paths = [Path(f).resolve(strict=True) for f in files]
        if not paths or len(set(paths)) != len(paths) or not all(p.is_file() for p in paths):
            raise ValueError("请选择不同的本地图片文件")
        control = self.page.locator(INPUTS[library])
        if control.count() != 1 or not control.evaluate(
            "(e, n) => e.type === 'file' && !e.matches(':disabled') && (n === 1 || e.multiple)",
            len(paths),
        ):
            raise RuntimeError("FILE_INPUT_UNAVAILABLE 请打开对应图库")
        self._guard()
        control.set_input_files(paths, timeout=30000)
        return {"selected": len(paths), "library": library}

    def preview_shots(self, directory):
        return capture_reader(self, directory)


class Session:
    def __init__(self, context, draft, log, *, created_page=None, check_page=None):
        self.log = Path(log)
        self.cache = self.log.parent / "cache"
        self._created = created_page is not None
        self.editor = Draft(created_page or context.new_page(), draft, log)
        self.check = Draft(check_page or context.new_page(), draft, log)
        self.baseline = None

    def begin(self):
        if self._created:
            self._created = False
            self.editor._guard()
        elif self.editor.page.url != "about:blank":
            raise RuntimeError("编辑页已打开，请保留当前页面并检查现有会话")
        else:
            # Start the editor's resource loads before navigating the independent
            # reader. Do not access Playwright from parallel Python threads.
            self.editor.page.goto(self.editor.url, wait_until="commit", timeout=30000)
        self.check.navigate()
        self.editor.ready()
        self.editor.page.bring_to_front()
        initial = self.editor.state(snapshot=True)
        items = initial.pop("items")
        baseline = self.check.state()
        if initial != baseline:
            raise RuntimeError("BASELINE_MISMATCH 两页内容不一致，请核对草稿")
        self.before = self.backup("before", dict(initial, items=items))
        self.baseline = baseline
        return initial

    def backup(self, name, state):
        path = self.cache / f"{name}-{os.urandom(4).hex()}.json"
        with path.open("x", encoding="utf-8") as out:
            json.dump(state, out, ensure_ascii=False)
        return path

    def _timing(self, stage, start, status="ok", **details):
        append_entries(self.log, [{"time":now(), "source":"agent", "stage":stage,
                                   "status":status, "elapsed_ms":round((monotonic()-start)*1000),
                                   **details}])

    def save(self, *, skip_own_recovery=False, audited=None):
        """Explicit save only. A stale or ambiguous server version stops the click."""
        from playwright.sync_api import TimeoutError as BrowserTimeout
        if (self.cache / "save-attempt.json").exists():
            raise RuntimeError("SAVE_ATTEMPTED 已尝试保存，请先用 recheck_save() 只读核对")
        if self.baseline is None:
            raise RuntimeError("请先用 begin 核对两页基线")
        start = monotonic()
        expected = self.editor.state(snapshot=True)
        self.expected_file = self.backup("expected", expected)
        expected.pop("items")
        if audited is not None and expected != audited:
            raise RuntimeError("STALE_DRAFT 核验期间画布已变化，请重新核对")
        self.check._guard()
        try:
            self.check.navigate()
        except RuntimeError as exc:
            # Only the verification tab, after a backup and explicit opt-in.
            if not skip_own_recovery or not str(exc).startswith("RECOVERY_PROMPT"):
                raise
            self.check._guard()
            title = expected.get("title")
            modal = self.check.page.locator(".modal:visible")
            if (not title or modal.count() != 1 or self.editor.state() != expected or
                    not self.expected_file.is_file() or self.check.url != self.editor.url):
                raise
            prompt = r'(?:请确认\s*)?检测到"' + re.escape(title) + r'"上次没有保存到服务器，是否恢复[？?]\s*确定\s*取消'
            cancel = modal.get_by_text("取消", exact=True).filter(visible=True)
            if not re.fullmatch(prompt, modal.inner_text().strip()) or cancel.count() != 1:
                raise
            cancel.click(timeout=3000)
            modal.wait_for(state="hidden", timeout=3500)
            self.check.ready()
        if self.check.state() != self.baseline or self.editor.state() != expected:
            raise RuntimeError("STALE_DRAFT 服务器或编辑页有变化，未点击保存")
        self._timing("save_baseline", start)
        self.editor._guard()
        # Record before dispatch. Even a timeout can mean the server accepted the save.
        with (self.cache / "save-attempt.json").open("x", encoding="utf-8") as out:
            json.dump({"expected": self.expected_file.name, "draft": expected["draft"]}, out)
        self.baseline = None
        start = monotonic()
        try:
            self.editor.page.locator(".btn-img.op-btn.save").click(timeout=5000)
            self.editor.page.get_by_text("保存成功", exact=True).first.wait_for(timeout=10000)
            self.expected_file.with_suffix(".receipt").touch()
        except BrowserTimeout:
            self._timing("receipt", start, "error", code="SAVE_TIMEOUT")
        else:
            self._timing("receipt", start)
        return self.recheck_save()

    def recheck_save(self):
        """Re-read the same server draft without another click, including after a restart."""
        start = monotonic()
        marker = self.cache / "save-attempt.json"
        if not marker.is_file():
            raise RuntimeError("NO_SAVE_RECORD 未找到本次保存记录")
        record = json.loads(marker.read_text(encoding="utf-8"))
        if (draft_url(record["draft"]) != self.check.url or self.editor.url != self.check.url or
                not re.fullmatch(r"expected-[0-9a-f]{8}\.json", record["expected"])):
            raise RuntimeError("WRONG_DRAFT 保存记录与当前稿不一致")
        self.expected_file = self.cache / record["expected"]
        expected = json.loads(self.expected_file.read_text(encoding="utf-8"))
        if expected.get("draft") != record["draft"]:
            raise RuntimeError("WRONG_DRAFT 保存前备份与目标稿不一致")
        expected.pop("items")
        self.check._guard()
        self.baseline = None
        self.check.navigate()
        actual = self.check.state(snapshot=True)
        self.reopened_file = self.backup("reopened", actual)
        actual.pop("items")
        self._timing("server_read", start)
        return {"expected": expected, "reopened": actual, "identical": expected == actual,
                "receipt": self.expected_file.with_suffix(".receipt").is_file()}


def shop_console(context, log):
    from xiumi_templates import DRAFT, TemplateShop

    shop = TemplateShop(context, log)

    def connect(created):
        match = DRAFT.fullmatch(created.url)
        if not match or created not in shop.created_pages():
            raise RuntimeError("请核对本次新建草稿的编辑页")
        session = Session(context, match.group(1), log, created_page=created)
        return session, session.editor, session.editor.page

    code.interact(
        banner="先执行 shop.open() 读取秀米标签。新建后执行 session, editor, page = connect(created)。",
        local={"shop": shop, "page": shop.page, "cache": shop.cache, "connect": connect},
        exitmsg="",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("login", help="在独立配置中手动登录，登录成功后关闭窗口")
    fast = commands.add_parser("fast", help="并行读稿、选模或打开目标稿，按编号一次组装全文")
    fast.add_argument("--log", type=Path, required=True)
    fast.add_argument("--draft")
    fast.add_argument("--docx", type=Path)
    fast.add_argument("--auto-sheet", action="store_true",
                      help="新稿读完 Word 后，稿型与当前用途标签唯一匹配时直接生成会员模板编号图")
    fast.add_argument("--visible", action="store_true")
    shop = commands.add_parser("shop", help="从秀米标签页选择会员模板并衔接排版")
    shop.add_argument("--log", type=Path, required=True)
    shop.add_argument("--visible", action="store_true")
    for action in ("probe", "session"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--draft", required=True)
        cmd.add_argument("--visible", action="store_true")
        cmd.add_argument("--log", type=Path, required=action == "session")
    args = parser.parse_args()
    try:
        if args.action == "login":
            with edge(visible=True) as context:
                page = context.pages[0]
                page.goto("https://xiumi.us/auth", wait_until="domcontentloaded")
                print("请在独立窗口登录，确认秀米账号后关闭该窗口。", flush=True)
                context.wait_for_event("close", timeout=0)
            return
        if args.action != "shop" and (args.action != "fast" or args.draft is not None):
            draft_url(args.draft)
        if args.log and (not args.log.is_file() or not (args.log.parent / "cache").is_dir()):
            raise ValueError("请提供本次 start 创建且尚未清理的日志")
        if args.action == "fast":
            if args.auto_sheet and (args.draft or not args.docx):
                parser.error("--auto-sheet 仅用于带 --docx 的新稿")
            from xiumi_fast import console
            console(args)
            return
        start = monotonic()
        with edge(args.visible) as context:
            if args.action == "shop":
                shop_console(context, args.log)
            elif args.action == "probe":
                editor = Draft(context.new_page(), args.draft, args.log)
                editor.navigate()
                state = editor.state()
                info = {k: state[k] for k in ("draft", "title", "fingerprint")}
                info["elapsed_ms"] = round(1000 * (monotonic() - start))
                print(json.dumps(info, ensure_ascii=False))
                if args.log:
                    append_entries(args.log, [{"time": now(), "source": "agent", "stage": "probe",
                                               "status": "ok", "draft": args.draft,
                                               "elapsed_ms": info["elapsed_ms"]}])
            else:
                session = Session(context, args.draft, args.log)
                code.interact(
                    banner="先执行 session.begin()，确认账号、草稿和两页基线。退出将关闭独立窗口。",
                    local={"session": session, "editor": session.editor, "page": session.editor.page,
                           "cache": session.cache}, exitmsg="",
                )
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
