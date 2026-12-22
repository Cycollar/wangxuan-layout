/* Edge 扩展会话中一次定义。页面函数只读，写入仅用标签页公开控件。 */
function wxLogin(expected) {
  const lines=document.body.innerText.split('\n').map(x=>x.trim())
  const account=document.querySelector('#js_appmsg_account, .js_appmsg_account')?.innerText.trim()
  const home=lines.indexOf('通知中心')
  // 首页可能在通知中心后显示未读数，草稿箱只显示一次账号名。
  const header=home<0 ? [] : lines.slice(home+1).filter(Boolean)
  if (/^\d+\+?$/.test(header[0])) header.shift()
  const name=account || (header[0]===header[1] || header[1]==='草稿箱' ? header[0] : '')
  const blocked=lines.some(s=>/^(请重新登录|登录已过期|登录超时|登录失效|扫码登录|请扫码验证|安全验证|请使用微信扫码登录)/.test(s))
  if (location.hostname!=='mp.weixin.qq.com' || blocked || !name ||
      !lines.some(x=>['新的创作','草稿箱','保存为草稿'].includes(x))) return {next:'check-login'}
  return {account:name,next:name===expected ? 'ready' : 'check-account'}
}

function wxRead() {
  const visible = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden'
  const all = (s, root = document) => [...root.querySelectorAll(s)].filter(visible)
  const one = s => { const a = all(s); return a.length === 1 ? a[0] : null }
  const lines = document.body.innerText.split('\n').map(s => s.trim())
  const host = location.hostname
  if (host === 'xiumi.us') {
    const selection = getSelection()
    const range = selection.rangeCount === 1 ? selection.getRangeAt(0) : null
    const title = one('[placeholder*="请输入图文的标题"]')
    const desc = one('[placeholder*="微信分享时的摘要"]')
    const images = range ? [...document.images].filter(i => range.intersectsNode(i) && visible(i)) : []
    const cover = title?.parentElement?.parentElement?.querySelector('img')
    const coverMatches = images.flatMap((i,n)=>cover?.src && i.src.split('?')[0]===cover.src.split('?')[0] ? [n+1] : [])
    return {host, paper:location.hash.match(/\/paper\/for\/(\d+)/)?.[1],
      title:title?.value, desc:desc?.value, exporting:lines.some(s => s.includes('Ctrl+C') && s.includes('Ctrl+V')),
      text:selection.toString(), sizes:images.map(i => [i.naturalWidth,i.naturalHeight]),
      coverIndex:coverMatches.length===1 ? coverMatches[0] : null}
  }
  if (host !== 'mp.weixin.qq.com') return {host, blocked:true}
  const body = one('.rich_media_content .ProseMirror')
  const title = one('.title-editor__input .ProseMirror')
  const desc = one('#js_description')
  const account = one('#js_appmsg_account, .js_appmsg_account')?.innerText.trim()
  const draft = location.search.match(/[?&]appmsgid=(\d+)(?:&|$)/)?.[1]
  const imgs = body ? [...body.querySelectorAll('img')].filter(i =>
    i.getAttribute('src')?.trim() || i.getAttribute('data-src')?.trim()) : []
  const images = imgs.map(i => ({
    size:[i.naturalWidth,i.naturalHeight],
    loaded:!!(i.complete && i.naturalWidth && i.naturalHeight && i.getAttribute('src')),
    local:/^https:\/\/(?:[\w-]+\.)*qpic\.cn\//i.test(i.currentSrc || i.src)
  }))
  const area = one('#js_cover_area, .js_cover_area')
  const thumb = area && (all('img',area).some(i=>i.naturalWidth>0) ||
    [area,...all('*',area)].some(e=>getComputedStyle(e).backgroundImage.includes('url(')))
  const menu = all('a,button').filter(e=>e.innerText.trim()==='从正文选择')
  const cover = lines.some(s=>s.includes('2.35:1')) && lines.includes('编辑封面') ? 'crop'
    : lines.includes('选择图片') ? 'picker' : menu.length===1 ? 'menu'
    : menu.length>1 ? 'ambiguous' : thumb ? 'thumbnail'
    : area && lines.includes('拖拽或选择封面') ? 'empty' : 'inspect'
  return {host, draft:/^\d+$/.test(draft) ? draft : null, account,
    blocked:lines.some(s=>/^(请重新登录|登录已过期|登录超时|登录失效|扫码登录|请扫码验证|安全验证|请使用微信扫码登录)/.test(s)),
    editor:!!(body?.isContentEditable && title?.isContentEditable && desc && account && lines.includes('保存为草稿')),
    text:body?.innerText.trim() || '', title:title?.innerText.trim() || '', desc:desc?.value || '',
    media:!!body?.querySelector('img,video,iframe,svg,audio,table,[style*="background-image"]'),
    images,cover,failed:lines.some(s=>/图片上传失败|图片转存失败|保存失败/.test(s)),
    receipt:lines.some(s=>s.includes('手动保存') || s==='保存成功')}
}

