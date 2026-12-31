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
          r.right >= innerWidth+1 || r.bottom >= innerHeight+1) return null;
      // scrollIntoView rounds the outer scroll to integral CSS pixels. Include
      // the last fractional row/column, but never accept a genuinely clipped frame.
      const x = Math.floor(r.left + scrollX), y = Math.floor(r.top + scrollY);
      if (Math.ceil(r.right+scrollX)>document.scrollingElement.scrollWidth ||
          Math.ceil(r.bottom+scrollY)>document.scrollingElement.scrollHeight) return null;
      return {x,y,width:Math.ceil(r.right+scrollX)-x,height:Math.ceil(r.bottom+scrollY)-y,scale:1,
              beyond:r.right>innerWidth || r.bottom>innerHeight};
    }""")
    if clip:
        try:
            png = b64decode(editor.cdp.send("Page.captureScreenshot", {
                "format":"png", "optimizeForSpeed":True, "captureBeyondViewport":clip.pop("beyond"),
                "clip":clip})["data"])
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
  if (board && !board.querySelector('.tn-show-cube.on-screen:not(.on-transition), ' +
      '.tn-board-body.ready .tn-show-cube.tn-in-cell-state-active:not(.on-transition)')) return false;
  const body = board || paper;
  for (const panel of body.querySelectorAll('.tn-group-usage-horizontal')) {
    const box=panel.getBoundingClientRect();
    if (!box.width || box.top>=innerHeight || box.bottom<0 || panel.scrollWidth<=panel.clientWidth+2 ||
        !['auto','scroll'].includes(getComputedStyle(panel).overflowX)) continue;
    const images=[...panel.querySelectorAll('img')];
    if (images.length>1 && !images.some(e=>e.naturalWidth && e.offsetWidth && e.offsetHeight)) return false;
  }
  let any = false;
  for (const img of body.querySelectorAll('img')) {
    const r = img.getBoundingClientRect();
    if (r.top >= innerHeight || r.bottom < 0 || r.left >= innerWidth || r.right <= 0 ||
        !img.offsetWidth || getComputedStyle(img).visibility === "hidden") continue;
    const album = img.closest(".tn-group-usage-horizontal");
    if (album && album.scrollWidth>album.clientWidth+2 &&
        ["auto","scroll"].includes(getComputedStyle(album).overflowX)) {
      const clip=album.getBoundingClientRect();
      if (r.left>=clip.right-1 || r.right<=clip.left+1) continue;
    }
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


# Sample in the frame, including galleries whose width can change without moving
# the page bottom. The handle belongs to one pass and never touches application state.
LAYOUT = """() => {
  const root=document.querySelector('.tn-reader-paper');
  return [document.scrollingElement.scrollHeight, root?.querySelectorAll('img').length,
    ...[...(root?.querySelectorAll('.tn-group-usage-horizontal')||[])].map(e=>
      [e.scrollWidth,e.clientHeight,e.querySelectorAll('img').length])];
}"""


def watch_layout(frame):
    """Overlap the initial stability window with captures on fully loaded pages only."""
    return frame.evaluate_handle("""() => {
      const measure = """ + LAYOUT + """;
      const root = document.querySelector('.tn-reader-paper');
      if (!root || root.querySelector('.on-transition,[data-src],img[loading=lazy],.tn-group-usage-horizontal') ||
          [...root.querySelectorAll('img')].some(i=>!i.complete || !i.naturalWidth) ||
          document.getAnimations().some(a=>a.playState==='running')) return null;
      // A late text/image replacement can keep exactly the same page height.
      // Keep observing until the final full stability window has elapsed.
      let changed=false;
      const observer=new MutationObserver(()=>{changed=true;});
      observer.observe(root,{subtree:true,childList:true,characterData:true,attributes:true});
      return {initial:measure(),dirty:()=>changed,finish(){
        observer.disconnect();
        return !changed && root===document.querySelector('.tn-reader-paper');
      }};
    }""")


def settled_layout(frame):
    """The reader can expose text before mounting the gallery or calculating its height."""
    layout = frame.evaluate("""async () => {
      const measure = """ + LAYOUT + """;
      let previous=measure(), since=performance.now();
      const until=since+4000;
      while (performance.now()<until) {
        await new Promise(resolve=>setTimeout(resolve,60));
        const current=measure();
        if (JSON.stringify(current)!==JSON.stringify(previous)) {
          previous=current;
          since=performance.now();
        } else if (performance.now()-since>=240) return current;
      }
      return null;
    }""")
    if layout is None:
        raise RuntimeError("PREVIEW_UNSTABLE 手机预览仍在重排，请核对延迟加载的图片和相册")
    return layout


def capture_reader(editor, directory):
    """Capture the already-open phone frame. Opening preview can trigger a save."""
    editor._guard()
    frames = [f for f in editor.page.frames if f.url.startswith("https://v.xiumius.cn/board/")]
    if len(frames) != 1:
        raise RuntimeError("PREVIEW_UNAVAILABLE 请检查秀米手机预览是否已打开")
    frame = frames[0]
    # Background Edge tabs throttle animation frames and layout timers.
    if frame.evaluate("document.hidden"):
        editor.page.bring_to_front()
    frame.locator("body").wait_for()
    host = frame.frame_element()
    host.scroll_into_view_if_needed(timeout=3500)
    has_paper = frame.locator(".tn-reader-paper").count()
    if has_paper:
        wait_reader(frame)
    width, height, x, y = frame.evaluate("() => [innerWidth, innerHeight, scrollX, scrollY]")
    if width > 600 or height < 200:
        raise RuntimeError("请切换到手机预览并检查窗口大小")
    generated = set()
    watch = None
    try:
        for attempt in range(3):
            paths = []
            # wait_reader already verified the first viewport when opened at the
            # origin. Only a real scroll needs the extra one or two paint frames.
            if attempt or x or y or not has_paper:
                scroll_reader(frame, 0, has_paper)
            if has_paper and not attempt:
                watch = watch_layout(frame)
            start = watch.evaluate("w=>w?.initial") if watch else None
            if has_paper and not start:
                start = settled_layout(frame)
                wait_reader(frame)
            shifted = False
            for i in range(150):
                editor._guard()
                if i:
                    scroll_reader(frame, i * int(height * 0.78), has_paper)
                # After a reflow this pass cannot be used. Still visit the remaining
                # viewports to load deferred images before restarting at the top.
                if not shifted:
                    path = Path(directory) / f"phone-{i:03}.png"
                    capture_phone(editor, host, path)
                    paths.append(path)
                    generated.add(path)
                total, bottom, dirty = frame.evaluate("""w => [
                  document.scrollingElement.scrollHeight, scrollY+innerHeight, !!w?.dirty()
                ]""", watch)
                if start and (total != start[0] or dirty):
                    shifted = True
                if bottom >= total - 1:
                    # A late gallery shifts earlier screens too. Discard the inconsistent pass.
                    if start and not shifted:
                        shifted = settled_layout(frame) != start
                    if watch:
                        stable = watch.evaluate("w=>!w || w.finish()")
                        watch.dispose()
                        watch = None
                        shifted = shifted or not stable
                    if shifted:
                        break
                    for obsolete in generated.difference(paths):
                        obsolete.unlink(missing_ok=True)
                    return paths
            else:
                raise RuntimeError("PREVIEW_INCOMPLETE 未到达末屏，请继续检查")
        raise RuntimeError("PREVIEW_UNSTABLE 多次滚动后预览仍在重排，不能确认截图完整")
    finally:
        if watch:
            watch.evaluate("w=>w?.finish()")
            watch.dispose()
        frame.evaluate("([x,y])=>scrollTo({left:x,top:y,behavior:'instant'})", [x,y])


def capture_albums(editor, directory):
    """Visit each native horizontal gallery once at the reader's normal width. Restore both axes."""
    editor._guard()
    frames = [f for f in editor.page.frames if f.url.startswith("https://v.xiumius.cn/board/")]
    if len(frames) != 1:
        raise RuntimeError("PREVIEW_UNAVAILABLE 请核对手机预览")
    frame = frames[0]
    host = frame.frame_element()
    panels = frame.locator(".tn-reader-paper .tn-group-usage-horizontal")
    original = frame.evaluate("scrollY")
    result = []
    try:
        for i, panel in enumerate(panels.element_handles()):
            editor._guard()
            info = panel.evaluate("""e=>{
              const n=e.querySelectorAll('img').length;
              if (!e.clientWidth || e.scrollWidth<=e.clientWidth+2 || n<2 ||
                  !['scroll','auto'].includes(getComputedStyle(e).overflowX)) return null;
              const r=e.getBoundingClientRect();
              return {left:e.scrollLeft, y:Math.max(0,r.top+scrollY-(innerHeight-r.height)/2), n};
            }""")
            if not info:
                continue
            scroll_reader(frame, info["y"], True)
            try:
                row = panel.evaluate("""async (e,total)=>{
                  const images=[...e.querySelectorAll('img')];
                  const missed=[], clipped=[];
                  const paint=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
                  for (const [j,img] of images.entries()) {
                    e.scrollTo({left:e.scrollLeft+img.getBoundingClientRect().left-e.getBoundingClientRect().left,
                                behavior:'instant'});
                    await paint();
                    if (!img.complete) {
                      await Promise.race([img.decode().catch(()=>{}),new Promise(r=>setTimeout(r,2000))]);
                      await paint();
                    }
                    const a=e.getBoundingClientRect(), r=img.getBoundingClientRect();
                    if (!img.complete || !img.naturalWidth || !r.width || !r.height || r.right<=a.left+1 ||
                        r.left>=a.right-1 || r.bottom<=0 || r.top>=innerHeight ||
                        getComputedStyle(img).visibility==='hidden') missed.push(j+1);
                    else if (r.left<a.left-3 || r.right>a.right+3 || r.top<a.top-3 || r.bottom>a.bottom+3 ||
                             ['fill','cover'].includes(getComputedStyle(img).objectFit) &&
                             Math.abs((img.clientWidth/img.clientHeight)/(img.naturalWidth/img.naturalHeight)-1)>.05)
                      clipped.push(j+1);
                  }
                  const last=images.length===total && !missed.includes(total) &&
                    e.querySelectorAll('img').length===total && e.scrollLeft+e.clientWidth>=e.scrollWidth-2;
                  return {width:innerWidth,total,missed,clipped,last};
                }""", info["n"])
                editor._guard()
                path = Path(directory) / f"album-{i:02}.png"
                capture_phone(editor, host, path)
                result.append(dict(row, shot=path.name))
            finally:
                panel.evaluate("(e,x)=>e.scrollTo({left:x,behavior:'instant'})", info["left"])
        return result
    finally:
        frame.evaluate("y=>scrollTo({top:y,behavior:'instant'})", original)


