"""Offline integration tests. Run with Python Playwright and installed Edge."""

from io import BytesIO
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright
from xiumi_edge import Session, draft_url, edge, edge_args
from xiumi_reader import capture_phone


# Intercept all requests in a nonpersistent test context, including the phone iframe.
HTML = """<!doctype html><meta charset="utf-8">
<div class="tn-editing-desk"><div class="tn-paper-document-root"><div id="layer">
<div class="tn-comp-top-level">稿件</div></div></div></div>
<input type="file" id="imageFileUploadInput" multiple>
<button class="btn-img op-btn save">保存</button>
<script>
const items = [{_comp:{_$uuid:"a"},txt1:{text:localStorage.body || "首段"}}];
const comp = {pages:[{layers:[{comps:{items}}]}]};
const showData = {title:localStorage.title || "测试", cubes:[comp]};
const scope = {comp, cellGroupItems:items, deskCtrl:{showData}, $apply:f=>f()};
window.angular = {element:()=>({scope:()=>scope})};
document.querySelector('.save').onclick = ()=>{
  localStorage.body=items[0].txt1.text;
  localStorage.title=showData.title;
  localStorage.clicks=Number(localStorage.clicks || 0)+1;
  const el=document.createElement("div");el.textContent="保存成功";document.body.append(el);
};
if(localStorage.recover){
  const el=document.createElement("div");
  el.className='modal';
  el.innerText='请确认 检测到"'+localStorage.recover+'"上次没有保存到服务器，是否恢复？ 确定 ';
  const btn=document.createElement("button");btn.textContent="取消";
  btn.onclick=()=>setTimeout(()=>{delete localStorage.recover;el.remove()},80);
  const other=btn.cloneNode(true);other.onclick=()=>localStorage.wrong='yes';document.body.append(other);
  el.append(btn);document.body.prepend(el);
}
</script>"""


class EdgeLifecycleTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows task switcher only")
    def test_background_tabs_do_not_load_window_tab_manager(self):
        # Exercise the production launcher without touching the signed-in profile.
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp), edge() as ctx:
            ctx.route("**/*", lambda route: route.fulfill(content_type="text/html", body="<title>Offline</title>"))
            for index in range(2):
                page = ctx.new_page()
                page.goto(f"https://example.invalid/{index}")
            page.wait_for_timeout(2700)
            cdp = ctx.browser.new_browser_cdp_session()
            processes = cdp.send("SystemInfo.getProcessInfo")["processInfo"]
            pid = next(proc["id"] for proc in processes if proc["type"] == "browser")

            def loaded(module):
                output = subprocess.check_output(
                    ["tasklist.exe", "/fi", f"PID eq {pid}", "/m", module, "/fo", "csv", "/nh"],
                    timeout=15, creationflags=subprocess.CREATE_NO_WINDOW).lower()
                return b"msedge.exe" in output and module.lower().encode() in output

            self.assertTrue(loaded("msedge.dll"), "Cannot verify Edge module list")
            self.assertFalse(loaded("Windows.Internal.UI.Shell.WindowTabManager.dll"),
                             "Check Edge tab integration after browser updates")

    def test_private_launch_and_cleanup(self):
        for visible in (False, True):
            with self.subTest(visible=visible), patch("playwright.sync_api.sync_playwright") as start:
                launch = start.return_value.__enter__.return_value.chromium.launch_persistent_context
                with self.assertRaisesRegex(RuntimeError, "test interruption"):
                    with edge(visible=visible):
                        raise RuntimeError("test interruption")
                opts = launch.call_args.kwargs
                self.assertIn("--disable-features=msWindowTabManagerPublic", opts["args"])
                self.assertEqual(opts["headless"], not visible)
                launch.return_value.close.assert_called_once_with()


class PipeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(channel="msedge", args=edge_args())
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        log = Path(temp.name) / "run.jsonl"
        log.touch()
        (log.parent / "cache").mkdir()
        ctx = self.browser.new_context(service_workers="block")
        self.addCleanup(ctx.close)
        ctx.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8",
                  body="<div style='height:600px'>预览</div>" if "v.xiumius.cn" in route.request.url else HTML))
        self.session = Session(ctx, "#/paper/for/123/cube/0", log)
        self.editor = self.session.editor
        self.session.begin()

    def test_draft_guard(self):
        for value in ("", "#/paper/for/a/cube/0", "#/paper/for/1/cube/0?x"):
            with self.assertRaises(ValueError):
                draft_url(value)
        self.editor.page.evaluate("location.hash='#/paper/for/999/cube/0'")
        with self.assertRaisesRegex(RuntimeError, "WRONG_DRAFT"):
            self.editor.run("return 1")
        with self.assertRaisesRegex(RuntimeError, "WRONG_DRAFT"):
            self.editor.upload([__file__])

    def test_edit_rollback_and_log(self):
        before = self.editor.state()
        self.editor.run("""globalThis.edit=XiumiBatch.open(location.hash);
          const block=edit.clone(0);block.txt1.text='新正文';
          edit.apply(0,1,[block]);""")
        self.assertNotEqual(self.editor.state(), before)
        self.editor.run("edit.rollback()")
        self.assertEqual(self.editor.state(), before)
        events = [json.loads(line) for line in self.session.log.read_text(encoding="utf8").splitlines()]
        self.assertEqual(sum(e['stage'] == 'rollback' for e in events), 1)
        self.assertEqual(len(events), len({e['id'] for e in events}))

    def test_stale_body_and_metadata(self):
        for field in ("title", "body"):
            self.editor.run(f"localStorage.{field}='另一版本'")
            with self.assertRaisesRegex(RuntimeError, "STALE_DRAFT"):
                self.session.save()
            self.assertIsNone(self.editor.run("return localStorage.clicks"))
            self.editor.run("localStorage.clear()")

    def test_login_and_empty_draft(self):
        self.editor.run("document.querySelector('.tn-comp-top-level').remove(); items.length=0")
        self.assertEqual(self.editor.state()["fingerprint"], {"groups": 0})
        self.editor.run("document.body.innerText='账户未登录，请先登录再使用此功能'")
        with self.assertRaisesRegex(RuntimeError, "LOGIN_REQUIRED"):
            self.editor.ready()
        with self.assertRaisesRegex(RuntimeError, "编辑页已打开"):
            self.session.begin()

    def test_recovery_and_save(self):
        self.editor.run("items[0].txt1.text='修改'; localStorage.recover='其他稿'")
        with self.assertRaisesRegex(RuntimeError, "RECOVERY_PROMPT"):
            self.session.save(skip_own_recovery=True)
        self.editor.run("localStorage.recover='测试'")
        with self.assertRaisesRegex(RuntimeError, "RECOVERY_PROMPT"):
            self.session.save()
        self.assertIsNone(self.editor.run("return localStorage.clicks"))
        result = self.session.save(skip_own_recovery=True)
        self.assertTrue(result["identical"])
        self.assertIsNone(self.editor.run("return localStorage.wrong"))
        self.assertEqual(self.session.check.run("return items[0].txt1.text"), "修改")
        self.assertEqual(self.editor.run("return localStorage.clicks"), "1")
        self.assertTrue(list(self.session.cache.glob("reopened-*.json")))

    def test_selection_and_preview(self):
        photo = self.session.cache / "图片.jpg"
        photo.write_bytes(b"fixture")
        with self.assertRaises(ValueError):
            self.editor.upload([photo, photo])
        self.assertEqual(self.editor.upload([photo]), {"library": "personal", "selected": 1})
        self.editor.run("""const frame=document.createElement("iframe");
          frame.src="https://v.xiumius.cn/board/fixture";frame.height=320;document.body.append(frame)""")
        self.editor.page.frame_locator("iframe").get_by_text("预览").wait_for()
        paths = self.editor.preview_shots(self.session.cache)
        self.assertGreater(len(paths), 1)
        self.assertEqual(self.editor.page.frames[1].evaluate("scrollY"), 0)

    def test_capture_fractional_last_row_matches_full_screenshot(self):
        page = self.editor.page
        page.set_viewport_size({"width":1280,"height":720})
        self.editor.run("""const frame=document.createElement("iframe");
          frame.src="https://v.xiumius.cn/board/fixture";
          frame.style='position:absolute;left:100.0625px;top:36.0625px;width:375px;height:680px;border:2px solid red';
          document.body.style.height="1200px";document.body.append(frame)""")
        page.frame_locator("iframe").get_by_text("预览").wait_for()
        host=page.locator("iframe").element_handle()
        expected=host.screenshot()
        page.evaluate("scrollTo(0,0)")
        self.assertEqual(host.evaluate("e=>e.getBoundingClientRect().bottom-innerHeight"),.0625)
        result = self.session.cache/"bottom.png"
        with patch.object(host,"screenshot",side_effect=AssertionError("unnecessary fallback")):
            capture_phone(self.editor,host,result)
        with Image.open(result) as actual, Image.open(BytesIO(expected)) as original:
            self.assertEqual(actual.size,original.size)
            self.assertIsNone(ImageChops.difference(actual.convert("RGB"),original.convert("RGB")).getbbox())
        host.evaluate("e=>e.style.top='42px'")
        with patch.object(host,"screenshot",wraps=host.screenshot) as fallback:
            capture_phone(self.editor,host,result)
            fallback.assert_called_once()

    def test_capture_on_scrolled_page_and_fallback(self):
        self.editor.run("""const frame=document.createElement("iframe");
          frame.src="https://v.xiumius.cn/board/fixture";
          frame.style='position:absolute;left:200.5px;top:1300.5px;width:375px;height:320px';
          document.body.append(frame)""")
        page = self.editor.page
        page.frame_locator("iframe").get_by_text("预览").wait_for()
        host = page.locator("iframe").element_handle()
        host.scroll_into_view_if_needed()
        expected = host.screenshot()
        self.assertGreater(page.evaluate("scrollY"), 0)
        for fallback in (False, True):
            with patch.object(self.editor.cdp, "send", wraps=self.editor.cdp.send) as send:
                if fallback:
                    send.return_value = {"data":""}
                path = self.session.cache / f"screen-{fallback}.png"
                capture_phone(self.editor,host,path)
                self.assertEqual(send.call_args.args[0], "Page.captureScreenshot")
                with Image.open(path) as actual, Image.open(BytesIO(expected)) as original:
                    self.assertEqual(actual.size,original.size)
                    delta = ImageChops.difference(actual.convert("RGB"),original.convert("RGB"))
                    self.assertIsNone(delta.getbbox())


if __name__ == "__main__":
    unittest.main()