function wxPlan(src, page, target) {
  const norm = s => s.replace(/\s/g,'')
  const stop = next => ({next})
  if (page.host!=='mp.weixin.qq.com' || page.blocked) return stop('check-login')
  if (!page.editor || !target.account || page.account!==target.account) return stop('check-account')
  if ((page.account==='HUST追光者' && target.channel!=='追光者') ||
      (page.account==='华中科技大学光学与电子信息学院' && target.channel!=='官微')) return stop('check-account')
  if (!target.card || target.card!==target.channel || !['官微','追光者'].includes(target.channel))
    return stop('check-card')
  if ((target.draft || page.draft) && String(target.draft)!==page.draft)
    return {next:'check-draft',observed:page.draft}
  if (src.host!=='xiumi.us' || !src.paper || src.paper!==String(target.paper) || !src.exporting ||
      !src.title?.trim() || src.desc==null || !norm(src.text) || !src.sizes.length ||
      src.sizes.some(([w,h])=>!w || !h) || /点击输入文字|请输入正文/.test(src.text))
    return stop('check-source')
  const title = target.test ? '【测试】'+src.title : src.title
  if (page.failed) return stop('inspect-error')
  if ((page.title && page.title!==title) || (page.desc && page.desc!==src.desc)) return stop('check-fields')
  const empty = !page.media && (!page.text || page.text==='从这里开始写正文')
  if (empty) return stop(target.fresh && !page.title && !page.desc && !page.draft ? 'paste' : 'inspect-empty')
  const a=norm(src.text), b=norm(page.text)
  const result={chars:b.length,expected:src.sizes.length,loaded:page.images.filter(i=>i.loaded).length,
    cover:page.cover,receipt:page.receipt,draft:page.draft,coverIndex:src.coverIndex}
  if (a!==b) {
    let at=0
    while(a[at]===b[at]) at++
    return {...result,next:'check-text',at}
  }
  if (page.images.length!==src.sizes.length) return {...result,next:'check-images'}
  if (result.loaded!==result.expected || page.images.some(i=>!i.local)) return {...result,next:'wait-images'}
  const changed=src.sizes.flatMap(([w,h],i)=>{
    const [x,y]=page.images[i].size
    return Math.abs(x*h/(y*w)-1)>.02 ? [i+1] : []
  })
  if (changed.length) return {...result,next:'check-order',changed}
  return {...result,next:!page.title || page.desc!==src.desc ? 'metadata' : 'review-'+page.cover}
}

