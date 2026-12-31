"""UI controls in the active Xiumi sidebar. Never use a positional favorite or a guessed URL."""

from base64 import b64decode
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from xiumi_assets import match_assets

REFERENCE = Path(__file__).resolve().parents[1] / "assets" / "xiumi-footer-favorites.png"
CARDS = {"追光者": 424, "官微": 769}
SCHOOL = "华中科技大学光学与电子信息学院"
TOP = ".tn-paper-document-root .tn-comp-top-level"
FAVORITES = '.tn-tpl-rooms-tab.fragments .tab-pane.active .tn-tpl-fragment[ng-click^="onFragmentSelect("]:visible'
GALLERY = '.tn-tpl-rooms-tab.images .tab-pane.active .tn-asset-image[ng-click^="onImageSelect("]:visible'
TITLE = '[ng-model="deskCtrl.showData.title"]:visible'
DESC = '[ng-model="deskCtrl.showData.desc"]:visible'
COVER = '[ng-click="onCoverEditingStart($event)"]:visible'
# A chosen gallery asset may be echoed as //img.xiumi.us/...?...style/xm.
# No host substitution, crop argument, path change or arbitrary query is accepted.
IMAGE_KEY = """value => {
  if (!value || typeof value !== 'string') return null;
  const u = new URL(value,location.href);
  if (u.origin === 'https://img.xiumi.us' && u.pathname.startsWith('/xmi/') &&
      ['?x-oss-process=style/xm','?x-oss-process=style/xmwebp'].includes(u.search)) u.search = '';
  return u.href;
}"""


def _thumb(im):
    return im.convert("RGB").resize((48, 27)).crop((1, 2, 47, 26))


@lru_cache(maxsize=1)
def _references(stamp):
    from PIL import Image

    with Image.open(REFERENCE) as ref:
        return {name:_thumb(ref.crop((42, y, 529, y + 271))) for name, y in CARDS.items()}


def _identify(im):
    from PIL import ImageChops, ImageStat

    sample = _thumb(im)
    scores = {name:sum(ImageStat.Stat(ImageChops.difference(expected, sample)).mean) / 3
              for name, expected in _references(REFERENCE.stat().st_mtime_ns).items()}
    first, second = sorted(scores, key=scores.get)
    return first if scores[first] < 8 and scores[second] - scores[first] > 9 else None


def card_identity(png):
    """Compare the rendered art with the two known references, ignoring the toolbar edge."""
    from PIL import Image

    with Image.open(BytesIO(png)) as im:
        return _identify(im)


def _visible_art(editor, cards):
    """Read visible candidates from a single frame. No screenshot leaves memory."""
    from PIL import Image
    from playwright.sync_api import Error

    geometry = """els => {
      const key = %s;
      if (devicePixelRatio!==1 || visualViewport?.scale!==1) return [];
      const boxes=[];
      for (const [index,e] of els.entries()) {
        const images=e.querySelectorAll('img');
        if (images.length!==1) continue;
        const img=images[0], r=img.getBoundingClientRect();
        const ratio=img.naturalWidth/img.naturalHeight;
        if (!img.complete || !(ratio>1.74 && ratio<1.86) || !r.width || !r.height ||
            r.x<0 || r.y<0 || r.right>innerWidth || r.bottom>innerHeight ||
            document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)!==img) continue;
        const original=angular.element(e).scope().fg?.data?.slices?.[0]?.img1?.src;
        if (!original || key(original)!==key(img.src)) continue;
        boxes.push({index,src:new URL(original,location.href).href,shown:img.src,x:Math.floor(r.left+scrollX),y:Math.floor(r.top+scrollY),
          right:Math.ceil(r.right+scrollX),bottom:Math.ceil(r.bottom+scrollY)});
      }
      return boxes;
    }""" % IMAGE_KEY
    editor._guard()
    boxes = cards.evaluate_all(geometry)
    if not boxes:
        return {}
    x, y = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
    w, h = max(b["right"] for b in boxes)-x, max(b["bottom"] for b in boxes)-y
    try:
        png = editor.cdp.send("Page.captureScreenshot", {"format":"png", "optimizeForSpeed":True,
            "clip":{"x":x,"y":y,"width":w,"height":h,"scale":1}})["data"]
        editor._guard()
        if boxes != cards.evaluate_all(geometry):
            return {}
        with Image.open(BytesIO(b64decode(png))) as im:
            if im.size != (w,h):
                return {}
            return {(b["index"],b["src"]):_identify(im.crop((
                    b["x"]-x,b["y"]-y,b["right"]-x,b["bottom"]-y))) for b in boxes}
    except (Error, OSError, ValueError):
        editor._guard()
        return {}


