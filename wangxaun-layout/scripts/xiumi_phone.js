async ({headings=[], captions=[], expected=[]}) => {
  await document.fonts.ready;
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const paper = document.querySelector(".tn-reader-paper");
  const root = paper.querySelector(".tn-board-body") || paper;
  const normalize = s => s.replace(/[\s\u200b]+/g, " ").trim();
  const imageKey = s => {
    if (!s) return "";
    const url = new URL(s,location.href);
    if (url.origin === "https://img.xiumi.us" && url.pathname.startsWith("/xmi/") &&
        ["?x-oss-process=style/xm","?x-oss-process=style/xmwebp"].includes(url.search)) url.search = "";
    return url.href;
  };
  const albums = [...root.querySelectorAll(".tn-group-usage-horizontal")].filter(e =>
    e.clientWidth && e.scrollWidth > e.clientWidth+2 && ["auto","scroll"].includes(getComputedStyle(e).overflowX) &&
    e.querySelectorAll("img").length>1);
  const albumFor = node => albums.find(e=>e.contains(node));
  const visible = e => {
    const r = e.getBoundingClientRect();
    if (!r.width || !r.height || r.left>=innerWidth || r.right<=0 ||
        getComputedStyle(e).visibility==="hidden") return false;
    const clip = albumFor(e)?.getBoundingClientRect();
    return !clip || r.left < clip.right-1 && r.right > clip.left+1;
  };
  const nodes = [...root.querySelectorAll("p,img")].filter(e =>
    visible(e) && (e.tagName === "IMG" || normalize(e.textContent)));
  const keys = nodes.map(e => e.tagName === "IMG" ? "I"+imageKey(e.currentSrc || e.src) :
    "T"+normalize(e.textContent));
  const wanted = expected.map(v => v.url ? "I"+imageKey(v.url) : "T"+normalize(v.text));
  // Match forwards AND backwards. Reused captions or photos must resolve to the same occurrence.
  const matches = new Map();
  const left = [];
  let cursor = 0, missing = 0;
  for (const key of wanted) {
    const index = keys.indexOf(key, cursor);
    left.push(index);
    if (index >= 0) cursor = index+1;
  }
  cursor = keys.length-1;
  for (let i=wanted.length-1; i>=0; i--) {
    const index = cursor < 0 ? -1 : keys.lastIndexOf(wanted[i], cursor);
    if (index >= 0 && index === left[i]) matches.set(nodes[index],expected[i]);
    else missing++;
    if (index >= 0) cursor = index-1;
  }
  const notes = [], positions = new Map();
  let total = 0;
  function flag(code, item, px, at) {
    total++;
    if (notes.length >= 32) return;
    const pos = positions.get(item);
    const issue = {code,item,px:Math.round(px)};
    if (pos) {
      issue.y = Math.round(at ?? pos.top);
      if (pos.ref) Object.assign(issue,{group:pos.ref.group,part:pos.ref.part});
    }
    notes.push(issue);
  }
  if (missing) flag("UNMAPPED",0,missing);
  const headingInfo = new Map(), labels = new Set(captions.map(normalize));
  cursor = 0;
  const lines = headings.map(text => {
    const i = keys.indexOf("T"+normalize(text),cursor);
    if (i < 0) return null;
    cursor = i+1;
    const info=lineInfo(nodes[i]);
    headingInfo.set(nodes[i],info);
    return info.lines;
  });
  function lineInfo(p) {
    const range = document.createRange();
    // Parent inline boxes can span both lines. Use the glyphs, even when line-height is too small.
    const walker = document.createTreeWalker(p,NodeFilter.SHOW_TEXT);
    const chars = [], rows = [];
    let t;
    while ((t=walker.nextNode())) {
      if (!normalize(t.data)) continue;
      chars.push(t);
      range.selectNodeContents(t);
      const size=parseFloat(getComputedStyle(t.parentElement).fontSize);
      for (const r of range.getClientRects()) {
        if (!r.width || !r.height) continue;
        const y=(r.top+r.bottom)/2;
        if (!rows.some(row=>Math.abs(row.y-y)<=Math.max(2,.32*Math.max(row.size,size))))
          rows.push({y,size});
      }
    }
    const result={lines:rows.length};
    if (rows.length<2) return result;
    rows.sort((a,b)=>a.y-b.y);
    for (let i=1;i<rows.length;i++) {
      const gap=rows[i].y-rows[i-1].y;
      if (gap<.8*Math.min(rows[i].size,rows[i-1].size)) {
        result.collision=gap;
        result.at=rows[i].y+scrollY;
        break;
      }
    }
    const boundary=(rows.at(-1).y+rows.at(-2).y)/2;
    let onLast = 0;
    for (const node of chars.reverse()) {
      for (let i=node.length; i>0;) {
        const end=i--;
        if (i && /[\uDC00-\uDFFF]/.test(node.data[i])) i--;
        if (!normalize(node.data.slice(i,end))) continue;
        range.setStart(node,i);
        range.setEnd(node,end);
        const box = range.getBoundingClientRect();
        if (!box.width) continue;
        if ((box.top+box.bottom)/2 < boundary)
          return {...result, orphan:onLast===1, y:rows.at(-1).y+scrollY};
        if (++onLast === 2) return result;
      }
    }
    return result;
  }
  const rgb = color => {
    const m = color.match(/^rgb\((\d+),\s*(\d+),\s*(\d+)\)$/);
    return m && m.slice(1).map(Number);
  };
  function light(channels) {
    return channels.reduce((sum,v,i) => {
      const n=v/255;
      return sum+[.2126,.7152,.0722][i]*(n<=.04045 ? n/12.92 : ((n+.055)/1.055)**2.4);
    },0);
  }
  function ink(p) {
    const walker = document.createTreeWalker(p,NodeFilter.SHOW_TEXT);
    let t;
    while ((t=walker.nextNode())) if (t.textContent.trim()) break;
    const el=t?.parentElement || p, style=getComputedStyle(el);
    const color=rgb(style.color);
    let bg;
    for (let n=el; n; n=n.parentElement) {
      const s=getComputedStyle(n);
      if (s.backgroundImage!=="none" || +s.opacity!==1) break;
      if (s.backgroundColor!=="rgba(0, 0, 0, 0)") { bg=rgb(s.backgroundColor);break; }
    }
    const result={size:parseFloat(style.fontSize),color:style.color};
    if (bg && color) {
      const [a,b]=[light(bg),light(color)].sort((x,y)=>x-y);
      result.contrast=(b+.05)/(a+.05);
    }
    return result;
  }
  const frames = new Map(), pairs = new Map(), body = [], captionsSeen = [], margins=[];
  let previous=null, first=null, firstText=null, count=0, footer=false;
  for (const node of nodes) {
    const ref=matches.get(node), photo=node.tagName==="IMG";
    const text=photo ? "" : normalize(node.textContent);
    const r=node.getBoundingClientRect(), top=r.top+scrollY;
    if (!ref && photo && (r.width < innerWidth*.26 || r.height<48)) continue;
    const role=photo ? "image" : ref?.role || (headingInfo.has(node) ? "heading" : labels.has(text) ? "caption" : "body");
    const signature = !ref && /^(?:华中科技大学光学与电子信息学院|微信公众号[：:]|终审[：:])/.test(text);
    if (signature && !missing && (!expected.length || count >= matches.size)) footer=true;
    count++;
    positions.set(count,{ref,top});
    if (photo && Number.isInteger(ref?.pair)) {
      const key=ref.group+"/"+ref.pair;
      if (!pairs.has(key)) pairs.set(key,[]);
      pairs.get(key).push({r,item:count});
    }
    if (first===null) first=top;
    if (!photo && firstText===null) firstText=top;
    if (ref?.framed) {
      if (!frames.has(ref.group)) frames.set(ref.group,[]);
      frames.get(ref.group).push({node,item:count});
    }
    if (!photo && !footer) {
      if (role==="caption") captionsSeen.push({item:count, ...ink(node)});
      if (role==="body" && (ref || text.length>=30)) body.push(ink(node));
      if (role==="body" && text.length>=20) margins.push({item:count,delta:r.left-(innerWidth-r.right)});
      if (role==="body" && r.height>innerHeight*.7 && text.length>100) flag("DENSE_TEXT",count,r.height);
      const flowing = role==="caption" || role==="body" && text.length>=10;
      if (role==="heading" || flowing && !node.querySelector("br")) {
        const info=headingInfo.get(node) || lineInfo(node);
        if (info.collision) flag("LINE_COLLISION",count,info.collision,info.at);
        if (info.orphan) flag(role.toUpperCase()+"_ORPHAN",count,1,info.y);
        else if (role==="heading" && info.lines>1) flag("HEADING_WRAP",count,info.lines);
      }
    }
    const album=albumFor(node);
    if (photo && !footer && node.naturalWidth && node.naturalHeight) {
      const ratio = (node.clientWidth/node.clientHeight)/(node.naturalWidth/node.naturalHeight);
      const fit=getComputedStyle(node).objectFit;
      if (Math.abs(ratio-1)>.05 && ["fill","cover"].includes(fit))
        flag(fit==="cover" ? "PHOTO_CROP" : "PHOTO_STRETCH",count,r.width);
      else {
        for (let n=node.parentElement;n && n!==root && n!==album;n=n.parentElement) {
          const s=getComputedStyle(n), box=n.getBoundingClientRect();
          const cut = axis => ["clip","hidden"].includes(axis);
          if (cut(s.overflowX) && (r.left<box.left-3 || r.right>box.right+3) ||
              cut(s.overflowY) && (r.top<box.top-3 || r.bottom>box.bottom+3)) {
            flag("PHOTO_CLIP",count,r.width);break;
          }
        }
      }
    }
    const extent=album?.getBoundingClientRect() || r;
    if (extent.left < -2 || extent.right>innerWidth+2)
      flag("OUTSIDE",count,Math.max(-extent.left,extent.right-innerWidth));
    if (previous && photo && previous.role==="image" && Math.abs(previous.top-top)<5) {
      previous.bottom=Math.max(previous.bottom,r.bottom+scrollY);
      continue;
    }
    if (previous) {
      const gap=top-previous.bottom;
      const imageText=photo !== (previous.role==="image");
      if (gap < -4 && r.right>previous.left+2 && r.left<previous.right-2 && r.bottom+scrollY>previous.top+4)
        flag("OVERLAP",count,gap);
      else if (role==="caption" && previous.role==="image" && gap>14) flag("CAPTION_GAP",count,gap);
      else if (gap>(footer && previous.footer ? 100 : role==="heading" || previous.role==="heading" ? 64 : 44))
        flag("LARGE_GAP",count,gap);
      else if (!footer && imageText && gap>=0 && gap<3) flag("TIGHT_IMAGE",count,gap);
    }
    previous={role,top,bottom:r.bottom+scrollY,footer,left:r.left,right:r.right};
  }
  // Check only the two sides of a planned row, both uniquely matched to the source.
  // Consecutive single images, heading decorations and gallery slides are not pairs.
  let pairRows=0, lastRow;
  for (const members of pairs.values()) {
    if (members.length!==2) continue;
    const [{r:a,item:first},{r:b,item:second}]=members, {ref}=positions.get(first);
    pairRows++;
    const height=Math.min(a.height,b.height), top=Math.min(a.top,b.top);
    const shift=Math.abs((a.top+a.bottom-b.top-b.bottom)/2);
    if (shift>Math.max(5,height*.1)) flag("PAIR_WRAP",second,shift);
    else if (b.left<a.left) flag("PAIR_ORDER",second,b.left-a.left);
    else {
      const gap=b.left-a.right, diff=Math.abs(a.height-b.height);
      if (gap<2 || gap>20) flag("PAIR_GAP",second,gap);
      if (diff>Math.max(4,height*.05)) flag("PAIR_HEIGHT",second,diff);
    }
    if (lastRow && lastRow.group===ref.group && lastRow.part+2===ref.pair && top<lastRow.bottom-2)
      flag("PAIR_ROWS",first,top-lastRow.bottom);
    lastRow={group:ref.group,part:ref.pair,bottom:Math.max(a.bottom,b.bottom)};
  }
  for (const members of frames.values()) {
    let complete=false, partial=false;
    for (let n=members[0].node.parentElement; n && n!==root; n=n.parentElement) {
      const s=getComputedStyle(n);
      const sides=["Left","Right","Top","Bottom"].map(k=>parseFloat(s["border"+k+"Width"])>0 &&
        s["border"+k+"Color"]!=="rgba(0, 0, 0, 0)");
      if (!sides.some(Boolean)) continue;
      partial=true;
      const box=n.getBoundingClientRect();
      if (sides.every(Boolean) && members.every(m=>{
        const r=m.node.getBoundingClientRect();
        return n.contains(m.node) && r.top>=box.top-2 && r.bottom<=box.bottom+2 &&
          r.left>=box.left-2 && r.right<=box.right+2;
      })) {complete=true;break;}
    }
    if (!complete) flag(partial ? "FRAME_BREAK" : "FRAME_UNVERIFIED",members.at(-1).item,0);
  }
  if (body.length) {
    body.sort((a,b)=>a.size-b.size);
    const mid=Math.floor(body.length/2);
    const size=body.length%2 ? body[mid].size : (body[mid-1].size+body[mid].size)/2;
    for (const cap of captionsSeen) {
      if (cap.size>=size) flag("CAPTION_SIZE",cap.item,cap.size);
      if (cap.contrast && cap.contrast<4.5) flag("CAPTION_CONTRAST",cap.item,cap.size);
      if (expected.length && cap.color===body[mid].color) flag("CAPTION_COLOR",cap.item,cap.size);
    }
  }
  for (const {item,delta} of margins) if (Math.abs(delta)>12) flag("SIDE_MARGIN",item,delta);
  const head=paper.querySelector(".tn-board-head");
  const offset=head && visible(head) && head.textContent.trim() && root!==paper ?
    Math.max(0, root.getBoundingClientRect().top+scrollY) : 0;
  if (!count) flag("NO_CONTENT",0,0);
  else if (first-offset>innerHeight*.35) flag("LATE_START",1,first-offset);
  if (firstText!==null && firstText>=innerHeight) flag("LATE_TEXT",1,firstText,firstText);
  const overflow=Math.max(0,document.documentElement.scrollWidth-innerWidth);
  return {width:innerWidth,height:innerHeight,overflow,lines,
    visual:{count,total,notes,matched:matches.size,missing,frames:frames.size,pairRows,albums:albums.length},
    check:!!overflow || lines.some(n=>n!==1) || total>0};
}