// 每个条目创建一个会话。target 只使用已核实的账号、稿号、名片和当前条目。
function wxFlow(xm, wx, target) {
  const events=[]
  let source, attempted=!!target.paste_attempted, state, busy=false, savePending=false, copied=false
  const read = t => t.playwright.evaluate(wxRead)
  async function timed(stage, fn) {
    if (busy) return {next:'inspect-attempt'}
    busy=true
    const start=Date.now()
    const event={stage, status:'error'}
    try {
      const value=await fn()
      event.status=/^(check-|inspect-)/.test(value.next) ? 'error' : 'ok'
      event.draft=state?.draft || target.draft || null
      event.step=value.next
      return value
    } finally {
      busy=false
      events.push({...event,at:new Date().toISOString(),ms:Date.now()-start})
    }
  }
  const plan = p => {
    if (!source) return {next:'check-source'}
    state=wxPlan(source,p,target)
    if (state.next==='paste' && attempted) state={next:'inspect-attempt'}
    return state
  }
  const scan = async () => {
    copied=false
    const [s,p]=await Promise.all([read(xm),read(wx)])
    source=s
    return plan(p)
  }
  const check = async () => plan(await read(wx))
  const fillFields = async p => {
    const gate=plan(p)
    if (gate.next!=='metadata') return gate
    if (!p.title) await wx.playwright.locator('.title-editor__input .ProseMirror')
      .fill(target.test ? '【测试】'+source.title : source.title,opts)
    if (!p.desc && source.desc) await wx.playwright.locator('#js_description').fill(source.desc,opts)
    return check()
  }
  const role = (t,name) => t.playwright.getByRole('button',{name,exact:true})
  const visible = (t,text) => t.playwright.getByText(text,{exact:true}).filter({visible:true})
  const opts={timeoutMs:12000}
  // 慢连接每轮只发一个写操作。重新检查编辑器，不能凭旧扫描直接写。
  const pasteOnce=async()=>{
      if (attempted) return {next:'inspect-attempt'}
      if (!copied) return {next:'check-clipboard'}
      copied=false
      const [items,current]=await Promise.all([xm.clipboard.read(), read(wx)])
      const before=plan(current)
      if (before.next!=='paste') return before
      const entries=items.flatMap(i=>i.entries)
      const html=entries.find(e=>e.mimeType==='text/html')?.text
      const text=entries.find(e=>e.mimeType==='text/plain')?.text
      if (!html || !text || text.replace(/\s/g,'')!==source.text.replace(/\s/g,'') ||
          (html.match(/<img\b/gi)||[]).length!==source.sizes.length) return {next:'check-clipboard'}
      // 有些编辑器用 CSS 画占位文字。只在刚核实的唯一空白正文区粘贴。
      const box=wx.playwright.locator('.rich_media_content .ProseMirror').filter({visible:true})
      attempted=true
      await box.press('Control+v',opts)
      return {next:'verify-paste'}
  }
  const saveOnce=async()=>{
      if (savePending) return {next:'inspect-attempt'}
      const gate=await check()
      if (gate.next!=='review-thumbnail' || !target.reviewed) return gate
      target.reviewed=false
      savePending=true
      await role(wx,'保存为草稿').click(opts)
      return {next:'verify-save'}
  }
  return {
    events,
    scan:()=>timed('target',scan),
    check:()=>timed('audit',check),
    copy:()=>timed('copy',async()=>{
      if (attempted) return {next:'inspect-attempt'}
      const gate=await scan()
      if (gate.next!=='paste') return gate
      await xm.playwright.locator('body').press('Control+c',opts)
      copied=true
      return {next:'copied'}
    }),
    pasteOnce:()=>timed('paste',pasteOnce),
    field:which=>timed('metadata',async()=>{
      const p=await read(wx)
      const gate=plan(p)
      if (gate.next!=='metadata') return gate
      if (which==='title' && !p.title)
        await wx.playwright.locator('.title-editor__input .ProseMirror')
          .fill(target.test ? '【测试】'+source.title : source.title,opts)
      else if (which==='desc' && !p.desc && source.desc)
        await wx.playwright.locator('#js_description').fill(source.desc,opts)
      else return gate
      return {next:'verify-field'}
    }),
    saveOnce:()=>timed('save',saveOnce),
    paste:()=>timed('paste',async()=>{
      if (attempted) return {next:'inspect-attempt'}
      const gate=await scan()
      if (gate.next!=='paste') return gate
      await xm.playwright.locator('body').press('Control+c',opts)
      copied=true
      const sent=await pasteOnce()
      if (sent.next!=='verify-paste') return sent
      const after=await read(wx)
      return target.fillFields ? fillFields(after) : plan(after)
    }),
    metadata:()=>timed('metadata',async()=>fillFields(await read(wx))),
    cover:()=>timed('cover',async()=>{
      const gate=await check()
      if (gate.next==='review-empty') await visible(wx,'拖拽或选择封面').click(opts)
      else if (gate.next==='review-menu') await visible(wx,'从正文选择').click(opts)
      else return gate
      return check()
    }),
    save:()=>timed('save',async()=>{
      const result=await saveOnce()
      return result.next==='verify-save' ? check() : result
    }),
    reopened:()=>timed('reopen',check)
  }
}
