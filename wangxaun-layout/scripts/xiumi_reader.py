"""Render checks shared by template preview and the saved phone reader."""

from base64 import b64decode
from struct import unpack
from pathlib import Path


def capture_phone(editor, host, path):
    """Capture a fully visible frame through the existing Edge pipe, otherwise use Playwright."""
    from playwright.sync_api import Error

    clip = host.evaluate("""e => {
      const r = e.getBoundingClientRect();
      if (!e.isConnected || !r.width || !r.height || window.devicePixelRatio !== 1 ||
          window.visualViewport?.scale !== 1 || r.left < 0 || r.top < 0 ||
          r.right > innerWidth || r.bottom > innerHeight) return null;
      const x = Math.floor(r.left + scrollX), y = Math.floor(r.top + scrollY);
      return {x,y,width:Math.ceil(r.right+scrollX)-x,height:Math.ceil(r.bottom+scrollY)-y,scale:1};
    }""")
    if clip:
        try:
            png = b64decode(editor.cdp.send("Page.captureScreenshot", {
                "format": "png", "optimizeForSpeed": True, "clip": clip})["data"])
            if (png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) >= 24 and
                    unpack(">II", png[16:24]) == (clip["width"], clip["height"])):
                path.write_bytes(png)
                return
        except Error:
            editor._guard()
    host.screenshot(path=path)


# Shared predicate for an already-rendered viewport and the first lazy-loading frame.
READY = """() => {
  const paper = document.querySelector('.tn-reader-paper');
  if (!paper?.offsetHeight || document.fonts.status !== 'loaded') return false;
  const board = paper.querySelector('.tn-board-body');
  if (board && !board.querySelector('.tn-show-cube.on-screen:not(.on-transition)')) return false;
  const body = board || paper;
  let any = false;
  for (const img of body.querySelectorAll('img')) {
    const r = img.getBoundingClientRect();
    if (r.top >= innerHeight || r.bottom < 0 || !img.offsetWidth) continue;
    if (!img.complete || !img.naturalWidth) return false;
    any = true;
  }
  return any || !!body.innerText.trim();
}"""


def wait_reader(frame):
    """Wait for visible content only, never the whole album."""
    frame.wait_for_function(READY, polling=60, timeout=12000)


def scroll_reader(frame, y, paper):
    """Combine scroll and readiness; keep a second paint for deferred images/transitions."""
    ready = frame.evaluate("""async ([y, paper]) => {
      const check = """ + READY + """;
      scrollTo({top:y, left:0, behavior:'instant'});
      await new Promise(requestAnimationFrame);
      const board = document.querySelector('.tn-reader-paper');
      if (paper && !board?.querySelector('.on-transition, [data-src], img[loading=lazy]') &&
          !document.getAnimations().some(a => a.playState === 'running') && check()) return true;
      await new Promise(requestAnimationFrame);
      return !paper || check();
    }""", [y, paper])
    if not ready:
        wait_reader(frame)


def phone_widths(editor, headings, widths, captions=()):
    """Measure the existing phone frame and restore its exact size and scroll position."""
    editor._guard()
    frames = [f for f in editor.page.frames if f.url.startswith("https://v.xiumius.cn/board/")]
    if len(frames) != 1:
        raise RuntimeError("PREVIEW_UNAVAILABLE 请核对手机预览")
    frame = frames[0]
    host = frame.frame_element()
    host.scroll_into_view_if_needed(timeout=3500)
    wait_reader(frame)
    style = host.get_attribute("style")
    y = frame.evaluate("scrollY")
    report = []
    measure = Path(__file__).with_name("xiumi_phone.js").read_text(encoding="utf8")
    try:
        for width in dict.fromkeys(widths):
            editor._guard()
            if type(width) is not int or not 240 <= width <= 600:
                raise ValueError("请核对手机宽度")
            host.evaluate("(e,w)=>e.style.setProperty('width',w+'px','important')", width)
            frame.wait_for_function("w => innerWidth === w", arg=width, timeout=2500)
            report.append(frame.evaluate(measure, {"headings": headings, "captions": captions}))
        return report
    finally:
        host.evaluate("(e,s)=>s===null?e.removeAttribute('style'):e.setAttribute('style',s)", style)
        frame.evaluate("""async y => {
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          scrollTo(0,y);
        }""", y)
