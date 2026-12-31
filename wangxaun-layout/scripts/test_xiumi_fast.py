"""Offline tests for the public fast workflow. Every URL is served by the test context."""

import io
import json
from pathlib import Path
import tempfile
from time import monotonic
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image
from playwright.sync_api import sync_playwright
from xiumi_edge import edge_args

from xiumi_controls import CARDS, IMAGE_KEY, REFERENCE, card_identity
from xiumi_fast import FastLayout, changed_paths, difference_kind, phone_refs
from xiumi_plan import bind_images, brief, from_word, make_plan
from xiumi_reader import capture_albums, phone_widths


DRAFT = "#/paper/for/123/cube/0"
EDITOR = """<!doctype html><meta charset=utf-8>
<style>.tn-comp-top-level { width:370px; border:1px solid navy } img {width:180px}
.tn-tpl-fragment {display:inline-block;max-width:260px}
.mask {width:120px;height:25px;display:none}</style>
<div class="tn-editing-desk"><div class="tn-paper-document-root"><div id="layer"></div></div></div>
<input ng-model="deskCtrl.showData.title"><textarea ng-model="deskCtrl.showData.desc"></textarea>
<div class="left-part"><button ng-click="onCoverEditingStart($event)">换封面</button>
<div class="mask">点击图库</div></div>
<button>图文收藏</button><button>我的图库</button>
<div class="tn-tpl-rooms-tab fragments"><li class=active><span>未标签收藏</span></li>
<div class="tab-pane active" id="favs"></div></div>
<div class="tn-tpl-rooms-tab images"><div class="tab-pane active">
<div>上传图片(无水印)<input id="imageFileUploadInput" type="file" multiple></div>
<div id="tiles"></div></div></div>
<button class="btn-img op-btn save">保存</button><button class="btn-img op-btn preview">预览</button>
<script>
const el=s=>document.querySelector(s), id=()=>({_comp:{_$uuid:crypto.randomUUID()}});
const text=html=>({...id(),txt1:{text:html}}), photo=src=>({...id(),img1:{src}});
const sample={...id(),col1:{items:[text('<p style="line-height:1.8"><b>示例</b></p>'),photo('https://img.invalid/raw.png')]}};
const items=localStorage.items ? JSON.parse(localStorage.items):[sample,text('原底栏')];
const comp={pages:[{layers:[{comps:{items}}]}]};
const data={title:localStorage.title||'初稿',desc:localStorage.desc||'',cover:localStorage.cover||'',cubes:[comp]};
const uploaded={uploading:false,assets:[]};
const scope={comp,cellGroupItems:items,deskCtrl:{showData:data},$apply:f=>{f();render()},
  inner:{uploaded},untagDetail:{isActive:true,loading:false,images:[]}};
window.angular={element:e=>({scope:()=>e.scope||scope})};
function render(){
  el('#layer').replaceChildren();
  const draw=o=>o.txt1?'<div contenteditable="true">'+o.txt1.text+'</div>':
    o.img1?'<span class="tn-cell-image"><img src="'+o.img1.src+'"></span>':
    [o.col1,o.col2,o.col3].filter(Boolean).flatMap(c=>c.items.map(draw)).join('');
  for(const item of items) {
    const d=document.createElement('div');d.className='tn-comp-top-level';
    d.innerHTML=draw(item);el('#layer').append(d);
  }
}
render();
for (const field of ['title','desc']) {
  const input=el('[ng-model="deskCtrl.showData.'+field+'"]');
  input.value=data[field];input.oninput=()=>data[field]=input.value;
}
el('.left-part button').onclick=()=>el('.mask').style.display='block';
const url=n=>'https://img.invalid/'+n+'.png';
const footer=text('<p>华中科技大学光学与电子信息学院</p><section><span>排版：旧名字<br></span></section>'+
  '<p><span>审核：</span></p><p>终审：</p><p>微信公众号：OEI-HUST</p>');
for (const item of [photo(url('official')),footer,photo(url('chaser'))]) {
  const d=document.createElement('div');d.className='tn-tpl-fragment';
  d.setAttribute('ng-click','onFragmentSelect(fg,$event)');
  d.innerHTML=item.img1?'<img src="'+item.img1.src+'">':item.txt1.text;
  d.scope={fg:{data:{slices:[item]}}};
  // Intentionally insert at the start to exercise relocation.
  d.onclick=()=>{items.unshift(structuredClone(item));render()};el('#favs').append(d);
}
el('#imageFileUploadInput').onchange=e=>{
  const files=[...e.target.files];uploaded.uploading=true;
  setTimeout(()=>{
    for(const f of files){
      const img={target_uri:url('file-sz_'+f.size)};
      uploaded.assets.push(img);scope.untagDetail.images.push(img);
      const tile=document.createElement('button');tile.className='tn-asset-image';
      tile.setAttribute('ng-click','onImageSelect($event, img, $index, false)');
      tile.scope={img};tile.innerText=f.name;
      tile.onclick=()=>{if(el('.mask').offsetWidth){data.cover=img.target_uri;el('.mask').style.display='none'}};
      el('#tiles').prepend(tile);
    }
    uploaded.uploading=false;
  },70);
};
el('.save').onclick=()=>{
  localStorage.items=JSON.stringify(items);
  for(const k of ['title','desc','cover'])localStorage[k]=data[k];
  localStorage.clicks=Number(localStorage.clicks||0)+1;
  const d=document.createElement('div');d.innerText='保存成功';document.body.append(d);
};
el('.preview').onclick=()=>{
  const f=document.createElement('iframe');f.src='https://v.xiumius.cn/board/fixture';
  f.height=320;document.body.append(f);
};
</script>"""

SHOP = """<!doctype html><meta charset=utf-8>
<style>.show-item{height:30px}.show-tpl-flag{display:inline-block;width:2px;height:2px}</style>
<div>用途<a ng-click="onTagSelected(tagLv0)" onclick="tag()">活动回顾</a></div>
<label class=active ng-model="goodsesCtrl.priceFilter">所有</label>
<label ng-model="goodsesCtrl.priceFilter" uib-btn-radio="'member'" onclick="choose(this)">会员模板</label>
<label class=active ng-model="goodsesCtrl.sortBy">最新</label>
<label ng-model="goodsesCtrl.sortBy" uib-btn-radio="'comprehensive'" onclick="choose(this)">综合</label>
<script>
function choose(e){e.previousElementSibling.className='';e.className='active'}
function tag(){location.hash='/studio/shop/paper?page=0&tag_id=123';
 const d=document.createElement('span');d.className='sel-tag-button';d.innerText='活动回顾 ×';document.body.append(d)}
function preview(){const m=document.createElement('div');m.className='modal';
 m.innerHTML='<iframe src="https://v.xiumius.cn/board/shop"></iframe><div class="price">会员模板，可免费使用</div>'+
 '<button onclick="createDraft()">另存给自己</button>';document.body.append(m)}
function createDraft(){window.open("https://xiumi.us/studio/v5#/paper/for/123/cube/0")}
for(let i=0;i<23;i++){
 const card=document.createElement('div');card.className='show-item';
 card.innerHTML='<span class="show-tpl-flag"></span><img class="show-cover" width=22 src="https://img.invalid/raw.png">'+
 '<span class="title">模板'+i+'</span><button class="show-action" ng-click="onPreviewShowGoodsClicked" onclick="preview()">预览</button>';
 document.body.append(card);
}
</script>"""


class PlanTests(unittest.TestCase):
    def test_reopen_allowlist_is_path_and_type_specific(self):
        url = "https://img.xiumi.us/xmi/ua/id.jpg"
        def kinds(a,b):
            return [difference_kind(path,a,b) for path in changed_paths(a,b)]
        def attr(value):
            return {"items":[{"_comp":{"$$tnEditingAttr":value}}]}
        absent = {"items":[{"_comp":{}}]}
        selected = attr({"selected":True})
        self.assertEqual(kinds(absent,selected), ["selection"])
        self.assertEqual(kinds(selected,attr({"selected":False})), ["selection"])
        for changed in [attr({"selected":1}), attr({"selected":True,"locked":True}),
                        attr({"selected":"true"}), attr({"other":True})]:
            self.assertIn("other", kinds(absent,changed))
        self.assertEqual(kinds({"cover":url},{"cover":url[6:]}), ["imageProtocol"])
        for changed in [url[6:]+"?crop",url[6:].replace("/id","/other"),url.replace("https","http")]:
            self.assertEqual(kinds({"cover":url},{"cover":changed}), ["other"])
        self.assertEqual(kinds({"desc":url},{"desc":url[6:]}), ["other"])

    def test_photo_brief_uses_display_orientation(self):
        with tempfile.TemporaryDirectory() as tmp:
            photo = Path(tmp) / "照片.jpg"
            exif = Image.Exif()
            exif[274] = 6
            Image.new("RGB",(80,40)).save(photo,exif=exif)
            self.assertEqual(brief([{"file":photo},{"file":photo},{"file":None}]),
                             [(1,"照片.jpg 竖 40×80"),(2,"照片.jpg 竖 40×80"),(3,"缺图")])

    def test_legacy_front_view_only_on_known_native_upgrade(self):
        def snapshot(value, component="_comp"):
            return {"items":[{component:{"_viewport":{"_FRONTVIEW":value}}}]}
        old = "123456789:1804000000:11223344:11223344:12000000:24"
        new = "b3:12345678901234:1234567890:11223344:101010:100000:39:" + "ac" * 20
        def kind(before, after, key="_comp"):
            a, b = snapshot(before, key), snapshot(after, key)
            path, = changed_paths(a,b)
            return difference_kind(path,a,b)
        self.assertEqual(kind(old,new),"legacyFrontView")
        for before, after in ((old,new[:-1]), (old.replace(":","-"),new), (old, new.replace("b3","b4")),
                              (old, "b3:123"), (old + ":1",new), (old,123), (new,old)):
            self.assertEqual(kind(before,after),"other")
        self.assertEqual(kind(old,new,"txt1"),"other")

    def test_inherited_bold_and_direct_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "样式.docx"
            ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
            with ZipFile(path, "w") as f:
                f.writestr("word/styles.xml", f"""<w:styles {ns}>
                  <w:style w:type="character" w:styleId="a"><w:rPr><w:b/></w:rPr></w:style>
                  <w:style w:type="character" w:styleId="b"><w:basedOn w:val="a"/></w:style>
                  <w:style w:type="paragraph" w:styleId="s"><w:rPr><w:b/></w:rPr></w:style>
                  </w:styles>""")
                f.writestr("word/document.xml", f"""<w:document {ns}><w:body><w:p>
                  <w:r><w:rPr><w:rStyle w:val="b"/></w:rPr><w:t>强调</w:t></w:r>
                  <w:r><w:rPr><w:rStyle w:val="b"/><w:b w:val="0"/></w:rPr><w:t>普通</w:t></w:r>
                  </w:p><w:p><w:pPr><w:pStyle w:val="s"/></w:pPr>
                  <w:r><w:t>小标题</w:t></w:r></w:p></w:body></w:document>""")
            parts, _ = from_word(path, Path(tmp)/"word")
            self.assertEqual([r["bold"] for p in parts for r in p["runs"]], [True, False, True])

    def test_word_runs_and_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "稿件.docx"
            with ZipFile(path, "w") as f:
                f.writestr("word/document.xml", """<w:document
                  xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                  xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
                  xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><w:body><w:p>
                  <w:r><w:rPr><w:b/></w:rPr><w:t>粗体</w:t></w:r>
                  <w:hyperlink r:id="h"><w:r><w:t>link</w:t></w:r></w:hyperlink>
                  <w:r><w:drawing><a:blip r:embed="i"/></w:drawing></w:r><w:r><w:t>图后</w:t></w:r>
                  </w:p></w:body></w:document>""")
                f.writestr("word/_rels/document.xml.rels", """<Relationships>
                  <Relationship Id="h" Target="https://example.invalid" TargetMode="External"/>
                  <Relationship Id="i" Target="media/a.jpg"/></Relationships>""")
                f.writestr("word/media/a.jpg", b"image")
            parts, warnings = from_word(path, Path(tmp)/"word")
            self.assertTrue(warnings)
            self.assertTrue(parts[0]["runs"][0]["bold"])
            self.assertEqual(parts[0]["runs"][1]["href"], "https://example.invalid")
            self.assertEqual(parts[2]["text"], "图后")
            plan = make_plan(parts, [(0,[1,2,3])], (0,1), flow={0:(0,1)})
            with self.assertRaisesRegex(ValueError, "UNCONFIRMED"):
                bind_images(plan, {})
            for refs in ([1,3], [3,2,1], [1,2,2,3]):
                with self.assertRaisesRegex(ValueError, "SOURCE_ORDER"):
                    make_plan(parts, [(0,refs)], (0,1))


class FastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(channel="msedge", args=edge_args())
        cls.addClassCleanup(cls.browser.close)
        cls.images = {}
        with Image.open(REFERENCE) as ref:
            for name, account in (("official","官微"), ("chaser","追光者")):
                out = io.BytesIO()
                y = CARDS[account]
                ref.crop((42,y,529,y+271)).resize((340,189)).save(out,format="PNG")
                cls.images[name] = out.getvalue()
        out = io.BytesIO()
        Image.new("RGB",(120,80),"teal").save(out,format="PNG")
        cls.images["raw"] = out.getvalue()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name)/"run.jsonl"
        log.touch()
        ctx = self.browser.new_context(service_workers="block")
        self.addCleanup(ctx.close)
        ctx.route("**/*",self.route)
        self.fast = f = FastLayout(ctx,log)
        f.cache.mkdir()
        self.photos = [f.cache / f"{i}.png" for i in (1,2)]
        for i,file in enumerate(self.photos):
            file.write_bytes(b"a"*(123+i))

    def route(self, route):
        url = route.request.url
        if url.startswith(("https://img.invalid/", "https://img.xiumi.us/")):
            return route.fulfill(content_type="image/png",body=self.images.get(Path(url.partition("?")[0]).stem,self.images["raw"]))
        html = EDITOR if "/studio/v5" in url else SHOP
        if "/board/" in url:
            html = """<div class="tn-reader-paper" style="height:500px"><div class="tn-board-body">
              <div class="tn-show-cube on-transition">预览</div></div></div>
              <script>setTimeout(()=>document.querySelector('.tn-show-cube').className=
                'tn-show-cube on-screen',100)</script>"""
        route.fulfill(content_type="text/html; charset=utf-8",body=html)

    def test_shop_to_preview(self):
        f = self.fast
        self.assertIn("活动回顾", f.labels()["用途"])
        f.page.locator(".show-cover").first.evaluate("""e=>{
          const c=document.createElement('div');c.className='show-cover';
          c.style.backgroundImage='url(https://img.invalid/cover.png)';
          c.innerHTML='<img src="https://img.invalid/icon-review-count.png" width=16>';e.replaceWith(c);
        }""")
        f.page.locator(".show-item .title").first.evaluate("e=>e.textContent = '活动回顾 简约'")
        f.source([{"text":"精彩活动回顾"}, {"text":"导语。" * 60}])
        self.assertTrue(f.sheet({"用途":"活动回顾"}).exists())
        self.assertEqual(f.fit["type"], "活动回顾")
        self.assertIn("长文", f.fit["needs"])
        self.assertEqual(f.fit["titleHints"]["1"], ["题材", "长文"])
        self.assertEqual(f.page.locator("#xiumi-member-sheet").count(), 0)
        self.assertIn("cover.png", f.shop.batch[0]["cover"])
        self.assertEqual(len(f.shop.batch),20)
        chosen = f.pick(2)
        self.assertEqual(f.shop.preview_frame.content_frame().locator(".on-screen").count(), 1)
        self.assertTrue(chosen["memberFree"])
        self.assertEqual(chosen["use"],["另存给自己"])
        with self.assertRaises(RuntimeError):
            f.create(reviewed=False)
        f.page.locator(".price").evaluate("e=>e.innerText='购买收费'")
        with self.assertRaises(RuntimeError):
            f.create(reviewed=True)
        self.assertFalse(f.shop.attempted)
        f.page.locator(".price").evaluate("e=>e.innerText='会员模板，可免费使用'")
        f.create(reviewed=True)
        self.assertTrue(f.shop.attempted)
        with self.assertRaises(RuntimeError):
            f.create(reviewed=True)
        self.end_to_end("追光者")

    def test_owned_member_template_requires_unchanged_unambiguous_preview(self):
        f = self.fast
        f.labels()
        f.sheet({"用途":"活动回顾"})
        f.page.evaluate("""() => {
          const show=window.preview;
          window.preview=()=>{show();document.querySelector('.price').innerText='已购买'};
        }""")
        chosen = f.pick(2)
        self.assertEqual(chosen["access"],"owned")
        self.assertFalse(chosen["memberFree"])
        price = f.page.locator(".price")
        for value in ["未购买", "已购买，另付 2 米点", "会员模板，可免费使用\n付费", "会员模板，可免费使用", ""]:
            price.evaluate("(e,value)=>e.innerText=value", value)
            with self.assertRaisesRegex(RuntimeError, "MEMBER_UNCONFIRMED"):
                f.create(reviewed=True)
        price.evaluate("e=>{e.innerText='已购买';e.after(e.cloneNode(true))}")
        with self.assertRaisesRegex(RuntimeError, "MEMBER_UNCONFIRMED"):
            f.create(reviewed=True)
        price.last.evaluate("e=>e.remove()")
        price.evaluate("e=>e.insertAdjacentHTML('afterend','<button id=pay>购买会员</button>')")
        with self.assertRaisesRegex(RuntimeError, "MEMBER_UNCONFIRMED"):
            f.create(reviewed=True)
        f.page.locator("#pay").evaluate("e=>e.remove()")
        self.assertFalse(f.shop.creation.exists())
        self.assertEqual(f.create(reviewed=True)["draft"],DRAFT)
        self.assertTrue(f.shop.creation.exists())

    def receipt(self, duplicate=False, wrong=False):
        f = self.fast
        f.labels()
        f.sheet({"用途":"活动回顾"})
        f.pick(2)
        f.page.evaluate("""([duplicate,wrong])=>{
          const button=document.createElement("button");
          button.textContent="我的图文";document.body.prepend(button);
          button.onclick=()=>{
            location.hash="/studio/papers";
            const date=new Date();
            const time=date.getFullYear()+'年'+(date.getMonth()+1)+'月'+date.getDate()+'日 '+
              date.getHours()+':'+String(date.getMinutes()).padStart(2,'0');
            const card='<div class="show-item"><div class="title">模板1</div><div class="time">'+time+
              '</div><a href="https://xiumi.us/studio/v5#/paper/for/123"><span>编辑</span></a>'+
              '<div class="title">模板1</div></div>';
            document.body.innerHTML=card+(duplicate?card:'');
          };
          window.createDraft=()=>{
            localStorage.creates=Number(localStorage.creates||0)+1;
            const m=document.querySelector(".modal");
            m.innerText="另存成功 '"+(wrong?"其他":"模板1")+"' 已经成功保存到 '我的图文' 中 ";
            const ack=document.createElement("button");ack.innerText="确定";ack.onclick=()=>m.remove();
            m.append(ack);
          };
        }""", [duplicate, wrong])
        return f.create(reviewed=True)

    def test_copy_receipt_opens_only_the_confirmed_edit_link(self):
        self.assertEqual(self.receipt()["draft"], DRAFT)
        self.assertEqual(self.fast.session.baseline["draft"], DRAFT)
        self.assertEqual(self.fast.page.evaluate("localStorage.creates"), "1")

    def test_copy_receipt_rejects_ambiguous_or_old_cards(self):
        f = self.fast
        with self.assertRaisesRegex(RuntimeError, "DRAFT_UNCONFIRMED"):
            self.receipt(duplicate=True)
        self.assertIsNone(f.session)
        cards = f.page.locator(".show-item")
        cards.last.evaluate("e=>e.remove()")
        cards.locator(".time").evaluate("e=>e.innerText='2021年12月19日 15:20'")
        with self.assertRaisesRegex(RuntimeError, "DRAFT_UNCONFIRMED"):
            f.shop._receipt_link(cards,"模板1")
        with self.assertRaises(RuntimeError):
            f.create(reviewed=True)
        self.assertEqual(f.page.evaluate("localStorage.creates"), "1")

    def test_copy_receipt_rejects_incorrect_title(self):
        with self.assertRaisesRegex(RuntimeError, "DRAFT_UNCONFIRMED"):
            self.receipt(wrong=True)
        self.assertIsNone(self.fast.session)
        self.assertEqual(self.fast.page.locator(".modal").count(), 1)

    def test_receipt_ignores_only_previously_seen_work(self):
        f = self.fast
        f.context.add_init_script("""if (location.hash==='#/studio/papers')
          addEventListener('DOMContentLoaded',()=>document.body.innerHTML=
            '<div class="show-item"><a href="https://xiumi.us/studio/v5#/paper/for/122">编辑</a></div>');
          addEventListener('hashchange',()=>{
            if(location.hash==='#/studio/papers'){
              const old=document.querySelector('.show-item').cloneNode(true);
              old.querySelector('a').href='https://xiumi.us/studio/v5#/paper/for/122';
              document.body.prepend(old);
            }
          })""")
        self.assertEqual(self.receipt()["draft"],DRAFT)
        self.assertEqual(f.shop.existing,{"https://xiumi.us/studio/v5#/paper/for/122/cube/0"})
        self.assertEqual(f.shop.page.locator(".show-item").count(),2)
        self.assertEqual(f.page.evaluate("localStorage.creates"),"1")

    def papers_after_copy(self):
        f = self.fast
        f.context.add_init_script("""if(location.hash==='#/studio/papers' && localStorage.creates)
          addEventListener('DOMContentLoaded',()=>{
            const d=new Date();
            const time=d.getFullYear()+'年'+(d.getMonth()+1)+'月'+d.getDate()+'日 '+
              d.getHours()+':'+String(d.getMinutes()).padStart(2,'0');
            document.body.innerHTML='<div class="show-item"><div class="title">模板1</div>'+
              '<div class="time">'+time+'</div><a href="https://xiumi.us/studio/v5#/paper/for/123">编辑</a></div>';
          })""")

    def test_unsettled_list_after_matching_receipt_rechecks_without_opening_editor(self):
        f = self.fast
        self.papers_after_copy()
        f.context.add_init_script("""addEventListener('hashchange',()=>{
          if(location.hash==='#/studio/papers') document.querySelector('.time').textContent='加载中';
        })""")
        with self.assertRaisesRegex(RuntimeError,"DRAFT_REVIEW_REQUIRED"):
            self.receipt()
        self.assertTrue(f.shop.pending_link.endswith(DRAFT))
        self.assertIsNone(f.session)
        self.assertEqual(f.shop.created_pages(),[])
        self.assertEqual(f.context.pages,[f.page])
        with self.assertRaisesRegex(RuntimeError,"CREATE_ATTEMPTED"):
            f.create(reviewed=True)
        self.assertEqual(f.page.evaluate("localStorage.creates"),"1")

    def test_missing_receipt_finds_candidate_read_only_and_restart_never_recreates(self):
        f = self.fast
        self.papers_after_copy()
        f.labels()
        f.sheet({"用途":"活动回顾"})
        f.pick(2)
        f.page.evaluate("()=>{window.createDraft=()=>localStorage.creates=Number(localStorage.creates||0)+1}")
        self.assertIsNone(f.page.evaluate("localStorage.creates"))
        with patch("xiumi_templates.CREATE_WAIT",0), self.assertRaisesRegex(RuntimeError,"DRAFT_REVIEW_REQUIRED"):
            f.create(reviewed=True)
        self.assertIsNone(f.session)
        self.assertEqual(f.shop.created_pages(),[])
        resumed = FastLayout(f.context,f.log)
        resumed.labels()
        self.assertTrue(resumed.shop.find_created().endswith(DRAFT))
        with self.assertRaisesRegex(RuntimeError,"CREATE_ATTEMPTED"):
            resumed.shop.create("另存给自己")
        self.assertEqual(f.page.evaluate("localStorage.creates"),"1")

    def prepared(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"原文。"}])
        f.stage([(1,[1])],(0,2))
        f.compose(checked=True)
        f.insert_footer("官微")
        f.metadata("标题","摘要")
        return f

    def test_save_checks_latest_body_even_after_prior_audit(self):
        f = self.prepared()
        self.assertFalse(f.audit()["issues"])
        f.editor.run("items[0].txt1.text='<p>误改</p>';render()")
        with self.assertRaisesRegex(RuntimeError,"AUDIT_FAILED"):
            f.save(checked=True)
        self.assertIsNone(f.editor.run("return localStorage.clicks"))
        self.assertFalse((f.cache/"save-attempt.json").exists())

    def test_reopen_card_selection_cover_and_resume(self):
        f = self.prepared()
        f.editor.run("""data.cover='https://img.xiumi.us/xmi/ua/test.png';
          items.at(-1)._comp.$$tnEditingAttr={selected:true};
          el('.save').addEventListener('click',()=>{
            const copy=JSON.parse(localStorage.items);
            delete copy.at(-1)._comp.$$tnEditingAttr;
            localStorage.items=JSON.stringify(copy);
            localStorage.cover=data.cover.slice(6);
          })""")
        result = f.save(checked=True)
        self.assertEqual(result["kinds"],{"imageProtocol":1,"selection":1})
        self.assertFalse(result["identical"])
        self.assertTrue(result["reviewable"])
        resumed = FastLayout(f.context,f.log)
        self.assertIn("resume",resumed.open(DRAFT))
        self.assertEqual(resumed.recheck_save(),result)
        with self.assertRaises(RuntimeError):
            resumed.preview(reviewed_differences=True)
        self.assertFalse(resumed.audit(reopened=True)["issues"])
        self.assertEqual(len(resumed.preview(reviewed_differences=True)),2)
        with self.assertRaisesRegex(RuntimeError,"SAVE_ATTEMPTED"):
            resumed.save(checked=True)
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")

    def test_legacy_footer_needs_explicit_review_and_clean_reopened_audit(self):
        f = self.prepared()
        f.editor.run("""items.at(-2)._comp._viewport={_FRONTVIEW:'123:456:789:111:222:24'};
          el('.save').addEventListener('click',()=>{
            const copy=JSON.parse(localStorage.items);
            copy.at(-2)._comp._viewport._FRONTVIEW='b3:123456:111:222:333:444:39:'+'a'.repeat(40);
            localStorage.items=JSON.stringify(copy);
          })""")
        result = f.save(checked=True)
        self.assertFalse(result["identical"])
        self.assertTrue(result["reviewable"])
        self.assertEqual(result["kinds"], {"legacyFrontView":1})
        with self.assertRaises(RuntimeError):
            f.preview(reviewed_differences=True)
        self.assertFalse(f.audit(reopened=True)["issues"])
        with self.assertRaises(RuntimeError):
            f.preview()
        self.assertEqual(len(f.preview(reviewed_differences=True)), 2)
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")

    def test_save_timeout_recovers_without_second_click(self):
        from playwright.sync_api import TimeoutError as BrowserTimeout
        f = self.prepared()
        with patch.object(f.editor.page, "get_by_text",side_effect=BrowserTimeout("no toast")):
            result = f.save(checked=True)
        self.assertFalse(result["receipt"])
        self.assertTrue(result["identical"])
        self.assertEqual(f.recheck_save(),result)
        self.assertFalse(f.audit(reopened=True)["issues"])
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")

    def test_verified_revision_needs_a_real_change_and_fresh_baseline(self):
        f = self.prepared()
        f.save(checked=True)
        with self.assertRaisesRegex(RuntimeError,"REOPEN_AUDIT_REQUIRED"):
            f.begin_revision(checked=True)
        self.assertFalse(f.audit(reopened=True)["issues"])
        with self.assertRaisesRegex(RuntimeError,"REVISION_UNCONFIRMED"):
            f.begin_revision(checked=False)
        f.begin_revision(checked=True)
        with self.assertRaisesRegex(RuntimeError,"UNCHANGED_DRAFT"):
            f.save(checked=True)
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")
        f.editor.run("items[0]._comp.style={marginTop:'12px'};render()")
        self.assertTrue(f.save(checked=True)["identical"])
        self.assertFalse(f.audit(reopened=True)["issues"])
        self.assertEqual(f.editor.run("return localStorage.clicks"),"2")
        f.editor.run("localStorage.title='其他人刚刚编辑'")
        with self.assertRaisesRegex(RuntimeError,"STALE_DRAFT"):
            f.begin_revision(checked=True)
        self.assertTrue((f.cache/"save-attempt.json").exists())
        self.assertEqual(f.editor.run("return localStorage.clicks"),"2")

    def test_diagnostics_log_numbers_without_content(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"不应出现在日志中的测试段落。"}])
        with self.assertRaisesRegex(ValueError,"SLOT_MISMATCH"):
            f.stage([(0,[1])],(0,2))
        raw = f.log.read_text(encoding="utf-8")
        self.assertNotIn("不应出现在日志",raw)
        failure = json.loads(raw.splitlines()[-1])
        self.assertEqual((failure["code"],failure["group"],failure["refs"]),("SLOT_MISMATCH",0,[1]))

    def end_to_end(self, account):
        f = self.fast
        start = monotonic()
        f.source([{"text":"标题"}, {"text":"引言"},
                  {"text":"粗体Team<test>", "runs":[{"text":"粗体","bold":True},
                      {"text":"Team<test>","href":"https://example.invalid/?a=1&b=2"}]},
                  *[{"file":str(file)} for file in self.photos],
                  {"text":"合影"}, {"text":"图后正文"}])
        staged = f.stage([(1,[2]), (0,[3,4,5,6,7])],(0,2),flow={0:(0,1)},skip={1:"标题"},
                         captions=[6],line_height="1.8",upload=True)
        self.assertEqual(staged["groups"],2)
        f.page.wait_for_function("()=>!uploaded.uploading")
        self.assertEqual(f.collect()["matched"],0)
        self.assertEqual(f.collect(verified_batch=True)["matched"],2)
        with self.assertRaises(RuntimeError):
            f.compose(checked=False)
        f.compose(checked=True)
        raw = f.editor.state(snapshot=True)["items"]
        self.assertEqual(len(raw),2)
        group = raw[1]["col1"]["items"]
        self.assertEqual(len(group),5)
        self.assertIn("<strong>粗体</strong>",group[0]["txt1"]["text"])
        self.assertIn("Team&lt;test&gt;",group[0]["txt1"]["text"])
        self.assertIn("break-all",group[0]["txt1"]["text"])
        self.assertIn("2em",group[4]["txt1"]["text"])
        self.assertIn("0.9em",group[3]["txt1"]["text"])
        self.assertIn("_123.",group[1]["img1"]["src"])
        self.assertIn("_124.",group[2]["img1"]["src"])
        with self.assertRaises(ValueError):
            f.insert_footer(None)
        self.assertFalse(f.audit()["issues"])
        f.insert_footer(account,{"图文":"甲&乙","审核":"某某","责编":""})
        with self.assertRaises(RuntimeError):
            f.insert_footer(account)
        f.metadata("标题","摘要",self.photos[0])
        current = f.editor.state(snapshot=True)
        self.assertIn("_123.",current["cover"])
        self.assertEqual(len(current["items"]),4)
        tail = current["items"][-2]["txt1"]["text"]
        for value in ["图文：甲&amp;乙","排版：","审核：某某","终审：","OEI-HUST"]:
            self.assertIn(value,tail)
        self.assertNotIn("旧名字",tail)
        labels = ["图文：", "排版：", "审核：", "责编：", "终审："]
        self.assertEqual(sorted(labels,key=tail.index), labels)
        expected = "official" if account=="官微" else "chaser"
        self.assertIn(expected,current["items"][-1]["img1"]["src"])
        with self.assertRaises(RuntimeError):
            f.save(checked=False)
        self.assertTrue(f.save(checked=True)["identical"])
        self.assertFalse(f.audit(reopened=True)["issues"])
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")
        self.assertEqual(len(f.preview()),2)
        self.assertEqual([w["width"] for w in f.widths], [320,360,375,414])
        self.assertEqual(f.session.check.page.locator("iframe").evaluate("e=>e.style.width"), "")
        self.assertEqual(f.session.check.page.frames[1].evaluate("innerWidth"),300)
        print(f"offline {account}: {monotonic()-start:.2f}s",flush=True)

    def test_assemble_and_verify_one_new_article(self):
        f = self.fast
        f.source([{"text":"活动正文。"}, *[{"file":p} for p in self.photos], {"text":"图后正文。"}])
        f.labels()
        f.sheet({"用途":"活动回顾"})
        f.pick(2)
        with patch.object(f.shop,"_papers",wraps=f.shop._papers) as listing:
            info=f.create(reviewed=True,images=[2,3])
        self.assertEqual(info["upload"]["selected"],2)
        self.assertIs(f.session.check.page,listing.call_args.args[0])
        self.assertIsNot(f.session.check.page,f.page)
        f.stage(**f.arrange(replace=(0,2)))
        opts = dict(checked=True,title="活动回顾",desc="分享摘要",account="追光者",
                    names={"图文":"张同学"},cover_file=self.photos[0])
        with self.assertRaisesRegex(RuntimeError,"RECEIPTS_REQUIRED"):
            f.assemble(**opts)
        with patch.object(f.controls,"_tab",wraps=f.controls._tab) as tab, \
                patch("xiumi_controls.card_identity",side_effect=AssertionError("extra screenshot")):
            result=f.assemble(**opts,verified_batch=True)
        self.assertEqual([c.args[0] for c in tab.call_args_list],["图文收藏"])
        self.assertEqual(result["next"],"review")
        self.assertFalse(result["audit"]["issues"])
        self.assertEqual(result["audit"]["pictures"],2)
        state=f.editor.state(snapshot=True)
        self.assertIn("张同学",state["items"][-2]["txt1"]["text"])
        self.assertIn("chaser",state["items"][-1]["img1"]["src"])
        self.assertEqual(state["title"],"活动回顾")
        self.assertEqual(state["desc"],"分享摘要")
        self.assertIn("file-sz_123",state["cover"])
        with self.assertRaisesRegex(RuntimeError,"ASSEMBLY_STATE"):
            f.assemble(**opts)
        with self.assertRaises(RuntimeError):
            f.save_verified(checked=False)
        self.assertIsNone(f.editor.run("return localStorage.clicks"))
        saved=f.save_verified(checked=True)
        self.assertEqual(saved["next"],"preview")
        self.assertTrue(saved["save"]["receipt"])
        self.assertTrue(f.reopened_checked)
        with self.assertRaisesRegex(RuntimeError,"SAVE_ATTEMPTED"):
            f.save_verified(checked=True)
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")
        self.assertFalse(f.session.check.page.locator("iframe").count())
        for text in ["张同学","图后正文。","分享摘要"]:
            self.assertNotIn(text,f.log.read_text(encoding="utf8"))

    def test_stage_includes_confirmed_separate_cover_once(self):
        f=self.fast
        f.open(DRAFT)
        f.source([{"text":"活动正文。"},{"file":self.photos[0]}])
        plan=f.arrange(replace=(0,2))
        with self.assertRaisesRegex(ValueError,"COVER_FILE"):
            f.stage(**plan,cover_file=self.photos[1])
        with patch.object(f.controls,"upload") as upload:
            f.stage(**plan,upload=True,cover_file=self.photos[0])
            self.assertEqual(upload.call_args.args[0],[str(self.photos[0])])
        self.assertEqual(f.stage(**plan,upload=True,cover_file=self.photos[1])["unbound"],2)
        result=f.assemble(checked=True,verified_batch=True,title="标题",desc="摘要",
                          account="官微",cover_file=self.photos[1])
        self.assertEqual(result["next"],"review")
        self.assertEqual(result["audit"]["pictures"],1)
        self.assertIn("file-sz_124",f.editor.state()["cover"])
        self.assertEqual(f.editor.run("return uploaded.assets.length"),2)

    def test_article_new_to_phone_stops_for_each_review(self):
        f = self.fast
        f.source([{"text":"开场。"}, {"file":self.photos[0]}, {"text":"结束。"}])
        f.labels()
        self.assertEqual(f.auto_sheet()["next"],"tags")
        f.source([{"text":"活动回顾。"}, {"file":self.photos[0]}, {"text":"结束。"}])
        self.assertEqual(f.auto_sheet()["next"],"pick")
        self.assertEqual(f.shop.tags,{"用途":"活动回顾"})
        with self.assertRaisesRegex(RuntimeError,"SHEET_STATE"):
            f.auto_sheet()
        f.pick(2)
        opts = dict(create=True, reviewed=True, replace="all", upload=True, cover_file=self.photos[1])
        for change in ({"reviewed":False}, {"replace":None}, {"create":False},
                       {"typo":True}, {"cover_file":f.cache/"missing.jpg"}):
            with self.subTest(change=change), self.assertRaises((TypeError, ValueError, RuntimeError)):
                f.prepare_article(**{**opts, **change})
            self.assertFalse(f.shop.creation.exists())
        p = f.prepare_article(**opts)
        self.assertEqual((p["next"],p["draft"],p["replace"]),("plan",DRAFT,(0,2)))
        self.assertEqual(p["groups"],[(0,[1,2,3])])
        self.assertEqual(p["stage"]["unbound"],2)
        self.assertFalse(f.composed)
        self.assertEqual(f.editor.state(), f.session.baseline)
        with self.assertRaisesRegex(RuntimeError,"UPLOAD_PENDING"):
            f.prepare_article(replace=(0,2),upload=True)
        r = f.assemble(checked=True, verified_batch=True, account="官微", title="新闻",
                       desc="现场", cover_file=self.photos[1])
        self.assertEqual(r["next"], "review")
        self.assertIsNone(f.editor.run("return localStorage.clicks"))
        result = f.save_verified(checked=True, capture=True)
        self.assertEqual(result["next"], "inspect")
        self.assertEqual([r["width"] for r in f.widths], [320,360,375,414])
        self.assertTrue(result["boards"] and all(Path(p).exists() for p in result["boards"]))
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")
        from xiumi_runlog import timing_report
        times=timing_report(f.log)
        self.assertGreater(times["preview_ms"], 0)
        self.assertTrue({"prepare_article","upload","save_baseline","receipt","server_read"} <=
                        set(times["stage_ms"]))

    def test_article_bad_range_and_source_do_not_upload_or_reuse_previous_plan(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"开场。"}, {"file":self.photos[0]}])
        self.assertEqual(f.prepare_article(replace=(0,2))["next"],"plan")
        with patch.object(f.controls,"upload",side_effect=AssertionError("upload before validation")):
            result = f.prepare_article(replace=(1,1),upload=True)
            self.assertEqual((result["next"], result["code"]), ("components","NO_BODY"))
            self.assertIsNone(f.plan)
            self.assertTrue(result["components"])
            with self.assertRaisesRegex(ValueError,"SOURCE_CONFLICT"):
                f.prepare_article(replace=(0,2),upload=True,outline=dict(f.outline,title=2))
        self.assertEqual(f.editor.state(), f.session.baseline)

    def test_article_uncertain_copy_is_read_only(self):
        f = self.fast
        self.papers_after_copy()
        f.source([{"text":"开场。"}, {"file":self.photos[0]}])
        f.labels()
        f.sheet({"用途":"活动回顾"})
        f.pick(2)
        f.page.evaluate("()=>{window.createDraft=()=>localStorage.creates=Number(localStorage.creates||0)+1}")
        opts = dict(create=True, reviewed=True, replace="all", upload=True)
        with patch("xiumi_templates.CREATE_WAIT",0):
            result = f.prepare_article(**opts)
        self.assertEqual((result["next"],result["code"]), ("draft","DRAFT_REVIEW_REQUIRED"))
        self.assertTrue(result["candidate"].endswith(DRAFT))
        self.assertIsNone(f.session)
        self.assertEqual(f.prepare_article(**opts)["code"],"CREATE_ATTEMPTED")
        self.assertEqual(f.page.evaluate("localStorage.creates"),"1")

    def test_article_preconfirmed_photos_overlap_scan_only_after_target_check(self):
        f=self.fast
        f.source([{"text":"正文。"}, *[{"file":p} for p in self.photos]])
        f.labels()
        f.sheet({"用途":"活动回顾"})
        f.pick(2)
        opts=dict(create=True,reviewed=True,replace="all")
        for bad in (dict(images=[1]), dict(images=[2,4]), dict(images=[2],upload=True)):
            with self.assertRaises(ValueError):
                f.prepare_article(**opts,**bad)
            self.assertFalse(f.shop.creation.exists())
        scan=f.scan
        def check():
            self.assertTrue(f.session.baseline and f.controls.uploading)
            return scan()
        with patch.object(f,"scan",side_effect=check):
            p=f.prepare_article(**opts,images=[2,2])
        self.assertEqual(p["next"],"plan")
        self.assertEqual(p["stage"]["outsideBatch"],[3])
        self.assertEqual(f.collect(verified_batch=True)["matched"],1)
        self.assertEqual(f.upload([2,3])["selected"],1)
        self.assertEqual(f.collect(verified_batch=True)["matched"],1)
        self.assertEqual(len(f.assets),2)
        self.assertFalse(f.composed)

    def test_article_known_difference_audited_but_not_approved(self):
        f = self.prepared()
        f.editor.run("""items.at(-1)._comp.$$tnEditingAttr={selected:true};
          el('.save').addEventListener('click',()=>{
            const copy=JSON.parse(localStorage.items);
            delete copy.at(-1)._comp.$$tnEditingAttr;
            localStorage.items=JSON.stringify(copy);
          })""")
        result = f.save_verified(checked=True, capture=True)
        self.assertEqual(result["next"],"compare")
        self.assertEqual(result["save"]["locations"],{"selection":[2]})
        self.assertFalse(result["audit"]["issues"])
        self.assertTrue(f.reopened_checked)
        self.assertFalse(f.session.check.page.locator("iframe").count())
        with self.assertRaises(RuntimeError):
            f.preview()
        resumed = FastLayout(f.context, f.log)
        resumed.open(DRAFT)
        self.assertEqual(resumed.recheck_verified(),result)
        self.assertTrue(resumed.reopened_checked)
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")

    def test_article_preview_failure_preserves_save_result(self):
        f = self.prepared()
        with patch.object(f,"preview",side_effect=RuntimeError("PREVIEW_UNSTABLE 等待加载")):
            r = f.save_verified(checked=True,capture=True)
        self.assertEqual((r["next"], r["code"]), ("preview","PREVIEW_UNSTABLE"))
        self.assertTrue(r["save"]["receipt"] and r["save"]["identical"])
        self.assertTrue(f.preview(grouped=True))
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")

    def test_article_missing_receipt_never_triggers_auto_save_from_preview(self):
        from playwright.sync_api import TimeoutError as BrowserTimeout
        f = self.prepared()
        with patch.object(f.editor.page,"get_by_text",side_effect=BrowserTimeout("no toast")):
            result = f.save_verified(checked=True,capture=True)
        self.assertEqual(result["next"],"compare")
        self.assertFalse(result["save"]["receipt"])
        self.assertNotIn("audit", result)
        f.audit(reopened=True)
        with self.assertRaisesRegex(RuntimeError,"SAVE_RECEIPT_REQUIRED"):
            f.preview()
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")

    def test_assembly_stops_before_unverified_actions(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"正文。"},{"file":self.photos[0]}])
        f.stage([(0,[1,2])],(0,2),flow={0:(0,1)})
        before=f.editor.state(snapshot=True)
        opts=dict(checked=True,title="标题",desc="",account="官微")
        for change in ({"checked":False},{"title":" "},{"account":None},{"names":{"微信公众号":"甲"}},
                       {"cover_file":self.photos[1]}, {"receipts":[{}]}, {}):
            with self.subTest(change=change), self.assertRaises((ValueError,RuntimeError)):
                f.assemble(**{**opts,**change})
            self.assertEqual(before,f.editor.state(snapshot=True))
        f.reuse({self.photos[0]:"https://img.invalid/raw.png"})
        for key in ("warnings","issues"):
            report={"issues":[],"warnings":[]}
            report[key]=[{"code":"TEST"}]
            with patch.object(f,"audit",return_value=report):
                self.assertEqual(f.assemble(**opts)["next"],"body")
            self.assertFalse(f.fields or f.signed or f.controls.footer_attempted)
            self.assertEqual(f.editor.state()["title"],before["title"])
            f.rollback()

    def test_assembly_conflicting_receipts_can_resume_without_upload(self):
        f=self.fast
        self.photos[1].write_bytes(self.photos[0].read_bytes())
        f.open(DRAFT)
        f.source([{"text":"活动正文。"}, *[{"file":p} for p in self.photos]])
        f.stage(**f.arrange(replace=(0,2)),upload=True)
        opts=dict(checked=True,title="标题",desc="",account="官微")
        result=f.assemble(**opts,verified_batch=True)
        self.assertEqual(result["next"],"receipts")
        self.assertEqual(len(result["unconfirmed"]),2)
        self.assertFalse(f.composed or f.signed or f.fields)
        receipts=[{"file":str(p),"url":f"https://img.invalid/receipt{i}.png"}
                  for i,p in enumerate(self.photos)]
        with patch.object(f.controls,"upload",side_effect=AssertionError("reupload")):
            self.assertEqual(f.assemble(**opts,receipts=receipts)["next"],"review")
        self.assertIsNone(f.editor.run("return localStorage.clicks"))

    def test_save_verified_never_approves_missing_receipts_or_changes(self):
        for receipt, same in [(True,False),(False,True)]:
            with patch.object(self.fast,"save",return_value={"receipt":receipt,"identical":same}), \
                    patch.object(self.fast,"audit",side_effect=AssertionError("unchecked change")):
                self.assertEqual(self.fast.save_verified(checked=True)["next"],"compare")

    def test_visible_cards_with_xiumi_thumbnails_and_unrelated_favorites(self):
        f=self.fast
        f.open(DRAFT)
        f.page.evaluate("""async ()=>{
          for (const e of el('#favs').querySelectorAll('img')) {
            const path=new URL(e.src).pathname;
            const url='https://img.xiumi.us/xmi'+path;
            e.parentNode.scope.fg.data.slices[0].img1.src=url;
            e.src=url+'?x-oss-process=style/xm';
          }
          for(let i=0;i<24;i++){
            const d=el('#favs').firstChild.cloneNode(true);
            d.firstChild.src='https://img.invalid/unrelated'+i+'.png';
            d.scope={fg:{data:{slices:[photo(d.firstChild.src)]}}};
            el('#favs').append(d);
          }
          await Promise.all([...el('#favs').querySelectorAll('img')].map(i=>i.decode()));
        }""")
        with patch("xiumi_controls.card_identity",side_effect=AssertionError("unneeded screenshot")), \
                patch.object(f.editor.cdp,"send",wraps=f.editor.cdp.send) as send:
            result=f.controls.inspect_footer()
        self.assertEqual(set(result["recognized"]),{"学院落款","追光者","官微"})
        self.assertEqual(sum(c.args[0]=="Page.captureScreenshot" for c in send.call_args_list),1)

    def test_footer_screenshot_fallback_and_duplicate_identity(self):
        f=self.fast
        f.open(DRAFT)
        with patch("xiumi_controls._visible_art",return_value={}), \
                patch("xiumi_controls.card_identity",wraps=card_identity) as original:
            result=f.controls.inspect_footer()
        self.assertEqual(original.call_count,2)
        self.assertEqual(set(result["recognized"]),{"学院落款","追光者","官微"})
        f.editor.run("""const original=el('#favs').firstChild;
          const c=original.cloneNode(true);c.scope=original.scope;el('#favs').append(c);""")
        with self.assertRaisesRegex(RuntimeError,"FAVORITE_AMBIGUOUS"):
            f.controls.inspect_footer()

    def test_existing_draft(self):
        self.fast.open(DRAFT)
        self.end_to_end("官微")

    def test_proposal_to_verified_preview(self):
        f = self.fast
        f.open(DRAFT)
        before = f.editor.state()
        title = "活动回顾"
        heading = "01 交流环节"
        def strong(text):
            return {"text":text, "runs":[{"text":text, "bold":True}]}
        f.source([strong(title), strong(heading), {"text":"正文"},
                  {"file":self.photos[0]}, {"text":"图后正文"}, {"text":"摄影 | 甲"}])
        args = f.propose(body=0, heading=1, flow=(0,1), replace=(0,2))
        self.assertEqual(f.editor.state(), before)
        self.assertIsNone(f.controls.uploading)
        self.assertIsNone(f.plan)
        self.assertEqual(args["groups"], [(1,[2]),(0,[3,4,5])])
        f.stage(**args, upload=True)
        f.collect(verified_batch=True)
        f.compose(checked=True)
        self.assertFalse(f.audit()["issues"])
        f.insert_footer("追光者", f.outline["names"])
        f.metadata(title,"摘要",self.photos[0])
        self.assertTrue(f.save(checked=True)["identical"])
        self.assertFalse(f.audit(reopened=True)["issues"])
        self.assertIn("摄影：甲", f.session.check.page.locator("#layer").inner_text())
        from threading import Event, get_ident
        from xiumi_proofs import phone_sheets
        started, checking = Event(), Event()
        main = get_ident()
        def boards(paths):
            self.assertNotEqual(get_ident(),main)
            started.set()
            self.assertTrue(checking.wait(5))
            return phone_sheets(paths)
        def widths(*args, **kwargs):
            self.assertEqual(get_ident(),main)
            self.assertTrue(started.wait(5))
            checking.set()
            return phone_widths(*args, **kwargs)
        with patch("xiumi_fast.phone_sheets",boards), patch("xiumi_fast.phone_widths",widths):
            self.assertEqual(len(f.preview(grouped=True)),1)
        self.assertEqual(len(f.shots),2)
        self.assertTrue(all(p.exists() for p in f.shots))
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")

    def test_arrange_native_flow_and_palette(self):
        f = self.fast
        f.open(DRAFT)
        f.editor.run("""items[0].col1.style={backgroundColor:'#fff',border:'1px solid #18527a'};
          items[0].col1.items[0].txt1.text='<p style="color:#222;margin-top:59px">正文示例</p>';
          items[1].txt1.text='<p style="background-color:#fff;color:#18527a">小标题</p>';render()""")
        f.scan()
        heading = "01 现场"
        f.source([{"text":heading,"runs":[{"text":heading,"bold":True}]},
                  {"text":"正文。"},{"file":self.photos[0]},
                  {"text":"图1 现场","captionSource":"word_style"},{"text":"后文。"}])
        before = f.editor.state()
        args = f.arrange(replace=(0,2))
        self.assertEqual(before, f.editor.state())
        self.assertEqual(f.design["flow"], (0,1))
        self.assertEqual(f.design["palette"]["heading"], "#18527a")
        self.assertIn("caption_color",args)
        f.stage(**args, upload=True)
        f.collect(verified_batch=True)
        f.compose(checked=True)
        children=f.editor.state(snapshot=True)["items"][1]["col1"]["items"]
        self.assertEqual([x["_comp"]["style"]["marginTop"] for x in children],
                         ["0px","14px","4px","16px"])
        self.assertNotIn("59px",children[0]["txt1"]["text"])
        self.assertFalse(f.audit()["issues"])
        f.rollback()
        self.assertEqual(before, f.editor.state())

    def test_editor_spacing_caption_size_and_reopen(self):
        f = self.fast
        f.open(DRAFT)
        f.editor.run("""items[0].col1.items[0].txt1.text=
          '<p style="font-size:18px;color:#222;">示例正文。</p>';
          items[0].col1.style={backgroundColor:'#fff',border:'1px solid navy'};
          items[1].txt1.text='<p>小标题</p>';render()""")
        f.scan()
        heading = "01 活动现场"
        f.source([{"text":"学院近日开展交流活动。"},
                  {"text":heading,"runs":[{"text":heading,"bold":True}]},
                  {"text":"老师演示。"},{"file":self.photos[0]},
                  {"text":"图1 现场", "captionSource":"word_style"},
                  {"text":"现场交流。"},{"text":"下一步，学院将持续开展交流。"}])
        p = f.arrange(replace=(0,2))
        self.assertEqual(p["rhythm"]["bodyPx"],18)
        f.stage(**p,upload=True)
        f.collect(verified_batch=True)
        f.compose(checked=True)
        intro, title, body = f.editor.state(snapshot=True)["items"]
        self.assertEqual(f.page.locator("#layer p").evaluate_all("ps=>ps.map(p=>p.style.textWrap)"),
                         ["pretty","balance","pretty","balance","pretty","pretty"])
        self.assertEqual(title["_comp"]["style"]["marginTop"],"24px")
        self.assertEqual(body["_comp"]["style"]["marginTop"],"12px")
        self.assertEqual(body["_comp"]["style"]["marginBottom"],"12px")
        self.assertEqual([x["_comp"]["style"]["marginTop"] for x in body["col1"]["items"]],
                         ["0px","14px","4px","16px","18px"])
        self.assertEqual(f.page.locator("#layer p").nth(3).evaluate("p=>getComputedStyle(p).fontSize"),"16.2px")
        self.assertFalse(f.audit()["issues"])
        f.insert_footer("追光者")
        f.metadata("活动交流","摘要")
        self.assertTrue(f.save(checked=True)["identical"])
        self.assertFalse(f.audit(reopened=True)["issues"])
        self.assertEqual(f.session.check.state(snapshot=True)["items"][:3],[intro,title,body])

    def test_caption_warnings_before_save_respect_inline_ink(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"活动正文。"},{"file":self.photos[0]},
                  {"text":"图1 现场","captionSource":"word_style"}])
        f.stage(**f.arrange(replace=(0,2)),upload=True)
        f.collect(verified_batch=True)
        f.compose(checked=True)
        self.assertFalse(f.audit()["warnings"])
        self.assertEqual(f.page.locator("#layer p").last.evaluate("p=>getComputedStyle(p).color"),
                         "rgb(112, 112, 112)")
        f.page.locator("#layer p").last.evaluate("""p=>{
          const body=getComputedStyle(document.querySelector('#layer p'));
          const span=document.createElement('span');
          span.style.fontSize=body.fontSize;
          span.style.color=body.color;
          span.append(...p.childNodes);
          p.append(span);
        }""")
        result=f.audit()
        self.assertFalse(result["issues"])
        self.assertEqual([(w["code"],w["group"],w["item"]) for w in result["warnings"]],
                         [("CAPTION_SIZE",0,2),("CAPTION_COLOR",0,2)])
        self.assertIsNone(f.editor.run("return localStorage.clicks"))

    def test_plain_text_spacing_and_no_negative_offset_rewrite(self):
        f = self.fast
        f.open(DRAFT)
        f.editor.run("""items[0]=text('<p>文章模板正文。</p>');items[0]._comp.style={marginTop:'-3px'};
          items[1]=text('<p>小标题</p>');render()""")
        f.scan()
        f.source([{"text":"01 对话","runs":[{"text":"01 对话","bold":True}]},
                  {"text":"问：何时开始？"},{"text":"答：今天。"},
                  {"text":"问：在哪里？"},{"text":"答：校园里。"}],genre="人物采访")
        f.stage(**f.arrange(replace=(0,2)))
        f.compose(checked=True)
        self.assertEqual(f.editor.state(snapshot=True)["items"][-1]["_comp"]["style"]["marginTop"],"-3px")
        self.assertEqual(f.page.locator("#layer p").evaluate_all("ps=>ps.map(p=>p.style.marginTop)"),
                         ["0px","0px","6px","18px","6px"])
        self.assertFalse(f.audit()["issues"])

    def test_repeated_native_photos_must_match_styles_and_have_no_links(self):
        f = self.fast
        f.open(DRAFT)
        f.editor.run("""const box=items[0], [t,p]=box.col1.items;
          box._comp.tplId="paper-cp:layout/row1-r1c1";
          box.col1.style={border:'1px solid red'};
          t._comp.tplId="paper-cp:header/1-txt-normal";
          p._comp.tplId="paper-cp:image/img-autowidth";
          const copy=structuredClone(p);copy.img1.src=url('other');copy._comp._$uuid=crypto.randomUUID();
          box.col1.items.push(copy);render()""")
        f.scan()
        f.source([{"text":"喜报。"}, *[{"file":p} for p in self.photos]])
        p = f.arrange(replace=(0,1))
        self.assertEqual(p["frames"],{0:(0,1)})
        self.assertEqual(p["groups"],[(0,[1,2,3])])
        f.stage(**p,upload=True)
        f.collect(verified_batch=True)
        f.compose(checked=True)
        self.assertFalse(f.audit()["issues"])
        self.assertEqual(len(f.editor.state(snapshot=True)["items"][0]["col1"]["items"]),3)
        f.rollback()
        for change in ("p.style={borderRadius:'20px'}", "delete p.style;p.href='https://example.invalid/'"):
            f.editor.run("const p=items[0].col1.items[2].img1;"+change)
            f.scan()
            with self.assertRaisesRegex(ValueError,"AMBIGUOUS_IMAGE"):
                f.arrange(replace=(0,1))

    def nested_template(self):
        """A side ornament title and sample frame with wrapped photo and repeated mixed rows."""
        f = self.fast
        f.context.add_init_script("""if(location.hostname==='xiumi.us' && !localStorage.items){
          const native=(type,props)=>({_comp:{tplId:'paper-cp:'+type,_$uuid:crypto.randomUUID()},...props});
          const text=(s,style={})=>native('header/1-txt-normal',{txt1:{text:'<p>'+s+'</p>',style}});
          const pic=n=>native('image/img-autowidth',{img1:{type:'image',src:'https://img.invalid/'+n+'.png',
            clipPosition:{x:3},constraint:{popupOpt:{fullSize:false}},style:{height:'35px'}}});
          const wrap=item=>native('layout/wrapper-flex',{col1:{items:[item]}});
          const single=(...items)=>native('layout/row1-r1c1',{col1:{items}});
          const title=wrap(native('layout/row1-r1c2',{
            col1:{items:[wrap(pic('icon')),wrap(pic('star'))],style:{width:'auto'}},
            col2:{items:[text('<strong>小标题示例</strong>',{textAlign:'center'})],style:{width:'80%'}}}));
          const row=n=>native('layout/row1-r1c2',{
            col1:{items:[pic(n)],style:{marginRight:'-5px'}},
            col2:{items:[text('示例段落')],style:{width:'80%',backgroundImage:'url(old.gif)'}}});
          const box=single(single(wrap(pic('sample'))),text('<br>',{textAlign:'justify'}),
                           row('a'),text('<br>'),row('b'));
          box.col1.style={border:'1px solid #a20',padding:'14px'};
          localStorage.items=JSON.stringify([text('<br>'),title,box]);
        }""")
        f.open(DRAFT)
        paths = [f.cache/f"shot-{n}.png" for n in range(5)]
        for path, width in zip(paths, [120,120,120,100,130]):
            Image.new("RGB",(width,80),"teal").save(path)
        f.source([{"text":"开场。"},{"file":paths[0]},
                  {"text":"一、现场交流","runs":[{"text":"一、现场交流","bold":True}]},
                  {"text":"现场记录。"},*[{"file":p} for p in paths[1:]],{"text":"图后正文。"}])
        return paths

    def render_phone(self, editor, items):
        """Render native columns with their actual CSS in the intercepted reader iframe."""
        editor.page.bring_to_front()
        editor.page.locator(".preview").click()
        editor.page.locator("iframe").scroll_into_view_if_needed()
        frame = editor.page.locator("iframe").element_handle().content_frame()
        frame.locator(".on-screen").evaluate("""async (root,items)=>{
          root.innerHTML='<style>body{margin:0;padding:0 16px}p{margin:0} img{display:block}</style>';
          const element=(parent,name,style)=>{
            const child=document.createElement(name);
            Object.assign(child.style,style);parent.append(child);return child;
          };
          function draw(parent,item) {
            const group=element(parent,'section',item._comp.style);
            if (item._comp.tplId==='paper-cp:layout/row1-r1c2' && !group.style.display)
              group.style.display='flex';
            if (item.img1) element(group,'img',item.img1.style).src=item.img1.src;
            else if (item.txt1) element(group,'div',item.txt1.style).innerHTML=item.txt1.text;
            else for(const col of [item.col1,item.col2,item.col3].filter(Boolean)) {
              const cell=element(group,'div',col.style);
              for(const child of col.items) draw(cell,child);
            }
          }
          items.forEach(i=>draw(root,i));
          await Promise.all([...root.querySelectorAll('img')].map(img=>img.decode()));
        }""", items)
        return frame

    def test_near_equal_grid_keeps_one_gutter_at_all_phone_widths(self):
        f = self.fast
        paths = self.nested_template()[1:]
        for path, width in zip(paths,[120,120,120,123]):
            Image.new("RGB",(width,80),"teal").save(path)
        self.images = {**self.images,**{p.stem:p.read_bytes() for p in paths}}
        f.source([{"file":p} for p in paths])
        plan = f.arrange(replace=(0,3),photo_tags=dict.fromkeys(range(1,5),"现场"))
        f.reuse({p:f"https://img.invalid/{p.name}" for p in paths})
        f.stage(**plan)
        f.compose(checked=True)
        box, = f.editor.state(snapshot=True)["items"]
        frame = self.render_phone(f.editor,[box])
        expected = phone_refs(bind_images(f.plan,f.assets),f.inventory)
        for width in (320,360,375,414):
            frame.frame_element().evaluate("(e,w)=>e.style.width=w+'px'",width)
            frame.wait_for_function("w=>innerWidth===w",arg=width)
            rects = frame.locator(".on-screen img").evaluate_all(
                "imgs=>imgs.map(i=>i.getBoundingClientRect().toJSON())")
            self.assertEqual(len(rects),4)
            self.assertAlmostEqual(rects[0]["right"],rects[2]["right"],delta=.1)
            self.assertAlmostEqual(rects[1]["left"],rects[3]["left"],delta=.1)
            self.assertAlmostEqual(rects[1]["left"]-rects[0]["right"],8,delta=.1)
            for a,b in ((0,1),(2,3)):
                self.assertLess(abs(rects[a]["height"]-rects[b]["height"]),3)
            row = phone_widths(f.editor,[],[width],expected=expected)[0]
            self.assertEqual(row["visual"]["pairRows"],2)
            self.assertFalse(row["check"],row)

    def test_nested_frame_and_two_column_title_compose_grid_and_reopen(self):
        f = self.fast
        paths = self.nested_template()
        before = f.editor.state(snapshot=True)
        plan = f.arrange(replace=(0,3),photo_tags={2:"主图", **dict.fromkeys(range(5,9),"交流")})
        self.assertEqual(plan["frames"],{2:(1,0,2)})
        self.assertEqual(plan["groups"],[(2,[1,2]),(1,[None,None,3]),(2,[4,(5,6),(7,8),9])])
        self.assertEqual(f.design["pairs"],[(5,6),(7,8)])
        self.assertTrue({1,2} <= set(f.design["check"]))
        self.assertEqual(f.editor.state(snapshot=True),before)
        urls = [f"https://img.invalid/shot-{i}.png" for i in range(5)]
        f.reuse(dict(zip(paths,urls)))
        f.stage(**plan)
        f.compose(checked=True)
        intro, title, box = f.editor.state(snapshot=True)["items"]
        self.assertEqual(box["col1"]["style"],before["items"][2]["col1"]["style"])
        self.assertNotIn("示例",json.dumps([intro,title,box],ensure_ascii=False))
        self.assertEqual(title["col1"]["items"][0]["col2"]["style"]["width"],"80%")
        self.assertIn("icon.png",json.dumps(title))
        _, first, second, end = box["col1"]["items"]
        self.assertIn("图后正文。",end["txt1"]["text"])
        images = [intro["col1"]["items"][1]]
        for row, left in ((first,50),(second,43.48)):
            for key, width in (("col1",left), ("col2",100-left)):
                column = row[key]
                self.assertAlmostEqual(float(column["style"]["width"][:-1]),width)
                self.assertNotIn("marginRight",column["style"])
                self.assertNotIn("backgroundImage",column["style"])
                photo, = column["items"]
                images.append(photo)
        self.assertEqual([p["img1"]["src"] for p in images],urls)
        self.assertTrue(all(p["img1"]["clipPosition"] is None for p in images))
        self.assertEqual(len({p["_comp"]["_$uuid"] for p in images}),5)
        audit = f.audit()
        self.assertFalse(audit["issues"])
        self.assertEqual((audit["paragraphs"],audit["pictures"],audit["bold"]),(4,5,1))
        f.rollback()
        self.assertEqual(f.editor.state(snapshot=True),before)
        f.compose(checked=True)
        f.insert_footer("追光者")
        f.metadata("活动回顾","摘要")
        self.assertTrue(f.save(checked=True)["identical"])
        self.assertFalse(f.audit(reopened=True)["issues"])
        self.images = {**self.images,**{p.stem:p.read_bytes() for p in paths}}
        reader = f.session.check
        verified = reader.state(snapshot=True)["items"][2]
        frame = self.render_phone(reader,[verified])
        expected = [r for r in phone_refs(bind_images(f.plan,f.assets),f.inventory) if r["group"]==2]
        widths = [320,360,375,414]
        checks = phone_widths(reader, [], widths, expected=expected)
        self.assertEqual([row["width"] for row in checks], widths)
        for row in checks:
            self.assertEqual(row["visual"]["pairRows"], 2)
            self.assertEqual(row["visual"]["matched"], 6)
            self.assertFalse(row["check"], row)
        for css, issue in [("flex-direction:column","PAIR_WRAP"),("flex-direction:row-reverse","PAIR_ORDER"),
                           ("column-gap:24px","PAIR_GAP"),("transform:translateY(-35px)","PAIR_ROWS"),
                           ("align-items:flex-start","PAIR_HEIGHT")]:
            with self.subTest(css=css):
                frame.locator("section[style*='display: flex']").last.evaluate("""(row,css)=>{
                  row.style.cssText+=';'+css;
                  if(css.startsWith('align-items')) row.querySelector('img').style.height='40px';
                }""",css)
                result = phone_widths(reader, [], [320], expected=expected, evidence=f.cache)[0]
                note = next(n for n in result["visual"]["notes"] if n["code"]==issue)
                self.assertEqual(note["group"],2)
                self.assertIn(note["part"],[3,4])
                self.assertTrue((f.cache / note["shot"]).is_file())
                frame.locator("section[style*='display: flex']").last.evaluate("""row=>{
                  for (const key of ['transform','columnGap','alignItems']) row.style[key]='';
                  row.style.flexDirection='row';row.querySelector('img').style.height='auto';
                }""")

    def test_nested_rejects_ambiguous_or_interactive_photos_and_mixed_titles(self):
        f = self.fast
        self.nested_template()
        for change in ("item.col1.items.push(text('别的内容'))", "item.col1.link='https://example.invalid'",
                       "item._comp.$$tnEditingAttr={locked:true}", "leaf.img1.href='https://example.invalid'",
                       "item._comp.tplId='paper-cp:layout/free-canvas'"):
            with self.subTest(change=change):
                f.editor.run("""items.splice(0,items.length,...JSON.parse(localStorage.items));
                  const item=items[2].col1.items[0],leaf=item.col1.items[0].col1.items[0];""" + change + "; render()")
                f.scan()
                with self.assertRaises(ValueError):
                    f.arrange(replace=(0,3))
        for change in ("row.col1.items.push(text('额外文字'))", "row.col2.style.width='30%'",
                       "row.col1.items[0].col1.items[0].img1.href='https://example.invalid/'",
                       "row.col2.items[0]._comp.$$tnEditingAttr={hidden:true}"):
            with self.subTest(change=change):
                f.editor.run("""items.splice(0,items.length,...JSON.parse(localStorage.items));
                  const row=items[1].col1.items[0];""" + change + ";render()")
                f.scan()
                with self.assertRaisesRegex(ValueError,"NO_HEADING"):
                    f.arrange(replace=(0,3))
        self.assertFalse(f.composed)
        self.assertIsNone(f.controls.uploading)

    def test_ambiguous_rows_require_a_verified_manual_choice(self):
        f = self.fast
        self.nested_template()
        f.editor.run("items[2].col1.items[4].col2.constraint={different:true};render()")
        f.scan()
        opts = dict(replace=(0,3))
        self.assertEqual(f.arrange(**opts)["frames"],{2:(1,0)})
        self.assertEqual(f.design["unpaired"],[(5,6),(7,8)])
        f.editor.run("""items[2].col1.items.splice(2);
          items[0]=XiumiBatch.cloneGroup(items[1]);render()""")
        f.scan()
        self.assertNotIn("pair_sources",f.arrange(**opts))
        chosen = f.propose(body=2,heading=1,frame=(1,0),pair_source=0,pairs="auto",**opts)
        self.assertEqual(chosen["pair_sources"],{2:0})
        self.assertEqual(chosen["groups"][-1],(2,[4,(5,6),(7,8),9]))
        self.assertFalse(f.composed)

    def text_frame_with_separate_photo(self):
        f = self.fast
        paths = self.nested_template()
        f.editor.run("""const box=items[2].col1.items;
          const single=box[0].col1.items[0].col1.items[0];
          single.img1.clipPosition=null;single.img1.style={width:'100%',height:'auto'};
          items[2].col1.items=[box[1]];items[0]=single;render()""")
        f.scan()
        return paths

    def test_text_frame_borrows_one_confirmed_native_image_and_grid(self):
        f = self.fast
        paths = self.text_frame_with_separate_photo()
        f.source(f.parts, genre="喜报")
        tags = {2:"主图",**dict.fromkeys(range(5,9),"展示")}
        before = f.editor.state(snapshot=True)
        opts = dict(replace=(0,3),photo_tags=tags)
        p = f.arrange(**opts)
        self.assertEqual((p["frames"],p["image_sources"],p["pair_sources"]),({2:(0,)},{2:0},{2:1}))
        self.assertFalse(f.design["unused"])
        self.assertEqual(p["groups"],[(2,[1,2]),(1,[None,None,3]),(2,[4,(5,6),(7,8),9])])
        self.assertEqual(f.editor.state(snapshot=True),before)
        with self.assertRaises(ValueError):
            f.arrange(replace=(1,2),photo_tags=tags)
        for patch_plan in ({"replace":(1,2)},{"image_sources":{2:2}},{"image_sources":{2:1}},
                           {"image_sources":{2:True}},{"image_sources":{2:7}}):
            with self.assertRaisesRegex(ValueError,"IMAGE_SOURCE"):
                f.stage(**{**p, **patch_plan},upload=True)
        self.assertIsNone(f.controls.uploading)
        f.reuse({p:f"https://img.invalid/{p.name}" for p in paths})
        result = f.prepare_article(**opts)
        self.assertEqual(result["design"]["image_source"],0)
        self.assertEqual(result["next"],"plan")
        bound = bind_images(f.plan,f.assets)
        bound["blocks"][0]["imageSource"]=1
        with self.assertRaisesRegex(RuntimeError,"IMAGE_SOURCE"):
            f.editor.plan("compose",bound)
        self.assertEqual(f.editor.state(snapshot=True),before)
        f.compose(checked=True)
        self.assertFalse(f.audit()["issues"])
        intro, title, box = f.editor.state(snapshot=True)["items"]
        self.assertEqual(box["col1"]["style"], before["items"][2]["col1"]["style"])
        self.assertNotIn("sample.png",json.dumps([intro,box]))
        pics = [intro["col1"]["items"][1]]
        for row in box["col1"]["items"][1:3]:
            pics.extend(row[col]["items"][0] for col in ("col1","col2"))
        self.assertEqual([im["img1"]["src"] for im in pics],[f.assets[str(p)] for p in paths])
        self.assertEqual(len({im["_comp"]["_$uuid"] for im in pics}),5)
        f.rollback()
        self.assertEqual(f.editor.state(snapshot=True),before)

    def test_text_frame_rejects_duplicate_or_interactive_donors_before_upload(self):
        f = self.fast
        self.text_frame_with_separate_photo()
        f.source([{"text":"原稿正文。"},{"file":self.photos[0]}],genre="喜报")
        for edit in ("items.push(XiumiBatch.cloneGroup(items[0]))",
                     "items[0]._comp.$$tnEditingAttr={locked:true}",
                     "items[0]._comp.action='open'", "items[0].img1.link='https://img.invalid/'",
                     "items[0].img1.clipPosition={x:4}", "items[0].img1.style.height='23px'"):
            with self.subTest(edit=edit):
                f.editor.run("window.original??=JSON.stringify(items);items.splice(0,items.length,...JSON.parse(window.original));"+edit+";render()")
                f.scan()
                result = f.prepare_article(replace=(0,len(f.inventory["groups"])),upload=True)
                self.assertEqual(result["next"],"components")
                self.assertIsNone(f.controls.uploading)
                self.assertFalse(f.composed)

    def test_pair_template_may_only_be_borrowed_within_confirmed_range(self):
        f = self.fast
        paths = self.nested_template()
        f.editor.run("""items[2].col1.items.splice(2);render()""")
        f.scan()
        f.source([{"text":"现场记录。"},*[{"file":p} for p in paths[1:]],
                  {"text":"图1 现场","captionSource":"word_style"},{"text":"图后。"}])
        opts = {"shared_captions":{6:[2,3,4,5]}}
        limited = f.arrange(replace=(2,1), **opts)
        self.assertEqual(f.design["unpaired"],[(2,3),(4,5)])
        self.assertNotIn("pair_sources",limited)
        plan = f.arrange(replace=(1,2),**opts)
        self.assertEqual(plan["groups"],[(2,[1,(2,3),(4,5),6,7])])
        self.assertEqual(plan["pair_sources"],{2:1})
        self.assertEqual(f.design["unused"],[])
        before = f.editor.state(snapshot=True)
        for invalid in (dict(plan,replace=(2,1)),dict(plan,pair_sources={2:2}),
                        dict(plan,pair_sources={2:0},replace=(0,3))):
            with self.assertRaisesRegex(ValueError,"PAIR_SOURCE"):
                f.stage(**invalid,upload=True)
        self.assertIsNone(f.controls.uploading)
        self.assertEqual(f.editor.state(snapshot=True),before)
        f.reuse({p:f"https://img.invalid/{p.name}" for p in paths[1:]})
        f.stage(**plan)
        f.compose(checked=True)
        report = f.audit()
        self.assertEqual(report["pictures"],4)
        self.assertFalse(report["issues"])
        after = f.editor.state(snapshot=True)["items"]
        self.assertEqual(after[0],before["items"][0])
        self.assertNotIn("icon.png",json.dumps(after))
        self.assertNotIn("示例",json.dumps(after,ensure_ascii=False))
        body,row1,row2,caption,end = after[1]["col1"]["items"]
        self.assertEqual(caption["_comp"]["style"]["marginTop"],"4px")
        self.assertIn("图1 现场",caption["txt1"]["text"])
        self.assertEqual(end["_comp"]["style"]["marginTop"],"16px")

    def test_native_pairs_order_and_heading(self):
        f = self.fast
        f.context.add_init_script("""if(location.hostname==='xiumi.us' && !localStorage.items){
          const group=(name,props)=>({_comp:{tplId:'paper-cp:'+name,_$uuid:crypto.randomUUID()},...props});
          const text=()=>group('header/1-txt-normal',{txt1:{text:'<p>示例</p>'}});
          const pic=()=>group('image/img-autowidth',{img1:{src:'https://img.invalid/sample.png',
              clipPosition:{x:100},style:{height:'33px'}}});
          const wrap=item=>group('layout/wrapper-flex',{col1:{items:[item]}});
          const pair=group('layout/row1-r1c2',{col1:{items:[pic(),pic()]},col2:{items:[pic()]}});
          const title=wrap(group('layout/row1-r1c3',{col1:{items:[wrap(pic())]},
              col2:{items:[text()]},col3:{items:[wrap(pic())]}}));
          const box=group('layout/row1-r1c1',{col1:{style:{border:'solid'},items:[pic(),pair,text()]}});
          localStorage.items=JSON.stringify([title,box]);
        }""")
        heading, frame = f.open(DRAFT)["components"]
        self.assertTrue(heading["headingCandidate"])
        self.assertEqual(frame["frameCandidates"], {"text":[2],"image":[0],"pair":[1]})
        wide = "01 走进实验室一起探索光学和电子信息的世界"
        f.source([{"text":wide,"runs":[{"text":wide,"bold":True}]},{"text":"正文。"}])
        p = f.arrange(replace=(0,2))
        self.assertTrue(f.design["story"]["wideHeading"])
        f.stage(**p)
        f.compose(checked=True)
        row = f.editor.state(snapshot=True)["items"][0]["col1"]["items"][0]
        self.assertEqual([row[k]["style"]["width"] for k in ("col1","col2","col3")],["4%","92%","4%"])
        self.assertFalse(f.audit()["issues"])
        f.rollback()
        f.source([{"text":"小标题"},{"text":"正文"}, *[{"file":p} for p in self.photos],
                  {"text":"合影"},{"text":"图后正文"}])
        self.assertEqual(f.arrange(replace=(0,2), outline=dict(f.outline, headings=[1]),
                                   split=False)["frames"], {1:(2,0)})
        def stage(pair, indices):
            return f.stage([(0,[None,1,None]),(1,[2,pair,5,6])],(0,2),
                           frames={1:indices}, fit_headings={0:"100%"}, headings=[1],
                           captions=[5], line_height="2", upload=True)
        original = f.editor.state()
        for refs, indices in [((3,4),(2,1,0)), ((4,3),(2,0,1)), ((3,3),(2,0,1)),
                              ((2,4),(2,0,1)), ((3,4),(2,0))]:
            with self.assertRaises(ValueError):
                stage(refs, indices)
        self.assertIsNone(f.controls.uploading)
        self.assertEqual(f.editor.state(),original)
        self.assertEqual(stage((3,4),(2,0,1))["unbound"],2)
        self.assertEqual(f.collect(verified_batch=True)["matched"], 2)
        f.compose(checked=True)
        title, box = f.editor.state(snapshot=True)["items"]
        self.assertEqual(title["col1"]["items"][0]["col2"]["style"]["width"],"84%")
        self.assertEqual(box["col1"]["style"]["border"], "solid")
        self.assertNotIn("示例",json.dumps(box,ensure_ascii=False))
        body, pair, caption, end = box["col1"]["items"]
        for col, size in [("col1","123"), ("col2","124")]:
            pic, = pair[col]["items"]
            self.assertIn(size,pic["img1"]["src"])
            self.assertIsNone(pic["img1"]["clipPosition"])
        self.assertIn("0.9em",caption["txt1"]["text"])
        self.assertIn("2em",end["txt1"]["text"])
        f.editor.run("el('#layer').style.transform='scale(1.7)'")
        report = f.audit()
        self.assertEqual(report["pictures"],2)
        self.assertFalse(report["issues"])
        self.assertLess(report["headings"][0]["width"],60)
        f.editor.run("""const b=el('#layer').lastElementChild;
          b.querySelector('img').src='https://img.invalid/wrong.png';
          b.querySelector('p').innerHTML='<strong>正文</strong>';
          b.querySelector('p').style.textIndent='0px';
          b.querySelector('p').parentElement.contentEditable='false';
          el('#layer p').style.letterSpacing='120px'""")
        report = f.audit()
        self.assertEqual({x["code"] for x in report["issues"]},
                         {"IMAGE_SOURCE","BOLD_OR_LINK","INDENT","TEXT_EDIT"})
        self.assertTrue(report["headings"][0]["wrapRisk"])
        self.assertIsNone(f.editor.run("return localStorage.clicks"))

    def test_footer_click_only_tolerates_selection_state(self):
        f = self.fast
        f.open(DRAFT)
        f.editor.plan("footerStart")
        f.editor.run("items.push(footer);render()")
        self.assertEqual(f.editor.plan("footerAdded"),2)
        f.editor.run("items[2]._comp.$$tnEditingAttr={selected:true}")
        self.assertEqual(f.editor.plan("footerCheck"),3)
        f.editor.run("items[2]._comp.$$tnEditingAttr.selected=false;items.push(photo(url('official')));render()")
        self.assertEqual(f.editor.plan("footerAdded"),3)
        f.editor.run("items[2]._comp.$$tnEditingAttr.locked=true")
        with self.assertRaisesRegex(RuntimeError,"STALE_DRAFT"):
            f.editor.plan("footerCheck")
        f.editor.run("delete items[2]._comp.$$tnEditingAttr.locked;items[1].txt1.text='其他正文'")
        with self.assertRaisesRegex(RuntimeError,"STALE_DRAFT"):
            f.editor.plan("footerCheck")

    def test_smart_split_survives_audit_and_reopen(self):
        f = self.fast
        f.open(DRAFT)
        left, right = "光" * 86 + "。", "随后" + "电" * 80 + "。"
        f.source([{"text": left + right, "runs": [
            {"text": left[:-3]}, {"text": left[-3:] + right[:2], "bold": True}, {"text": right[2:]}]}])
        p = f.propose(body=1, replace=(0, 2))
        self.assertEqual(p["splits"], {1: [len(left)]})
        f.stage(**p)
        f.compose(checked=True)
        self.assertEqual(f.page.locator("#layer p").all_text_contents(), [left, right])
        self.assertEqual(f.page.locator("#layer strong").all_text_contents(), [left[-3:], right[:2]])
        self.assertFalse(f.audit()["issues"])
        f.insert_footer("官微")
        f.metadata("标题", "摘要")
        self.assertTrue(f.save(checked=True)["identical"])
        self.assertFalse(f.audit(reopened=True)["issues"])
        self.assertEqual(f.editor.run("return localStorage.clicks"), "1")

    def mcp_fixture(self):
        from test_xiumi_mcp import ORIGINAL, saved
        f = self.fast
        f.context.add_init_script("""if (location.hostname==='xiumi.us') {
          if (!localStorage.items) localStorage.items=JSON.stringify([
            {_comp:{_$uuid:'first'},txt1:{text:'<p>""" + ORIGINAL + """</p>'}},
            {_comp:{_$uuid:'end'},txt1:{text:'<p>终审：</p>'}},
            {_comp:{_$uuid:'card'},img1:{src:'https://img.invalid/official.png'}}]);
          if(location.hash==='#/studio/papers') addEventListener('DOMContentLoaded',()=>{
            document.body.insertAdjacentHTML('afterbegin','<div class="user-info-toggle">'+
              '<span class="nickname" ng-bind="status.auth.userInfo.nickname">测试学院</span></div>');
          });
        }""")
        f.open(DRAFT)
        api = Mock(account="测试学院")
        api.read.return_value = saved()
        return f, api

    def test_mcp_preflight_guard_recovery_and_receipt(self):
        from test_xiumi_mcp import CHANGED, DRY, ORIGINAL, saved
        f, api = self.mcp_fixture()
        start = f.editor.state()
        report = f.mcp_check(api)
        self.assertEqual((report["matched"],report["native_extra"],report["footer"]), (1,2,2))
        self.assertEqual(report["simple"], ["body_1"])
        with self.assertRaisesRegex(RuntimeError, "MCP_BASELINE"):
            f.mcp_check(api, reopened=True)
        request = f.mcp_preflight(api, {"body_1":CHANGED})
        self.assertIs(request["dry_run"], True)
        with self.assertRaisesRegex(RuntimeError, "MCP_REVIEW"):
            f.mcp_submission(api, DRY, checked=False)
        marker = f.cache/"mcp-pending.json"
        self.assertFalse(marker.exists())
        api.read.return_value = saved(stamp="v2")
        with self.assertRaisesRegex(RuntimeError, "MCP_STALE"):
            f.mcp_submission(api, DRY, checked=True)
        self.assertFalse(marker.exists())
        api.read.return_value = saved()
        request = f.mcp_preflight(api, {"body_1":CHANGED})
        update = f.mcp_submission(api, DRY, checked=True)
        self.assertIs(update["dry_run"], False)
        self.assertEqual(update["material"], request["material"])
        self.assertEqual(f.editor.state(), start)
        self.assertTrue(marker.exists())
        self.assertIsNone(f.session.baseline)
        with self.assertRaisesRegex(RuntimeError, "MCP_REVIEW"):
            f.mcp_submission(api, DRY, checked=True)
        with self.assertRaisesRegex(RuntimeError, "MCP_BASELINE"):
            f.mcp_preflight(api, {"body_1":CHANGED})
        with self.assertRaisesRegex(RuntimeError, "MCP_PENDING"):
            FastLayout(f.context, f.log).labels()
        self.assertFalse(f.mcp_verify(api)["verified"])
        # Simulate an external server commit. Only the independently reloaded page sees it.
        f.editor.run("""const rows=JSON.parse(localStorage.items);
          rows[0].txt1.text='<p>""" + CHANGED + """</p>';localStorage.items=JSON.stringify(rows);""")
        self.assertEqual(f.editor.state(),start)
        api.read.return_value = saved(CHANGED,"v2")
        restarted = FastLayout(f.context, f.log)
        self.assertIn("resume", restarted.open(DRAFT))
        self.assertFalse(restarted.mcp_verify(api, ["body_2"])["verified"])
        self.assertTrue(marker.exists())
        self.assertFalse(restarted.mcp_verify(api)["verified"])
        with self.assertRaisesRegex(RuntimeError,"MCP_PENDING"):
            restarted.mcp_unsent(api, confirmed=True)
        result = restarted.mcp_verify(api, ["body_1"])
        self.assertTrue(result["verified"],result)
        self.assertTrue(result["receipt"])
        self.assertFalse(marker.exists())
        with self.assertRaisesRegex(RuntimeError,"MCP_NO_RECORD"):
            restarted.mcp_verify(api)
        self.assertIsNone(f.editor.run("return localStorage.clicks"))
        for sensitive in (ORIGINAL, CHANGED, "img.invalid", "测试学院"):
            self.assertNotIn(sensitive, f.log.read_text(encoding="utf-8"))

    def test_abandoned_payload_requires_explicit_unsent_and_unchanged_server(self):
        from test_xiumi_mcp import CHANGED, DRY, saved
        f, api = self.mcp_fixture()
        f.mcp_preflight(api, {"body_1":CHANGED})
        f.mcp_submission(api, DRY, checked=True)
        with self.assertRaisesRegex(RuntimeError,"MCP_PENDING"):
            f.mcp_unsent(api, confirmed=False)
        api.read.return_value = saved(stamp="v2")
        with self.assertRaisesRegex(RuntimeError,"MCP_STALE"):
            f.mcp_unsent(api, confirmed=True)
        self.assertTrue((f.cache/"mcp-pending.json").exists())
        api.read.return_value = saved()
        self.assertFalse(f.mcp_unsent(api, confirmed=True)["submitted"])
        self.assertFalse((f.cache/"mcp-pending.json").exists())
        self.assertIsNone(f.session.baseline)
        self.assertIsNone(f.editor.run("return localStorage.clicks"))

    def test_receipt_survives_reload_error_and_rejects_unsent(self):
        from test_xiumi_mcp import CHANGED, DRY, saved
        f, api = self.mcp_fixture()
        f.mcp_preflight(api, {"body_1":CHANGED})
        f.mcp_submission(api, DRY, checked=True)
        with patch.object(f.session.check, "navigate", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                f.mcp_verify(api, ["body_1"])
        with self.assertRaisesRegex(RuntimeError, "MCP_PENDING"):
            f.mcp_unsent(api, confirmed=True)
        f.editor.run("""const rows=JSON.parse(localStorage.items);
          rows[0].txt1.text='<p>""" + CHANGED + """</p>';localStorage.items=JSON.stringify(rows);""")
        api.read.return_value = saved(CHANGED,"v2")
        restarted = FastLayout(f.context, f.log)
        restarted.open(DRAFT)
        result = restarted.mcp_verify(api)
        self.assertTrue(result["receipt"] and result["verified"], result)
        self.assertIsNone(f.editor.run("return localStorage.clicks"))

    def test_mcp_detects_style_link_and_card_drift(self):
        from test_xiumi_mcp import CHANGED, DRY
        import xiumi_mcp as mcp
        f, api = self.mcp_fixture()
        f.mcp_preflight(api, {"body_1": CHANGED})
        f.editor.run("""const rows=JSON.parse(localStorage.items);
          rows.at(-1).img1.src='https://img.invalid/chaser.png';localStorage.items=JSON.stringify(rows);""")
        with self.assertRaisesRegex(RuntimeError,"MCP_STALE"):
            f.mcp_submission(api, DRY, checked=True)
        self.assertFalse((f.cache/"mcp-pending.json").exists())
        before = mcp.native(f.editor)
        f.editor.run("items[0].txt1.text=items[0].txt1.text.replace('<p>','<p style=\"color:red\">')")
        style = mcp.native(f.editor)
        self.assertEqual(style["slots"],before["slots"])
        self.assertNotEqual(style["structure"],before["structure"])
        f.editor.run("items[0]._comp.link={url:'https://example.org'}")
        self.assertFalse(mcp.native(f.editor)["slots"][0]["plain"])
        f.editor.run("items[0].txt1.text='<p><b>加粗</b>范围</p>'")
        strong = mcp.native(f.editor)
        self.assertTrue(strong["slots"][0]["bold"])
        f.editor.run("items[0].txt1.text='<p><b>加粗范</b>围</p>'")
        moved = mcp.native(f.editor)
        self.assertEqual(moved["slots"],strong["slots"])
        self.assertNotEqual(moved["structure"],strong["structure"])
        with self.assertRaisesRegex(RuntimeError, "MCP_STALE"):
            f.mcp_check(api)
        with self.assertRaisesRegex(RuntimeError, "EDGE_ACCOUNT"):
            mcp.verify_edge(f.context, "其他学院")

    def test_saved_board_checks_identity_and_closes_readonly_tab(self):
        from test_xiumi_mcp import DETAIL, saved
        import xiumi_mcp as mcp
        f = self.fast
        api = Mock(account="测试学院")
        api.read.return_value = saved()
        api._read.return_value = DETAIL
        with self.assertRaisesRegex(ValueError,"MCP_LABELS"):
            mcp.inspect_saved(api, f.context, 123, f.cache, headings=["no_such_slot"])
        with self.assertRaisesRegex(RuntimeError,"MCP_PREVIEW_IDENTITY"):
            mcp.inspect_saved(api, f.context, 123, f.cache)
        self.assertFalse(f.context.pages)
        f.context.add_init_script("""addEventListener('DOMContentLoaded',()=>{
          document.querySelector('.tn-board-body')?.insertAdjacentHTML('beforebegin',
            '<div class="tn-board-head">初稿</div>');
          const e=document.querySelector('.tn-show-cube');if(e)e.innerHTML='<p>已保存预览</p>';
        })""")
        result = mcp.inspect_saved(api, f.context, 123, f.cache, widths=[320,375])
        self.assertEqual([r["width"] for r in result["widths"]], [320,375])
        self.assertTrue(result["shots"][0].is_file())
        self.assertNotIn("初稿", (result["path"]/"widths.json").read_text(encoding="utf8"))
        self.assertFalse(f.context.pages)
        api.read.side_effect = [saved(), saved(stamp="v2")]
        with self.assertRaisesRegex(RuntimeError, "MCP_STALE"):
            mcp.inspect_saved(api,f.context,123,f.cache,full=False)
        self.assertFalse(f.context.pages)

    def test_static_reader_checks_final_layout_and_retries_equal_height_updates(self):
        from xiumi_reader import capture_phone, scroll_reader, settled_layout
        f = self.fast
        f.open(DRAFT)
        f.page.locator(".preview").click()
        frame = f.page.locator("iframe").element_handle().content_frame()
        cube = frame.locator(".on-screen")
        cube.evaluate("""e=>{
          e.innerHTML='<p>初始</p>';
          e.style.cssText='height:700px;width:480px;background:teal';
          scrollTo(25,45);
        }""")
        # A hidden reader must be activated before rAF or image readiness waits.
        f.session.check.page.bring_to_front()
        with patch("xiumi_reader.settled_layout",wraps=settled_layout) as settle:
            expected = f.editor.preview_shots(f.cache)
            self.assertEqual(settle.call_count,1)
        self.assertFalse(frame.evaluate("document.hidden"))
        self.assertEqual(frame.evaluate("[scrollX,scrollY]"),[25,45])
        seen = []
        def replace(editor, host, path):
            capture_phone(editor, host, path)
            seen.append(path)
            if len(seen)==1:
                cube.evaluate("e=>{e.style.background='navy'; e.firstChild.textContent='定稿'}")
        with patch("xiumi_reader.capture_phone",side_effect=replace):
            paths = f.editor.preview_shots(f.cache)
        self.assertEqual(paths,expected)
        self.assertEqual(seen,[paths[0],*paths])
        with Image.open(paths[0]) as first:
            self.assertEqual(first.convert("RGB").getpixel((150,200)),(0,0,128))
        self.assertEqual(frame.evaluate("[scrollX,scrollY]"),[25,45])
        cube.locator("p").evaluate("e=>e.setAttribute('data-src','loading')")
        frame.evaluate("scrollTo(0,0)")
        with patch("xiumi_reader.settled_layout",wraps=settled_layout) as settle, \
                patch("xiumi_reader.scroll_reader",wraps=scroll_reader) as scroll:
            self.assertEqual(f.editor.preview_shots(f.cache),expected)
            self.assertEqual(settle.call_count,2)
            self.assertEqual(scroll.call_count,len(expected)-1)
            self.assertEqual(frame.evaluate("[scrollX,scrollY]"),[0,0])

    def test_reader_discards_images_taken_before_a_late_reflow(self):
        from xiumi_reader import capture_phone
        f = self.fast
        f.open(DRAFT)
        f.page.locator(".preview").click()
        frame = f.page.locator("iframe").element_handle().content_frame()
        frame.locator(".on-screen").wait_for()
        frame.locator(".on-screen").evaluate("""e=>{
          e.innerHTML='<p>首屏</p><div class="tn-group-usage-horizontal" style="height:20px"></div>';
          scrollTo(0,30);
        }""")
        seen = []
        def capture(editor, host, path):
            capture_phone(editor, host, path)
            seen.append((path.name, frame.evaluate("document.scrollingElement.scrollHeight")))
            if len(seen)==1:
                frame.locator(".tn-group-usage-horizontal").evaluate("""panel=>{
                  panel.style.height='740px';panel.style.background='rgb(0, 128, 128)';
                  panel.innerHTML='<img src="https://img.invalid/raw.png">';
                }""")
        with patch("xiumi_reader.capture_phone",side_effect=capture):
            paths = f.editor.preview_shots(f.cache)
        self.assertEqual(sum(name=="phone-000.png" for name,total in seen),2)
        self.assertGreater(len(paths),2)
        self.assertEqual(len(seen),1+len(paths))
        self.assertGreater(seen[-1][1],seen[0][1])
        self.assertEqual([name for name,total in seen[-len(paths):]], [p.name for p in paths])
        self.assertEqual(len({total for name,total in seen[-len(paths):]}),1)
        with Image.open(paths[0]) as first:
            self.assertEqual(first.convert("RGB").getpixel((170,200)),(0,128,128))
        self.assertEqual(frame.evaluate("scrollY"),30)

    def test_phone_styled_heading_collision_and_horizontal_album(self):
        f = self.fast
        f.open(DRAFT)
        f.page.locator(".preview").click()
        frame = f.page.locator("iframe").element_handle().content_frame()
        frame.locator(".on-screen").wait_for()
        frame.locator(".on-screen").evaluate("""e=>{
          e.innerHTML='<style>body,p{margin:0}p{font:24px/12px monospace;word-break:break-all}'+
            'img{width:180px;height:120px;flex:none}section{display:flex;align-items:center}</style>'+
            '<section><p style="width:60px">01</p><p style="font-weight:700;width:10.2ch"><strong><span>ABCDEFGHIJK</span></strong></p></section>'+
            '<p style="line-height:36px"><strong><span>ABC</span></strong>DEFGHIJK</p>'+
            '<div style="width:220px;margin:20px;overflow:hidden">'+
            '<section class="tn-group-usage-horizontal" style="width:180px;overflow-x:auto">'+
            '<img src="https://img.invalid/raw.png">'.repeat(4)+'</section></div>';
          document.querySelector('.tn-group-usage-horizontal').scrollLeft=180;
        }""")
        frame.wait_for_function("[...document.images].every(img=>img.naturalWidth)")
        coords = "[innerWidth,scrollY,document.querySelector('.tn-group-usage-horizontal').scrollLeft]"
        initial = frame.evaluate(coords)
        report = phone_widths(f.editor,["ABCDEFGHIJK","ABCDEFGHIJK"],[320],evidence=f.cache)[0]
        self.assertEqual(report["lines"],[2,1])
        self.assertEqual(report["visual"]["albums"],1)
        codes = [r["code"] for r in report["visual"]["notes"]]
        self.assertEqual(codes.count("LINE_COLLISION"),1)
        self.assertIn("HEADING_ORPHAN",codes)
        self.assertFalse(set(codes)&{"PHOTO_CLIP","OUTSIDE","OVERLAP"},codes)
        frame.locator("section strong span").evaluate("node=>node.textContent+='L'")
        wrapped = phone_widths(f.editor, ["ABCDEFGHIJKL"], [320])[0]
        self.assertEqual(wrapped["lines"], [2])
        self.assertEqual([n["code"] for n in wrapped["visual"]["notes"]], ["LINE_COLLISION","HEADING_WRAP"])
        row, = capture_albums(f.editor, f.cache)
        self.assertTrue(row["last"])
        self.assertEqual((row["total"], row["missed"], row["clipped"]), (4,[],[]))
        self.assertTrue((f.cache/row["shot"]).is_file())
        self.assertEqual(initial,frame.evaluate(coords))
        frame.locator("img").last.evaluate("img=>img.style.height='56px'")
        self.assertEqual(capture_albums(f.editor, f.cache)[0]["clipped"], [4])
        self.assertEqual(initial,frame.evaluate(coords))

    def test_phone_visual_flags_and_clean_layout(self):
        f = self.fast
        f.open(DRAFT)
        f.page.locator(".preview").click()
        frame = f.page.locator("iframe").element_handle().content_frame()
        frame.locator(".on-screen").wait_for()
        frame.locator(".on-screen").evaluate("""e => {
          e.innerHTML = '<style>body,p{margin:0}img{display:block;width:150px;height:100px}</style>' +
            '<p style="margin-top:330px">' + '学院'.repeat(16) + '</p>' +
            '<img src="https://img.invalid/raw.png"><p style="margin-top:18px">现场</p>' +
            '<p style="margin-top:70px">正文</p>';
        }""")
        report = phone_widths(f.editor, [], [375], ["现场"])[0]
        codes = {r["code"] for r in report["visual"]["notes"]}
        self.assertTrue({"LATE_START", "CAPTION_GAP", "LARGE_GAP", "TIGHT_IMAGE", "CAPTION_SIZE"} <= codes, codes)
        self.assertTrue(report["check"])
        frame.evaluate("""document.querySelectorAll('p').forEach((p,i) =>
          p.style.cssText = i === 1 ? 'margin:6px 0;font-size:13px' : 'margin:10px 0')""")
        report = phone_widths(f.editor, [], [375], ["现场"])[0]
        self.assertFalse(report["check"], report)
        self.assertEqual(report["visual"]["count"], 4)

    def test_active_reader_focus_orphans_crop_and_frame(self):
        f = self.fast
        f.open(DRAFT)
        f.page.locator(".preview").click()
        frame = f.page.locator("iframe").element_handle().content_frame()
        frame.locator(".on-screen").wait_for()
        frame.locator(".on-screen").evaluate("""e=>{
          e.className='tn-show-cube tn-in-cell-state-active';
          e.parentElement.classList.add('ready');
          e.innerHTML='<style>body,p{margin:0}body{background:#fff}p{font:16px/24px monospace;word-break:break-all}</style>'+
            '<div style="border:1px solid red;margin:6px"><p style="width:10.1ch">ABCDEFGHIJK</p>'+
            '<p style="width:10.1ch">123456789012345678901</p>'+
            '<img style="display:block;width:200px;height:80px;object-fit:cover" src="https://img.invalid/raw.png"></div>'+
            '<p style="margin-top:90px;color:#eee;font-size:17px">图片说明</p>';
          const h=document.createElement('div');h.className='tn-board-head';h.innerText='稿件标题';
          h.style.height='140px';e.parentElement.before(h);scrollTo(0,14);
        }""")
        def ref(part,role,**data):
            return dict(group=5,part=part,role=role,framed=True,**data)
        refs=[ref(0,"heading",text="ABCDEFGHIJK"),ref(1,"body",text="123456789012345678901"),
              ref(2,"image",url="https://img.invalid/raw.png"),ref(3,"caption",text="图片说明")]
        initial = frame.evaluate("[innerWidth,scrollY]")
        reports=phone_widths(f.editor,["ABCDEFGHIJK"],[320,375],["图片说明"],expected=refs,evidence=f.cache)
        codes={n["code"]:n for n in reports[0]["visual"]["notes"]}
        self.assertTrue({"HEADING_ORPHAN","BODY_ORPHAN","CAPTION_SIZE","CAPTION_CONTRAST",
                         "FRAME_BREAK","PHOTO_CROP","SIDE_MARGIN"} <= codes.keys(), codes)
        self.assertNotIn("LATE_START",codes)
        self.assertEqual(codes["CAPTION_SIZE"]["part"],3)
        self.assertEqual(codes["PHOTO_CROP"]["group"],5)
        self.assertTrue((f.cache/codes["HEADING_ORPHAN"]["shot"]).exists())
        self.assertLessEqual(len(list(f.cache.glob("focus-*"))),2)
        self.assertNotIn("ABCDEFGHIJK",str(reports))
        self.assertEqual(frame.evaluate("[innerWidth,scrollY]"),initial)
        frame.evaluate("""()=>{
          const img=document.querySelector('img');img.style.objectFit="fill";
          img.parentElement.append(document.querySelector('p:last-child'));
        }""")
        report=phone_widths(f.editor,[],[320],expected=refs)[0]
        codes=[n["code"] for n in report["visual"]["notes"]]
        self.assertIn("PHOTO_STRETCH",codes)
        self.assertNotIn("FRAME_BREAK",codes)

    def test_caption_orphan_respects_manual_breaks_and_balances_on_mobile(self):
        f=self.fast
        f.open(DRAFT)
        f.page.locator(".preview").click()
        frame=f.page.locator("iframe").element_handle().content_frame()
        caption="同学们在现场交流学习心得"
        frame.locator(".on-screen").evaluate("""(e,text)=>{
          e.innerHTML='<p style="font:16px/24px Microsoft YaHei;width:11.1em"></p>';
          e.firstChild.textContent=text;
        }""",caption)
        refs=[dict(group=2,part=3,role="caption",text=caption)]
        def orphan():
            return [[n["part"] for n in row["visual"]["notes"] if n["code"]=="CAPTION_ORPHAN"]
                    for row in phone_widths(f.editor,[],[320,375],expected=refs)]
        self.assertEqual(orphan(),[[3],[3]])
        frame.locator(".on-screen p").evaluate("p=>p.style.textWrap='balance'")
        self.assertEqual(orphan(),[[],[]])
        frame.locator(".on-screen p").evaluate("""p=>{
          p.style.textWrap='wrap';
          p.innerHTML=p.textContent.slice(0,-1)+'<br>'+p.textContent.slice(-1);
        }""")
        self.assertEqual(orphan(),[[],[]])

    def test_phone_never_guesses_ambiguous_refs_or_skips_footer_overlaps(self):
        f=self.fast
        f.open(DRAFT)
        f.page.locator(".preview").click()
        frame=f.page.locator("iframe").element_handle().content_frame()
        frame.locator(".on-screen").wait_for()
        frame.locator(".on-screen").evaluate("""e=>{
          e.innerHTML='<style>p{margin:0}</style><p>相同文字</p><p style="margin-top:70px">相同文字</p>'+
            '<p>华中科技大学光学与电子信息学院</p><p style="margin-top:60px">终审：</p>'+
            '<p style="margin-top:-12px">微信公众号：测试</p>'
        }""")
        report=phone_widths(f.editor,[],[375],expected=[dict(text="相同文字",group=0,part=1,role="body")])[0]
        self.assertEqual(report["visual"]["missing"],1)
        self.assertTrue(all("group" not in n for n in report["visual"]["notes"]))
        report=phone_widths(f.editor,[],[375])[0]
        codes=[n["code"] for n in report["visual"]["notes"]]
        self.assertEqual(codes.count("LARGE_GAP"),1)
        self.assertIn("OVERLAP",codes)

    def test_targeted_repair_preserves_outside_and_undo(self):
        f=self.fast
        f.open(DRAFT)
        f.source([{"text":"引言。"},{"text":"加粗","runs":[{"text":"加粗","bold":True}]},
                  {"file":self.photos[0]}, {"text":"图片说明"}])
        f.stage([(1,[1]),(0,[2,3,4])],(0,2),flow={0:(0,1)},captions=[4],upload=True)
        f.collect(verified_batch=True)
        f.compose(checked=True)
        before=f.editor.state(snapshot=True)
        changes=[{"group":1,"part":2,"style":{"gap":5,"caption_color":"#666666","caption_px":13,"wrap":"balance"}},
                 {"group":1,"part":0,"style":{"wrap":"pretty","group_before":16}}]
        pending=f.plan_repairs(changes)
        self.assertEqual(pending["groups"],[1])
        self.assertEqual(f.editor.state(snapshot=True),before)
        with self.assertRaisesRegex(RuntimeError,"REPAIR_REVIEW"):
            f.repair(checked=False)
        self.assertEqual(f.repair(checked=True),pending)
        current=f.editor.state(snapshot=True)
        self.assertEqual(current["items"][0],before["items"][0])
        body=current["items"][1]["col1"]["items"]
        self.assertIn("<strong>加粗</strong>",body[0]["txt1"]["text"])
        self.assertIn("balance",body[2]["txt1"]["text"])
        self.assertIn("13px",body[2]["txt1"]["text"])
        self.assertEqual(body[2]["_comp"]["style"]["marginTop"],"5px")
        self.assertEqual(body[1]["img1"],before["items"][1]["col1"]["items"][1]["img1"])
        self.assertEqual(f.undo_repair()["restored"],1)
        self.assertEqual(f.editor.state(snapshot=True),before)
        f.rollback()

    def test_repair_rejects_invalid_scope_stale_and_bad_postcheck(self):
        f=self.prepared()
        valid={"group":0,"part":0,"style":{"group_before":20}}
        original=f.editor.state(snapshot=True)
        for change in (dict(valid,group=1),dict(valid,group=2),dict(valid,part=5),
                       dict(valid,style={"html":"abc"}),dict(valid,style={"gap":80}),
                       dict(valid,style={"caption_px":12}),dict(valid,style={"natural":True})):
            with self.assertRaises((ValueError,RuntimeError)):
                f.plan_repairs([change])
        f.plan_repairs([valid])
        with patch.object(f,"audit",return_value={"issues":[{"code":"TEXT"}]}):
            with self.assertRaisesRegex(RuntimeError,"REPAIR_VERIFY"):
                f.repair(checked=True)
        self.assertEqual(f.editor.state(snapshot=True),original)
        f.plan_repairs([valid])
        f.editor.run("data.title='修改标题'")
        with self.assertRaisesRegex(RuntimeError,"STALE_DRAFT"):
            f.repair(checked=True)
        self.assertIsNone(f.editor.run("return localStorage.clicks"))

    def test_repair_after_preview_then_verify_and_save(self):
        f=self.prepared()
        f.save(checked=True)
        change=[{"group":0,"part":0,"style":{"group_after":12}}]
        with self.assertRaisesRegex(RuntimeError,"REPAIR_BASELINE"):
            f.plan_repairs(change)
        f.audit(reopened=True)
        f.preview()
        f.begin_revision(checked=True)
        f.plan_repairs(change)
        f.repair(checked=True)
        self.assertTrue(f.save(checked=True)["identical"])
        self.assertFalse(f.audit(reopened=True)["issues"])
        self.assertEqual(f.session.check.state(snapshot=True)["items"][0]["_comp"]["style"]["marginBottom"],"12px")
        self.assertEqual(f.editor.run("return localStorage.clicks"),"2")
        with self.assertRaisesRegex(RuntimeError,"REPAIR_STALE"):
            f.undo_repair()

    def test_phone_widths_and_restore(self):
        f = self.fast
        f.open(DRAFT)
        f.page.locator(".preview").click()
        host = f.page.locator("iframe")
        host.evaluate("e=>e.style.width='390px'")
        frame = host.element_handle().content_frame()
        frame.locator(".on-screen").wait_for()
        text = "标题" * 10
        frame.locator(".on-screen").evaluate("""(e,text)=>{
          const p=document.createElement('p');p.style='font:18px/24px monospace;margin:0';
          p.textContent=text;e.replaceChildren(p);scrollTo(0,25);
        }""",text)
        frame.evaluate("document.body.style.margin='0'")
        initial = frame.evaluate("[innerWidth,scrollY]")
        result = phone_widths(f.editor,[text],[320,414])
        self.assertTrue(result[0]["check"])
        self.assertGreater(result[0]["lines"][0],1)
        self.assertEqual(result[1]["lines"],[1])
        self.assertEqual(frame.evaluate("[innerWidth,scrollY]"),initial)
        with self.assertRaises(ValueError):
            phone_widths(f.editor,[text],[320,1200])
        self.assertEqual(frame.evaluate("[innerWidth,scrollY]"),initial)

    def test_cover_preview_is_isolated_and_exif_aware(self):
        f = self.fast
        f.open(DRAFT)
        cover = f.cache/"图文封面.png"
        sample = Image.new("RGB",(1600,900),"teal")
        sample.paste("red",(0,0,160,900))
        sample.save(cover)
        raw = cover.read_bytes()
        f.source([{"text":"正文。"},{"file":cover}])
        before = f.editor.state(snapshot=True)
        pages, contexts = list(f.context.pages), list(self.browser.contexts)
        result = f.cover_preview(2)
        self.assertEqual(result["size"],[1600,900])
        self.assertEqual(result["square"],{"axis":"horizontal","percentPerEdge":21.9})
        self.assertEqual(result["wide"],{"axis":"vertical","percentPerEdge":12.2})
        output = Path(result["preview"])
        self.assertEqual(output.parent,f.cache)
        with Image.open(output) as sheet:
            # The left stripe is visible on the full and wide views, absent on the square.
            middle = sheet.height//2
            red = [x for x in range(sheet.width) if sheet.getpixel((x,middle))[:3]==(255,0,0)]
            self.assertTrue(red and min(red)<sheet.width*.25 and max(red)>sheet.width*.55)
            self.assertFalse(any(.33 < x/sheet.width < .55 for x in red))
        rotated = f.cache/"竖.jpg"
        exif = Image.Exif()
        exif[274] = 6
        sample.save(rotated,exif=exif)
        other = f.cover_preview(rotated)
        self.assertEqual(other["size"],[900,1600])
        self.assertEqual(other["square"],{"axis":"vertical","percentPerEdge":21.9})
        self.assertNotEqual(other["preview"],result["preview"])
        self.assertEqual(cover.read_bytes(),raw)
        self.assertEqual(f.context.pages,pages)
        self.assertEqual(self.browser.contexts,contexts)
        self.assertEqual(f.editor.state(snapshot=True),before)
        self.assertFalse(f.assets or f.controls.uploading or f.fields)
        self.assertNotIn(cover.name,f.log.read_text(encoding="utf-8"))

    def test_cover_preview_rejects_bad_sources_without_leaving_pages(self):
        f = self.fast
        f.source([{"text":"无封面。"},{"file":None}])
        contexts = list(self.browser.contexts)
        for missing in (True,0,1,2,3,self.photos[0],f.cache,f.cache/"缺失.png"):
            with self.subTest(image=missing),self.assertRaisesRegex(ValueError,"COVER_IMAGE"):
                f.cover_preview(missing)
        square = f.cache/"方形.png"
        Image.new("RGB",(400,400)).save(square)
        with patch.object(Image, "MAX_IMAGE_PIXELS", 100), self.assertRaisesRegex(ValueError, "COVER_IMAGE"):
            f.cover_preview(square)
        # Valid JPEG dimensions, but the scan has no components or pixel data.
        broken = f.cache/"损坏.jpg"
        Image.new("RGB",(400,400)).save(broken)
        data = broken.read_bytes()
        broken.write_bytes(data[:data.index(b"\xff\xda")] + b"\xff\xda\x00\x0c" + bytes(10))
        with self.assertRaisesRegex(RuntimeError, "COVER_PREVIEW"):
            f.cover_preview(broken)
        self.assertFalse(list(f.cache.glob("cover-*.png")))
        self.assertEqual(f.cover_preview(square)["square"],{"axis":"none","percentPerEdge":0})
        self.assertEqual(self.browser.contexts,contexts)
        self.assertFalse(f.context.pages)

    def test_cover_accepts_only_a_known_variant_and_reviewable_save(self):
        f = self.fast
        f.open(DRAFT)
        photo = self.photos[0]
        url = "https://img.xiumi.us/xmi/ua/fixture-sz_123.png"
        f.source([{"text":"原文"},{"file":photo}])
        f.reuse({photo:url})
        f.stage([(0,[1,2])],(0,2))
        f.compose(checked=True)
        f.insert_footer("追光者")
        variants = [url[6:]+"?x-oss-process=style/xm",url+"?x-oss-process=style/xmwebp",
                    url+"?x-oss-process=crop",url+"?x-oss-process=style/xm&crop=x",
                    url.replace("fixture","other"),url.replace("img.xiumi.us","img.invalid")]
        compared = f.page.evaluate("([u,vs])=>{const key="+IMAGE_KEY+
                                   ";return vs.map(v=>key(v)===key(u))}", [url,variants])
        self.assertEqual(compared,[True, True, False, False, False, False])
        f.page.evaluate("""([url,variant])=>{
          const tile=document.createElement('button');tile.className='tn-asset-image';
          tile.setAttribute('ng-click','onImageSelect($event)');tile.textContent='图片';
          tile.scope={img:{target_uri:url}};el('#tiles').append(tile);
          tile.onclick=()=>{data.cover=variant;el('.mask').style.display='none'};
          items[0]._comp._viewport={_FRONTVIEW:'b3:123:aaa'};
          el('.save').addEventListener('click',()=>{
            const changed=JSON.parse(localStorage.items);
            changed[0]._comp._viewport._FRONTVIEW='b3:124:bbb';
            changed[0].col1.items[1].img1.src=url.slice(6);
            localStorage.items=JSON.stringify(changed);
          });
        }""",[url,variants[0]])
        f.metadata("题目","摘要",photo)
        self.assertEqual(f.editor.state()["cover"],variants[0])
        result = f.save(checked=True)
        self.assertFalse(result["identical"])
        self.assertTrue(result["reviewable"])
        self.assertEqual(result["kinds"],{"frontView":1,"imageProtocol":1})
        with self.assertRaises(RuntimeError):
            f.preview(reviewed_differences=True)
        self.assertFalse(f.audit(reopened=True)["issues"])
        with self.assertRaises(RuntimeError):
            f.preview()
        self.assertEqual(len(f.preview(reviewed_differences=True)),2)
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")
        self.assertEqual(f.page.locator("iframe").count(),0)
        f.session.check.run("data.title='重开后又改'")
        with self.assertRaisesRegex(RuntimeError,"STALE_DRAFT"):
            f.preview(reviewed_differences=True)

    def test_overlap_upload_and_conflicting_sizes(self):
        f = self.fast
        self.photos[1].write_bytes(self.photos[0].read_bytes())
        f.source([{"text":"正文"}, *[{"file":p} for p in self.photos]])
        info = f.open(DRAFT, images=[2,3,2])
        self.assertEqual(info["upload"]["selected"], 2)
        with self.assertRaisesRegex(RuntimeError,"UPLOAD_PENDING"):
            f.upload([2])
        f.stage([(0,[1,2,3])],(0,1),flow={0:(0,1)})
        with self.assertRaises(RuntimeError):
            f.compose(checked=True)
        self.assertEqual(len(f.collect(verified_batch=True)["unconfirmed"]),2)
        receipts = [{"file":str(p),"url":f"https://img.invalid/verified{i}.png"}
                    for i,p in enumerate(self.photos)]
        self.assertEqual(f.collect(receipts)["matched"],2)
        self.assertEqual(f.upload([2,3])["selected"],0)
        f.compose(checked=True)
        self.assertIn("verified1",f.editor.run("return items[0].col1.items[2].img1.src"))

    def test_existing_footer_and_post_save_change(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"正文"}])
        f.stage([(1,[1])], (0,2))
        f.compose(checked=True)
        before = f.editor.state()
        with self.assertRaisesRegex(RuntimeError,"INVALID_ROLE"):
            f.insert_footer("官微",{"微信公众号":"不可替换"})
        self.assertEqual(f.editor.state(), before)
        f.editor.run("items.push(footer,photo(url('official')));render()")
        with self.assertRaisesRegex(RuntimeError,"FOOTER_CONFLICT"):
            f.insert_footer("追光者")
        f.insert_footer("官微",{"审核":"甲"})
        self.assertEqual(f.editor.state()["fingerprint"]["groups"],3)
        f.metadata("标题","摘要")
        f.save(checked=True)
        f.editor.run("data.desc='保存后又改了'")
        with self.assertRaisesRegex(RuntimeError,"STALE_DRAFT"):
            f.preview()
        self.assertEqual(f.page.locator("iframe").count(),0)

    def test_plan_guard_and_static_decoration(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"段落一"},{"text":"段落二"}])
        with self.assertRaises(ValueError):
            f.stage([(0,[1,2])],(0,1))
        f.stage([(0,[[1,2],None])],(0,1))
        f.editor.run("items[1].txt1.text='原文已变化'")
        with self.assertRaisesRegex(RuntimeError,"STALE_DRAFT"):
            f.compose(checked=True)
        f.scan()
        f.stage([(0,[[1,2],None])],(0,1))
        f.compose(checked=True)
        self.assertEqual(f.page.locator("#layer p").count(),2)
        self.assertIn("raw.png",f.editor.run("return items[0].col1.items[1].img1.src"))
        self.assertEqual(f.editor.run("return items[1].txt1.text"),"原文已变化")

    def test_reopen_diff_does_not_bypass_review(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"原文"}])
        f.stage([(1,[1])],(0,2))
        f.compose(checked=True)
        f.insert_footer("官微")
        f.metadata("标题","摘要")
        f.editor.run("""el('.save').addEventListener('click',()=>{
          const changed=JSON.parse(localStorage.items);
          changed[0].txt1.text='意外变化';
          localStorage.items=JSON.stringify(changed);
        })""")
        result = f.save(checked=True)
        self.assertFalse(result["identical"])
        self.assertEqual(result["first"],[("items",0,"txt1","text")])
        self.assertFalse(result["reviewable"])
        self.assertTrue(f.audit(reopened=True)["issues"])
        with self.assertRaises(RuntimeError):
            f.preview(reviewed_differences=True)
        self.assertTrue((f.cache/"differences.json").is_file())
        with self.assertRaises(RuntimeError):
            f.preview()
        with self.assertRaises(RuntimeError):
            f.save(checked=True)
        self.assertEqual(f.editor.run("return localStorage.clicks"),"1")

    def test_abort_and_stale(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"纯文字"}])
        f.stage([(1,[1])],(0,1))
        before = f.editor.state()
        f.compose(checked=True)
        f.rollback()
        self.assertEqual(f.editor.state(),before)
        f.compose(checked=True)
        f.editor.run("items[0].txt1.text='其他编辑'")
        with self.assertRaisesRegex(RuntimeError,"STALE_DRAFT"):
            f.rollback()
        self.assertIsNone(f.editor.run("return localStorage.clicks"))

    def test_body_is_written_once_only_after_all_groups_validate(self):
        f = self.fast
        f.open(DRAFT)
        f.editor.run("""window.updates=[];
          const apply = scope.$apply;
          scope.$apply = fn => { apply(fn); updates.push(items.length) };""")
        before = f.editor.state()
        f.source([{"text":"首段"},{"text":"第二段"},{"text":"末段"}])
        with self.assertRaisesRegex(ValueError,"EMPTY_PLAN"):
            f.stage([(1,[None])], (0,2), skip={1:"标题",2:"摘要",3:"署名"})
        # A failure in the very last group must leave even the first group untouched.
        with self.assertRaisesRegex(ValueError, "FLOW_SLOTS"):
            f.stage([(1,[1]),(1,[2]),(0,[3])], (0,2), flow={0:(1,0)})
        # Simulate damage after local preflight to exercise the independent JS guard.
        f.stage([(1,[1]),(1,[2]),(0,[3])], (0,2), flow={0:(0,1)})
        f.plan["blocks"][-1]["flow"] = (1,0)
        with self.assertRaisesRegex(RuntimeError, "FRAME_MISMATCH"):
            f.compose(checked=True)
        self.assertEqual(f.editor.state(), before)
        self.assertEqual(f.editor.run("return updates"), [])
        f.stage([(1,[1]),(1,[2]),(1,[3])], (0,2))
        self.assertEqual(f.compose(checked=True), {"start":0,"removed":2,"inserted":3})
        with self.assertRaises(RuntimeError):
            f.compose(checked=True)
        self.assertEqual(f.editor.run("return updates"), [3])
        self.assertEqual(f.page.locator("#layer p").all_text_contents(), ["首段","第二段","末段"])
        self.assertEqual(set(f.cache.glob("*.png")), set(self.photos))
        f.rollback()
        self.assertEqual(f.editor.run("return updates"), [3,2])
        self.assertEqual(f.editor.state(), before)

    def test_invalid_frame_and_repeated_batch(self):
        f = self.fast
        f.open(DRAFT)
        f.source([{"text":"正文"}])
        before = f.editor.state()
        with self.assertRaisesRegex(ValueError,"FLOW_SLOTS"):
            f.stage([(0,[1])],(0,2),flow={0:(1,0)})
        self.assertIsNone(f.plan)
        self.assertEqual(f.editor.state(),before)
        count = 100
        f.source([{"text":f"第{i}组"} for i in range(count)])
        start = monotonic()
        f.stage([(1,[i+1]) for i in range(count)],(0,2))
        f.compose(checked=True)
        self.assertEqual(f.editor.state()["fingerprint"]["groups"],count)
        print(f"offline {count} groups: {monotonic()-start:.3f}s",flush=True)
        f.rollback()
        self.assertEqual(f.editor.state(),before)
        self.assertIsNone(card_identity(self.images["raw"]))


if __name__ == "__main__":
    unittest.main()
