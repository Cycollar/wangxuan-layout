// Read only the active native layer. Do not send the model or its HTML to an external service.
(async () => {
  const b=XiumiBatch.open(location.hash), items=b.snapshot(), slots=[];
  const tmpl=document.createElement("template");
  const groups=b.describe();
  const data=angular.element(document.querySelector(".tn-editing-desk")).scope().deskCtrl.showData;
  const pathAt=(value,path)=>path.reduce((v,k)=>v[k],value);
  let footer=false;
  for (const g of groups) {
    const raw=items[g.index];
    let part=0;
    const content=g.slots.filter(s=>s.kind==="text").map(s=>pathAt(raw,s.path).text).join("");
    tmpl.innerHTML=content;
    const visible=tmpl.content.textContent;
    if (/终审\s*[：:｜|]/.test(visible) || /审核\s*[：:｜|]/.test(visible) &&
        /排版\s*[：:｜|]|微信公众号/.test(visible)) footer=true;
    for (const slot of g.slots) {
      const cell=pathAt(raw,slot.path);
      const point={group:g.index,slot:slot.index,path:slot.path,part,footer};
      if (slot.kind==="image") {
        slots.push({...point,kind:"IMG",value:cell.src,cropped:!!cell.clipPosition});
        part++;
        continue;
      }
      tmpl.innerHTML=cell.text;
      const fragment=tmpl.content;
      const paragraphs=[...fragment.querySelectorAll("p")];
      const lines=paragraphs.map(p=>p.textContent);
      const linked=!!fragment.querySelector("a") || slot.path.some((_,i)=>{
        const host=pathAt(raw,slot.path.slice(0,i+1));
        return !!host?.link || !!host?._comp?.link;
      }) || !!raw._comp?.link;
      const bold=!!fragment.querySelector("strong,b") ||
        [...fragment.querySelectorAll("[style]")].some(e=>/^(?:bold|[6-9]00)$/.test(e.style.fontWeight));
      const plain=paragraphs.length===1 && !linked && !bold && paragraphs[0].childNodes.length===1 &&
        paragraphs[0].firstChild.nodeType===Node.TEXT_NODE && fragment.childNodes.length===1;
      slots.push({...point,kind:"TXT",value:fragment.textContent,lines,linked,bold,plain});
      part+=paragraphs.length;
      // Leave all rich text intact. Moving a bold boundary can preserve the flattened text.
      if (plain) {
        paragraphs[0].firstChild.data="·";
        cell.text=tmpl.innerHTML;
      }
    }
  }
  const stable=JSON.stringify({items,cover:data.cover,
    covers:[data.wxcover_1_1,data.wxcover_235_1,data.wxcrop_cover_1_1,data.wxcrop_cover_235_1]},
    (key,val)=>{
      if (["$$hashKey","_$uuid"].includes(key)) return undefined;
      if (key==="_comp" && val) {
        const front=val._viewport?._FRONTVIEW;
        if (typeof front==="string" && /^b\d+:[\da-f:]+$/.test(front)) delete val._viewport._FRONTVIEW;
        if (typeof val.$$tnEditingAttr?.selected==="boolean") {
          delete val.$$tnEditingAttr.selected;
          if (!Object.keys(val.$$tnEditingAttr).length) delete val.$$tnEditingAttr;
        }
      }
      if (!val || typeof val!=="object" || Array.isArray(val)) return val;
      return Object.fromEntries(Object.keys(val).sort().map(k=>[k,val[k]]));
    });
  const bytes=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(stable));
  const structure=Array.from(new Uint8Array(bytes),n=>n.toString(16).padStart(2,"0")).join("");
  return {draft:location.hash,title:data.title,desc:data.desc||"",fingerprint:await b.fingerprint(),
    slots,groups:groups.length,templates:groups.map(g=>g.template),structure};
})()
