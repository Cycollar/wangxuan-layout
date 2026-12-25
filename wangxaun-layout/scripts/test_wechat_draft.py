"""Isolated Edge fixtures. No user profile, clipboard or external requests."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from playwright.sync_api import sync_playwright
from xiumi_edge import edge_args
from wechat_progress import checkpoint, progress
from xiumi_runlog import timing_report

JS = Path(__file__).with_name('wechat_draft.js').read_text(encoding='utf8')
IMG = '<img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==">'
HTML = """<meta charset=utf-8><div id=js_appmsg_account>测试账号</div>
<div class=title-editor__input><div contenteditable=true class=ProseMirror></div></div>
<div class=rich_media_content><div contenteditable=true class=ProseMirror>从这里开始写正文</div></div>
<textarea id=js_description></textarea><div id=js_cover_area>拖拽或选择封面</div>
<a hidden>从正文选择</a><button>保存为草稿</button>"""
SOURCE = """<meta charset=utf-8><input placeholder="请输入图文的标题" value="试稿">
<textarea placeholder="微信分享时的摘要">原摘要</textarea>
<p>Ctrl+C Ctrl+V</p><article>首段%s末段</article>""" % IMG
TARGET = dict(account='测试账号', paper='123', channel='官微', card='官微', fresh=True)


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.driver = sync_playwright().start()
        cls.browser = cls.driver.chromium.launch(channel='msedge', headless=True, args=edge_args())
        cls.context = cls.browser.new_context()
        cls.context.route('**/*', lambda route: route.fulfill(
            content_type='text/html', body=SOURCE if 'xiumi.us/' in route.request.url else HTML))
        cls.x = cls.context.new_page()
        cls.x.goto('https://xiumi.us/studio/v5#/paper/for/123/cube/0')
        cls.x.evaluate("getSelection().selectAllChildren(document.querySelector('article'))")
        cls.x.add_script_tag(content=JS)
        cls.src = cls.x.evaluate('wxRead()')
        cls.w = cls.context.new_page()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.driver.stop()

    def setUp(self):
        self.w.goto('https://mp.weixin.qq.com/test')
        self.w.add_script_tag(content=JS)

    def plan(self, page, **changes):
        return self.w.evaluate('([s,p,t])=>wxPlan(s,p,t)', [self.src,page,TARGET | changes])['next']

    def test_login(self):
        self.assertEqual(self.w.evaluate("wxLogin('测试账号').next"), 'ready')
        self.assertEqual(self.w.evaluate("wxLogin('其他').next"), 'check-account')
        self.w.evaluate("document.body.insertAdjacentHTML('afterbegin','<div>登录已过期</div>')")
        self.assertEqual(self.w.evaluate("wxLogin('测试账号').next"), 'check-login')
        self.assertEqual(self.plan(self.w.evaluate('wxRead()')), 'check-login')

    def test_login_badge_and_drafts(self):
        for lines, expected in [
            (['通知中心','1','HUST追光者','HUST追光者','新的创作'], 'ready'),
            (['通知中心','99+','HUST追光者','草稿箱'], 'ready'),
            (['通知中心','1','其他','草稿箱'], 'check-account'),
            (['通知中心','1','HUST追光者','其他','草稿箱'], 'check-login'),
            (['通知中心','1','HUST追光者','草稿箱','请扫码验证'], 'check-login')]:
            self.w.evaluate('rows=>document.body.innerText=rows.join("\\n")',lines)
            self.assertEqual(self.w.evaluate("wxLogin('HUST追光者').next"),expected)

    def test_slow_session(self):
        result=self.w.evaluate("""async ([s,t])=>{
          const p=wxRead(), calls=[]
          const xm={playwright:{evaluate:()=>s,locator:()=>({press:()=>calls.push('copy')})},
            clipboard:{read:()=>[{entries:[{mimeType:'text/html',text:'<img>'},
              {mimeType:'text/plain',text:s.text}]}]}}
          const wx={playwright:{evaluate:()=>({...p}),locator:sel=>({
            filter:()=>({press:()=>{calls.push('paste');p.text=s.text
              p.images=[{size:[1,1],loaded:true,local:true}];throw Error('lost reply')}}),
            fill:v=>{p[sel==='#js_description'?'desc':'title']=v;calls.push(sel==='#js_description'?'desc':'title')}
          }),getByRole:()=>({click:()=>calls.push('save')})}}
          const f=wxFlow(xm,wx,t)
          if((await f.pasteOnce()).next!=='check-clipboard') throw Error('no copy')
          await f.copy()
          try {await f.pasteOnce()} catch(e){if(e.message!=='lost reply') throw e}
          await f.pasteOnce()
          const resumed=wxFlow(xm,wx,{...t,paste_attempted:true})
          await resumed.paste()
          p.draft='77'
          const g=wxFlow(xm,wx,{...t,draft:'77',fresh:false,reviewed:true})
          if((await g.scan()).next!=='metadata') throw Error('resume')
          await g.field('title');await g.field('title');await g.field('desc')
          p.cover='thumbnail'
          const a=await g.saveOnce(), b=await g.saveOnce()
          return [calls,a.next,b.next,p.title,p.desc]
        }""",[self.src,TARGET])
        self.assertEqual(result,[['copy','paste','title','desc','save'],'verify-save',
                                 'inspect-attempt','试稿','原摘要'])

    def test_preflight(self):
        self.assertEqual(self.src['sizes'], [[1,1]])
        p = self.w.evaluate('wxRead()')
        self.assertEqual(self.plan(p), 'paste')
        self.assertEqual(self.plan(p, card='追光者'), 'check-card')
        self.assertEqual(self.plan(p, paper='124'), 'check-source')
        self.assertEqual(self.plan(p, fresh=False), 'inspect-empty')
        self.assertEqual(self.plan(p | dict(draft='45')), 'check-draft')
        self.assertEqual(self.plan(p | dict(media=True)), 'check-text')
        self.assertEqual(self.plan(p | dict(title='已有标题')), 'check-fields')

    def test_autosave(self):
        self.w.evaluate("history.replaceState(null, '', '?appmsgid=12345&token=SECRET')")
        p=self.w.evaluate('wxRead()')
        self.assertNotIn('SECRET',str(p))
        self.assertEqual(self.plan(p), 'check-draft')
        self.assertEqual(self.plan(p, draft='12345'), 'inspect-empty')
        self.assertEqual(self.plan(p | dict(text='首段'), draft='12345'), 'check-text')

    def test_images_and_cover(self):
        self.w.locator('.rich_media_content .ProseMirror').evaluate(
            '(e,s)=>e.innerHTML=s', '首段'+IMG+'<img>末段')
        p = self.w.evaluate('wxRead()')
        self.assertEqual(len(p['images']), 1)
        self.assertEqual(self.plan(p), 'wait-images')
        p['images'][0]['local'] = True
        self.assertEqual(self.plan(p), 'metadata')
        self.assertEqual(self.plan(p | dict(images=[])), 'check-images')
        p.update(title='试稿', desc='原摘要')
        self.assertEqual(self.plan(p), 'review-empty')
        p['images'][0]['size'] = [1,2]
        self.assertEqual(self.plan(p), 'check-order')
        for markup, expected in [('<a>从正文选择</a>','menu'),('<div>选择图片</div>','picker'),
                                 ('<div>编辑封面</div><p>2.35:1</p>','crop')]:
            self.w.evaluate("s=>document.body.insertAdjacentHTML('beforeend',s)", markup)
            self.assertEqual(self.w.evaluate('wxRead().cover'), expected)

    def test_transfer(self):
        result = self.w.evaluate("""async ([s,t])=>{
          const p=wxRead(), calls=[]
          p.text=''
          let copied=false, good=false
          const xm={playwright:{evaluate:()=>s,locator:()=>({press:()=>{copied=true}})},
            clipboard:{read:()=>[{entries:[{mimeType:'text/html',text:'<img>'},
              {mimeType:'text/plain',text:good?s.text:'旧稿'}]}]}}
          const wx={playwright:{evaluate:()=>({...p}),locator:sel=>({
            filter:()=>({press:()=>{calls.push('paste');p.text=s.text;p.images=[{size:[1,1],loaded:true,local:true}]}}),
            fill:v=>{p[sel==='#js_description'?'desc':'title']=v;calls.push('fill')}
          }),getByRole:(_,opt)=>({click:()=>calls.push(opt.name)})}}
          const f=wxFlow(xm,wx,t)
          const bad=await f.paste()
          good=true
          t.fillFields=true
          const first=await f.paste()
          if(first.next!=='review-empty' || !p.title || !p.desc) throw Error('metadata')
          await f.paste();await f.metadata()
          p.cover='thumbnail'
          await f.save()
          t.reviewed=true
          await f.save();await f.save()
          return [bad.next,calls,p.title,p.desc,copied]
        }""", [self.src,TARGET])
        self.assertEqual(result, ['check-clipboard',['paste','fill','fill','保存为草稿'],'试稿','原摘要',True])


class Progress(unittest.TestCase):
    def test_reset_before_receipt(self):
        with TemporaryDirectory() as root:
            path=Path(root)/'run.jsonl'
            path.touch()
            checkpoint(path,'123',1,'create')
            with self.assertRaises(ValueError):
                checkpoint(path,'123',1,'create')
            checkpoint(path,'123',1,'paste')
            info=progress(path,'123',1,[])
            self.assertTrue(info['paste_attempted'])
            self.assertEqual(info['last']['step'],'pending')
            with self.assertRaises(ValueError):
                checkpoint(path,'123',1,'paste')
            checkpoint(path,'123',1,'metadata','77')
            with self.assertRaises(ValueError):
                checkpoint(path,'123',1,'save','78')
            self.assertFalse(progress(path,'123',2,[])['create_attempted'])

    def test_resume(self):
        with TemporaryDirectory() as root:
            path=Path(root)/'run.jsonl'
            path.write_text('{"time":"2026-01-01T00:00:00Z","source":"agent","stage":"run","status":"start"}\n')
            e=dict(stage='paste', at='2026-01-01T00:00:01Z', ms=250, step='metadata',
                   draft='27', status='ok', text='SECRET')
            self.assertEqual(progress(path,'123',1,[e,e])['added'],1)
            self.assertEqual(progress(path,'123',1,[e])['added'],0)
            self.assertEqual(progress(path,'123',1,[])['draft'],'27')
            self.assertFalse(progress(path,'123',2,[])['paste_attempted'])
            self.assertNotIn('SECRET',path.read_text())
            self.assertEqual(timing_report(path)['timed_ms'],250)
            with self.assertRaises(ValueError):
                progress(path,'123',1,[e | dict(stage='save',draft='28')])


if __name__ == '__main__':
    unittest.main()