def unique(locator, label):
    if locator.count() != 1:
        raise RuntimeError(f"CONTROL_UNCONFIRMED 请核对唯一的{label}控件")
    return locator


class Controls:
    def __init__(self, editor):
        self.editor, self.page = editor, editor.page
        self.known_art = {}
        self.uploading = None
        self.footer_attempted = False

    def _tab(self, label):
        self.editor._guard()
        link = self.page.get_by_text(label, exact=True).filter(visible=True)
        unique(link, label).click(timeout=4000)
        self.editor._guard()

    def gallery(self):
        self._tab("我的图库")
        button = self.page.locator("#imageFileUploadInput")
        button.wait_for(state="attached", timeout=5000)
        if not button.evaluate(r"""e => e.parentElement.offsetWidth > 0 &&
          /上传图片[（(]无水印[）)]/.test(e.parentElement.innerText.replace(/\s/g,''))"""):
            raise RuntimeError("WATERMARK_UNCONFIRMED 请切换到个人图库的无水印上传")
        self.page.wait_for_function("""() => {
          const e = document.querySelector('#imageFileUploadInput');
          const d = e && angular.element(e.parentElement).scope().untagDetail;
          return d?.isActive && d.loading === false && Array.isArray(d.images) &&
            (!d.images.length || document.querySelector('.tn-tpl-rooms-tab.images .tab-pane.active .tn-asset-image'));
        }""", timeout=6000)
        return self._gallery_state()

    def _gallery_state(self):
        self.editor._guard()
        return self.page.locator(GALLERY).evaluate_all("""els => {
          const images = els.map(e => angular.element(e).scope().img);
          const first = document.querySelector('#imageFileUploadInput');
          const inner = first && angular.element(first.parentElement).scope()?.inner;
          const upload = inner?.uploaded;
          const uri = x => x?.target_uri && new URL(x.target_uri,location.href).href;
          return {urls: images.map(uri).filter(Boolean), busy: upload?.uploading ?? null,
            recent: Array.isArray(upload?.assets) ? upload.assets.map(uri).filter(Boolean) : []};
        }""")

    def upload(self, files):
        if self.uploading:
            raise RuntimeError("UPLOAD_PENDING 请先核对上一批，禁止重复上传")
        paths = [Path(f).resolve(strict=True) for f in files]
        if not paths or any(p.suffix.lower() not in (".jpg", ".jpeg", ".png", ".gif") for p in paths):
            raise ValueError("请按个人图库控件要求选择 JPG、PNG 或 GIF 配图")
        before = self.gallery()
        if before["busy"] is not False:
            raise RuntimeError("UPLOAD_STATE_UNKNOWN 请检查图库是否仍在上传")
        self.uploading = (paths, before)
        return self.editor.upload(paths)

    def collect(self, receipts=(), *, verified_batch=False):
        """Require either explicit receipts or operator-confirmed ownership of the new batch."""
        if not self.uploading:
            raise RuntimeError("没有待核对的上传批次")
        paths, before = self.uploading
        self.editor._guard()
        self.page.wait_for_function("""() => {
          const e = document.querySelector('#imageFileUploadInput');
          return e && e.parentElement.offsetWidth &&
            angular.element(e.parentElement).scope().inner.uploaded.uploading === false;
        }""", timeout=30000)
        state = self._gallery_state()
        if state["busy"] is not False:
            raise RuntimeError("UPLOAD_PENDING 请等待队列结束，并保持图库打开")
        observed = {"receipts": list(receipts)}
        if verified_batch:
            observed.update(before=before["urls"] + before["recent"], after=state["urls"] + state["recent"])
        matches = match_assets(paths, observed)
        if all(m["status"] == "matched" for m in matches):
            self.uploading = None
        return matches

    def metadata(self, title, desc, cover_url=None):
        self.editor._guard()
        if not isinstance(title, str) or not title.strip() or not isinstance(desc, str):
            raise ValueError("请核对标题、摘要")
        title_box = unique(self.page.locator(TITLE), "标题")
        desc_box = unique(self.page.locator(DESC), "摘要")
        if cover_url:
            tiles = self.page.locator(GALLERY)
            if not tiles.count():
                self._tab("我的图库")
                tiles.first.wait_for(timeout=5000)
            indices = tiles.evaluate_all("""(els,url) => {
              const key = %s;
              return els.flatMap((e,i) => key(angular.element(e).scope().img.target_uri)===key(url) ? [i] : []);
            }""" % IMAGE_KEY, cover_url)
            if len(indices) != 1:
                raise RuntimeError("COVER_UNCONFIRMED 目标封面在当前图库不唯一或不可见")
            tile = tiles.nth(indices[0]).element_handle()
            self.editor._guard()
            unique(self.page.locator(COVER), "分享封面").click(timeout=4000)
            self.page.locator(".left-part .mask:visible").wait_for(timeout=3000)
            self.editor._guard()
            if not tile.evaluate("""(e,u) => {
              const key = %s;
              return e.isConnected && key(angular.element(e).scope().img.target_uri)===key(u);
            }""" % IMAGE_KEY, cover_url):
                raise RuntimeError("COVER_UNCONFIRMED 图库已变化")
            tile.click(timeout=4000)
            self.page.wait_for_function("""url => {
              const d=angular.element(document.querySelector('.tn-editing-desk')).scope().deskCtrl.showData;
              const key = %s;
              if (d.cover) return key(d.cover) === key(url);
              return [d.wxcover_1_1,d.wxcover_235_1].some(v => key(v)===key(url));
            }""" % IMAGE_KEY, arg=cover_url, timeout=4000)
        for box, value in ((title_box, title), (desc_box, desc)):
            self.editor._guard()
            box.fill(value, timeout=4000)
            box.blur()
        current = self.editor.state()
        if current.get("title") != title or (current.get("desc") or "") != desc:
            raise RuntimeError("METADATA_MISMATCH 请核对标题与摘要")
        return {"title": True, "desc": True, "cover": "请核对裁切" if cover_url else "保留原封面"}

    def _favorites(self):
        self._tab("图文收藏")
        room = self.page.get_by_text("未标签收藏", exact=True).filter(visible=True)
        room.wait_for(timeout=4000)
        if not room.evaluate("e=>!!e.closest('li.active')"):
            room.click(timeout=4000)
        cards = self.page.locator(FAVORITES)
        cards.first.wait_for(timeout=5000)
        self.editor._guard()
        found = {}
        info = cards.evaluate_all(r"""els => els.map(e => {
          const pieces = angular.element(e).scope().fg?.data?.slices;
          if (pieces?.length !== 1) return null;
          const item = pieces[0], img = e.querySelector('img');
          const src = item.img1?.src && new URL(item.img1.src,location.href);
          // Exclude already decoded non-card shapes in one pass. Unloaded and
          // composite favorites still use the individual visibility/decode checks.
          if (src && !item.txt1 && img?.complete && img.naturalHeight &&
              e.querySelectorAll('img').length===1) {
            const ratio=img.naturalWidth/img.naturalHeight;
            if (!(ratio>1.74 && ratio<1.86)) return null;
          }
          return {text: item.txt1?.text && e.innerText.replace(/\s/g,''),
                  src: src && img && new URL(img.src).pathname===src.pathname ? src.href : null};
        })""")
        art = _visible_art(self.editor, cards) if any(
            row and row.get("src") and row["src"] not in self.known_art for row in info) else {}
        for i, row in enumerate(info):
            if not row:
                continue
            node = cards.nth(i)
            text, url = row.get("text") or "", row.get("src")
            if all(key in text for key in (SCHOOL, "排版", "审核", "终审", "微信公众号")):
                kind = "学院落款"
            elif url:
                if url not in self.known_art and art.get((i,url)):
                    self.known_art[url] = art[i,url]
                if url not in self.known_art:
                    image = node.locator("img:visible")
                    if image.count() != 1:
                        continue
                    ratio = image.evaluate("""async img => {
                      await img.decode();
                      return img.naturalWidth / img.naturalHeight;
                    }""", timeout=4000)
                    if not 1.74 < ratio < 1.86:
                        continue
                    self.known_art[url] = card_identity(image.screenshot(timeout=4000))
                kind = self.known_art[url]
            else:
                continue
            if kind:
                if kind in found:
                    raise RuntimeError(f"FAVORITE_AMBIGUOUS 检测到重复{kind}")
                found[kind] = (node.element_handle(), url)
        if "学院落款" not in found:
            raise RuntimeError("FAVORITE_NOT_FOUND 未确认学院落款")
        return found

    def _check_signature(self, found, names):
        school = found["学院落款"][0]
        html = school.evaluate("e=>angular.element(e).scope().fg.data.slices[0].txt1.text")
        return self.editor.plan("checkSignature", {"html": html, "names": names})

    def inspect_footer(self):
        found = self._favorites()
        return {"recognized": list(found), "editable": self._check_signature(found, {})}

    def insert_footer(self, account, names):
        if account not in CARDS or not isinstance(names, dict):
            raise ValueError("请使用用户已选的追光者或官微名片和已核对的署名")
        if self.footer_attempted:
            raise RuntimeError("FOOTER_ATTEMPTED 已尝试插入，请核对当前画布，勿重复追加")
        found = self._favorites()
        if account not in found or not self._check_signature(found, names):
            raise RuntimeError("CARD_UNCONFIRMED 请按参考图核对名片")
        url = found[account][1]
        paths = [urlsplit(v[1]).path for v in found.values() if v[1]]
        current = self.page.locator(TOP).evaluate_all("""(els, paths)=>els.map(e=>({
          school:e.innerText.includes('华中科技大学光学与电子信息学院') && e.innerText.includes('微信公众号'),
          card:[...e.querySelectorAll('img[src]')].map(i=>new URL(i.src,location.href).pathname).find(p=>paths.includes(p))
        }))""", paths)
        existing = [i for i, g in enumerate(current) if g["school"] or g.get("card")]
        card_path = urlsplit(url).path
        if existing and (existing != [len(current)-2, len(current)-1] or
                         not current[-2]["school"] or current[-1].get("card") != card_path):
            raise RuntimeError("FOOTER_CONFLICT 已有落款或名片，请就地核对，勿重复追加")
        count = self.editor.plan("footerStart")
        if not existing:
            for key in ("学院落款", account):
                node, src = found[key]
                self.editor.plan("footerCheck")
                valid = node.evaluate("""(e,uri) => {
                  const data=angular.element(e).scope().fg?.data?.slices;
                  if (!e.isConnected || data?.length!==1) return false;
                  return uri ? new URL(data[0].img1.src,location.href).href===uri :
                    e.innerText.includes('华中科技大学光学与电子信息学院') && e.innerText.includes('微信公众号');
                }""", src)
                if not valid:
                    raise RuntimeError("FAVORITE_CHANGED 请重新核对收藏")
                self.footer_attempted = True
                node.click(timeout=4000)
                count += 1
                self.page.wait_for_function("([css,n])=>document.querySelectorAll(css).length===n",
                                            arg=[TOP, count], timeout=4000)
                self.editor.plan("footerAdded")
        return self.editor.plan("footerFinish", {"names": names, "cardPath": card_path,
                                                 "existing": existing or None})