def phone_widths(editor, headings, widths, captions=(), *, expected=(), evidence=None):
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
    y, offsets = frame.evaluate("""() => [scrollY, [...document.querySelectorAll(
      '.tn-reader-paper .tn-group-usage-horizontal')].map(e=>e.scrollLeft)]""")
    report = []
    seen = set()
    captures = 0
    measure = Path(__file__).with_name("xiumi_phone.js").read_text(encoding="utf8")
    try:
        sizes = list(dict.fromkeys(widths))
        for index, width in enumerate(sizes):
            editor._guard()
            if type(width) is not int or not 240 <= width <= 600:
                raise ValueError("请核对手机宽度")
            host.evaluate("(e,w)=>e.style.setProperty('width',w+'px','important')", width)
            frame.wait_for_function("w => innerWidth === w", arg=width, timeout=2500)
            row = frame.evaluate(measure, {"headings":headings, "captions":captions, "expected":expected})
            report.append(row)
            if evidence is None:
                continue
            # Capture only distinct, locatable issues, with context above and below.
            focused = []
            priorities = ("LINE_COLLISION", "HEADING_ORPHAN", "FRAME_BREAK", "OUTSIDE", "OVERLAP",
                          "PAIR_WRAP", "PAIR_ORDER", "PAIR_ROWS", "PAIR_GAP", "PAIR_HEIGHT",
                          "PHOTO_CLIP", "PHOTO_STRETCH", "PHOTO_CROP", "CAPTION_ORPHAN", "BODY_ORPHAN", "HEADING_WRAP")
            notes = sorted(row["visual"]["notes"], key=lambda n: priorities.index(n["code"])
                           if n["code"] in priorities else len(priorities))
            for note in notes:
                key = (note["code"], note.get("group"), note.get("item"))
                if "y" not in note or key in seen:
                    continue
                nearby = next((name for top, bottom, name in focused if top <= note["y"] <= bottom), None)
                if nearby:
                    note["shot"] = nearby
                    seen.add(key)
                    continue
                if len(focused) >= 2 or captures >= 6 - min(5, len(sizes)-index-1):
                    continue
                editor._guard()
                scroll_reader(frame, max(0, note["y"] - row["height"]//3), True)
                top = frame.evaluate("scrollY")
                path = Path(evidence) / f"focus-{width}-{captures:02}.png"
                capture_phone(editor, host, path)
                focused.append((top, top + row["height"] - 16, path.name))
                note["shot"] = path.name
                seen.add(key)
                captures += 1
            if focused:
                frame.evaluate("y=>scrollTo({top:y,behavior:'instant'})", y)
        return report
    finally:
        host.evaluate("(e,s)=>s===null?e.removeAttribute('style'):e.setAttribute('style',s)", style)
        frame.evaluate("""async ([y, offsets]) => {
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          document.querySelectorAll('.tn-reader-paper .tn-group-usage-horizontal').forEach((e,i)=>{
            if (i<offsets.length) e.scrollTo({left:offsets[i],behavior:'instant'});
          });
          scrollTo(0,y);
        }""", [y, offsets])
