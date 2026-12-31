/* One page-local plan. Only trusted helpers are injected; manuscript data is passed as JSON. */
(() => {
  "use strict";
  const batch = () => XiumiBatch.open(location.hash);
  const at = (object, path) => path.reduce((node, key) => node[key], object);
  const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const require = (ok, code) => { if (!ok) throw Error(code); };
  let applied;

  function format(value, template, plan) {
    const old = document.createElement("template");
    old.innerHTML = template;
    const sample = old.content.querySelector("p");
    const span = sample?.querySelector("span");
    return value.paragraphs.map(({role, runs, gap}, index) => {
      const p = document.createElement("p");
      if (sample) p.style.cssText = sample.style.cssText;
      if (span && span.textContent === sample.textContent) {
        for (const key of ["fontSize", "fontFamily", "letterSpacing", "color", "lineHeight"])
          if (span.style[key]) p.style[key] = span.style[key];
      }
      p.style.fontWeight = "normal";
      if (plan.polish) {
        p.style.marginTop = index ? (gap ?? (role === "caption" ? 4 : 12)) + "px" : "0px";
        p.style.marginBottom = "0px";
        // Native wrapping keeps selectable text and adapts to the actual viewport.
        if (role === "body") p.style.textWrap = "pretty";
        if (role === "caption") p.style.textWrap = "balance";
        if (role === "heading") {
          p.style.textIndent = "0";
          p.style.textWrap = "balance";
          if (plan.polish.heading) p.style.color = plan.polish.heading;
        }
      }
      if (role === "body") {
        p.style.textIndent = "2em";
        if (plan.lineHeight) p.style.lineHeight = plan.lineHeight;
      }
      if (role === "caption") {
        p.style.textIndent = "0";
        // Use the surrounding body as the reference unless the template already
        // supplied a smaller dedicated caption size.
        const bodyPx = plan.rhythm?.bodyPx;
        if (bodyPx) {
          const dedicated = plan.dedicatedCaption && p.style.fontSize.endsWith("px") &&
            parseFloat(p.style.fontSize) < bodyPx;
          if (!dedicated) p.style.fontSize = Math.round(bodyPx * 9) / 10 + "px";
        } else if (!p.style.fontSize || !plan.dedicatedCaption) p.style.fontSize = "0.9em";
        // #777 falls just below 4.5:1 on white. Explicit and palette colors win.
        p.style.color = plan.captionColor || (plan.polish ? "#707070" : "#777");
        p.style.textAlign = "center";
      }
      for (const run of runs) {
        let html = XiumiBatch.escapeText(run.text).replace(/\r?\n/g, "<br>");
        if (run.bold === true) html = "<strong>" + html + "</strong>";
        if (run.href) {
          require(/^https?:\/\//i.test(run.href), "CHECK_LINK");
          html = '<a href="' + XiumiBatch.escapeText(run.href) + '">' + html + "</a>";
        }
        p.insertAdjacentHTML("beforeend", html);
      }
      if (/[a-z]/i.test(p.textContent)) p.style.wordBreak = "break-all";
      return p.outerHTML;
    }).join("");
  }

  function fill(target, slot, value, plan) {
    if (value === null) return;
    require(slot && slot.kind === value.kind, "SLOT_MISMATCH");
    if (value.kind === "image") {
      require(/^https?:\/\//i.test(value.url), "CHECK_IMAGE_URL");
      target.src = value.url;
    } else {
      target.text = format(value, target.text, plan);
    }
  }

  // Recognise native shapes, not article IDs or positions in a particular template.
  const shape = (node, type, ...keys) => node?._comp?.tplId === "paper-cp:" + type &&
    eq(Object.keys(node).filter(k => !k.startsWith("_")).sort(), keys);
  const single = node => shape(node, "layout/row1-r1c1", "col1") && Array.isArray(node.col1?.items);
  const textNode = node => shape(node, "header/1-txt-normal", "txt1") && typeof node.txt1?.text === "string";
  const photo = node => shape(node, "image/img-autowidth", "img1") && !!node.img1?.src;
  const twoCols = node => shape(node, "layout/row1-r1c2", "col1", "col2") &&
    [node.col1, node.col2].every(c => Array.isArray(c?.items) && c.items.length);
  const unwrap = node => shape(node, "layout/wrapper-flex", "col1") &&
    node.col1?.items?.length === 1 ? node.col1.items[0] : null;

  // Reuse only a single editable photo, never an entire column of mixed content.
  const available = node => node && !node.href && !node.link && !node._comp?.link && !node._comp?.href &&
    !node._comp?.$$tnEditingAttr?.locked && !node._comp?.$$tnEditingAttr?.hidden &&
    !node.action && !node._comp?.action;
  const plain = node => available(node) &&
    (!node._comp?.pose?.position || node._comp.pose.position === "static") &&
    (!node.constraint?.childLayout || node.constraint.childLayout === "static");

  function photoLeaf(item) {
    for (let depth=0; depth<=3 && plain(item); depth++) {
      if (photo(item)) {
        if (plain(item.img1) && Object.keys(item.img1).every(k =>
          ["type","src","style","clipPosition","constraint","canPopup"].includes(k))) return item;
        break;
      }
      if (!(single(item) || unwrap(item)) || !plain(item.col1) || item.col1.items.length !== 1) break;
      item = item.col1.items[0];
    }
    return null;
  }

  const pairRow = item => twoCols(item) && plain(item) && plain(item.col1) && plain(item.col2);
  // Only the native row and column structure survives. Sample offsets, art and text
  // must not follow a pair of new images into the article.
  function pairShell(item) {
    const comp = {...item._comp, style:{display:"flex",flexDirection:"row",flexWrap:"nowrap"}};
    if (comp.pose) {
      comp.pose = {...comp.pose};
      delete comp.pose.zIndex;
    }
    const column = c => ({...c, items:[], style:{flex:"0 0 auto", minWidth:"0px",
      boxSizing:"border-box", verticalAlign:"middle", alignSelf:"center"}});
    return {...item, _comp:comp, col1:column(item.col1), col2:column(item.col2)};
  }

  function equivalent(samples) {
    const signature = item => JSON.stringify(item,
      (k,v) => ["_$uuid","$$hashKey"].includes(k) ? undefined : v);
    return samples.length > 1 && new Set(samples.map(signature)).size === 1;
  }

  function sideHeading(group, slots) {
    const row = unwrap(group);
    if (!row || !plain(group) || !plain(group.col1) || !pairRow(row) ||
        row.col2.items.length !== 1 || !textNode(row.col2.items[0]) ||
        !/^(?:[6-9]\d(?:\.\d+)?|100)%$/.test(row.col2.style?.width || "") ||
        slots.length !== 3 || slots[2].kind !== "text" ||
        !slots.slice(0,2).every(s => {
          if (s.kind !== "image" || s.path[3] !== "col1") return false;
          let node = group;
          return s.path.every(key => available(node = node[key]));
        })) return false;
    const label = row.col2.items[0], sample = document.createElement("template");
    sample.innerHTML = label.txt1.text;
    return plain(label) && plain(label.txt1) && label.txt1.style?.textAlign === "center" &&
      slots[2].characters > 0 && slots[2].characters <= 42 && !/[。！？]/.test(slots[2].plain) &&
      !sample.content.querySelector("a,img") && !!sample.content.querySelector("strong,b");
  }

  function donorRow(group, side) {
    if (side) return unwrap(group);
    if (pairRow(group) && [group.col1,group.col2].every(c =>
        c.items.length === 1 && photoLeaf(c.items[0]))) return group;
    return null;
  }

  function candidates(group) {
    if (single(group)) {
      if (!plain(group) || !plain(group.col1)) return {unsafeFrame:true};
      const frameCandidates = {text:[], image:[], pair:[]};
      const info = {frameCandidates}, samples = [], shells = [], nested = [];
      group.col1.items.forEach((item, i) => {
        if (textNode(item) && plain(item) && plain(item.txt1)) frameCandidates.text.push(i);
        const leaf = photoLeaf(item);
        if (leaf) {
          frameCandidates.image.push(i);
          if (leaf !== item) nested.push(i);
          samples.push({...leaf, img1:{...leaf.img1, src:null}});
        } else if (photo(item)) info.unsafeImage = true;
        if (pairRow(item)) {
          frameCandidates.pair.push(i);
          shells.push(pairShell(item));
        }
      });
      if (frameCandidates.text.length) {
        if (nested.length) info.nestedImages = nested;
        if (equivalent(samples)) info.equivalentPhotos = true;
        if (equivalent(shells)) info.equivalentPairs = true;
        return info;
      }
    }
    const row = unwrap(group);
    if (shape(row, "layout/row1-r1c3", "col1", "col2", "col3") &&
        [row.col1, row.col3].every(side => side?.items?.length === 1 &&
          unwrap(side.items[0])?.img1?.src) &&
        row.col2?.items?.length === 1 && textNode(row.col2.items[0])) return {headingCandidate:true};
    return {};
  }

  function space(item, value, previous) {
    const role = v => v.paragraphs?.[0]?.role || v.kind;
    const gap = !previous ? 0 : value.gap !== undefined ? value.gap : role(value) === "caption" ? 4 :
      role(previous) === "caption" ? 16 : role(previous) === "body" && role(value) === "body" ? 12 :
      previous.kind !== "text" && value.kind !== "text" ? 8 : 14;
    Object.assign(item._comp.style ??= {}, {marginTop:gap+"px", marginBottom:"0px"});
  }

  function frameBody(group, block, plan, donor, borrowedPhoto) {
    const allowed = candidates(group).frameCandidates;
    const [t, i, pair] = block.frame;
    require(allowed?.text.includes(t) && (i === undefined || allowed.image.includes(i)) &&
      (pair === undefined || allowed.pair.includes(pair)), "FRAME_MISMATCH");
    const original = group.col1.items;
    const clone = index => XiumiBatch.cloneGroup(original[index]);
    const image = value => {
      require(i !== undefined || borrowedPhoto, "FRAME_IMAGE_MISSING");
      const item = XiumiBatch.cloneGroup(borrowedPhoto || photoLeaf(original[i]));
      fill(item.img1, {kind:"image"}, value, plan);
      item.img1.clipPosition = null;
      item.img1.style = {width:"100%", height:"auto", borderRadius:item.img1.style?.borderRadius || "0px"};
      Object.assign(item._comp.style ??= {}, {marginTop:"0px", marginBottom:"0px"});
      return item;
    };
    // Only an explicitly confirmed sample frame may have its inner content replaced.
    const result = [];
    for (const value of block.slots) {
      let item;
      if (value.kind === "pair") {
        require((pair !== undefined || donor) && value.images.length === 2, "FRAME_PAIR_MISSING");
        item = XiumiBatch.cloneGroup(pairShell(donor || original[pair]));
        [item.col1, item.col2].forEach((column, side) => {
          const left = value.leftWidth ?? 50;
          Object.assign(column.style, {width:(side ? 100-left : left)+"%", paddingLeft:side ? "4px" : "0px",
            paddingRight:side ? "0px" : "4px"});
          column.items = [image(value.images[side])];
        });
      } else if (value.kind === "image") {
        item = image(value);
      } else {
        item = clone(t);
        fill(item.txt1, {kind:"text"}, value, plan);
      }
      const caption = value.paragraphs?.[0]?.role === "caption";
      const gap = !result.length ? "0px" : caption ? "4px" : result.at(-1).col2 ? "8px" : "14px";
      Object.assign(item._comp.style ??= {}, {marginTop:gap, marginBottom:"0px"});
      if (plan.polish) space(item, value, block.slots[result.length-1]);
      result.push(item);
    }
    require(result.length, "EMPTY_FRAME");
    group.col1.items = result;
    return group;
  }

  function fitHeading(group, block) {
    require(candidates(group).headingCandidate, "HEADING_MISMATCH");
    const row = unwrap(group);
    for (const side of [row.col1, row.col3]) {
      (side.style ??= {}).width = "8%";
      (unwrap(side.items[0]).img1.style ??= {}).width = "100%";
    }
    Object.assign(row.col2.style ??= {}, {width:"84%", paddingLeft:"2px", paddingRight:"2px"});
    const label = row.col2.items[0].txt1;
    Object.assign(label.style ??= {}, {fontSize:block.headingSize, letterSpacing:"0.2px",
      lineHeight:"1.6", textAlign:"center"});
    const root = document.createElement("template");
    root.innerHTML = label.text;
    const p = root.content.querySelector("p");
    Object.assign(p.style, {fontSize:"inherit", letterSpacing:"inherit", lineHeight:"inherit",
      textIndent:"0", textAlign:"center", textWrap:"balance"});
    label.text = root.innerHTML;
  }

  function build(group, slots, block, plan, donor, borrowedPhoto) {
    if (block.frame) return frameBody(group, block, plan, donor, borrowedPhoto);
    if (!block.flow) {
      require(slots.length === block.slots.length, "SLOT_COUNT");
      slots.forEach((slot, i) => fill(at(group, slot.path), slot, block.slots[i], plan));
      if (block.headingSize) {
        fitHeading(group, block);
        if (plan.polish?.compact) {
          const row = unwrap(group);
          const width = plan.rhythm?.titleWidth || 88;
          for (const side of [row.col1, row.col3]) side.style.width = (100-width)/2+"%";
          row.col2.style.width = width+"%";
        }
      }
      return group;
    }
    // Expand only a contiguous series of single-slot siblings in the confirmed frame.
    // Keep ornaments outside this series. Never flatten nested/multi-column decorations.
    const proto = block.flow.map(i => slots[i]);
    const parent = proto[0]?.itemPath?.slice(0, -1);
    require(parent && proto[0].kind === "text" && proto[1]?.kind === "image" &&
      (!proto[2] || proto[2].kind === "text") && proto.every(s => s?.itemPath &&
        eq(s.itemPath.slice(0, -1), parent) && s.path.length === parent.length + 2), "FRAME_MISMATCH");
    const indices = proto.map(s => s.itemPath.at(-1));
    const first = Math.min(...indices);
    require(new Set(indices).size === indices.length && Math.max(...indices) - first + 1 === indices.length &&
      slots.length === proto.length, "FRAME_UNMAPPED");
    const children = at(group, parent);
    const items = block.slots.map((value, index) => {
      const slot = value.kind === "image" ? proto[1] :
        (value.paragraphs[0].role === "caption" && proto[2]) || proto[0];
      const item = XiumiBatch.cloneGroup(children[slot.itemPath.at(-1)]);
      require(item._comp?._$uuid, "FRAME_ITEM_INVALID");
      fill(item[slot.path.at(-1)], slot, value, slot === proto[2] ? {...plan, dedicatedCaption:true} : plan);
      if (plan.rhythm && value.kind === "image" && photo(item)) {
        item.img1.clipPosition = null;
        Object.assign(item.img1.style ??= {}, {width:"100%", height:"auto"});
      }
      if (plan.polish) space(item, value, block.slots[index-1]);
      return item;
    });
    children.splice(first, indices.length, ...items);
    return group;
  }

  function standaloneImage(group) {
    return photo(group) && photoLeaf(group) === group && !group.img1.clipPosition &&
      !group.img1.style?.backgroundImage && ["", "auto"].includes(group.img1.style?.height || "") &&
      ["", "100%"].includes(group.img1.style?.width || "");
  }

  function design(group, slots, root) {
    const text = slots.filter(s => s.kind === "text").sort((a,b) => b.characters-a.characters)[0];
    const styles = [group._comp?.style];
    let obj = group;
    for (const key of text?.path || []) {
      obj = obj[key];
      styles.push(obj?._comp?.style, obj?.style);
    }
    const border = styles.find(s => s?.border || s?.borderLeft || (s?.borderStyle && s.borderStyle !== "none"));
    const sample = document.createElement("template");
    if (text) sample.innerHTML = obj.text;
    const p = sample.content.querySelector("p");
    styles.push(p?.style);
    const span = p?.querySelector("span");
    if (span && span.textContent === p.textContent) styles.push(span.style);
    const get = key => styles.map(s => s?.[key]).filter(Boolean).at(-1);
    const leading = Number(get("lineHeight"));
    const paint = styles.filter(s => s?.backgroundColor || s?.background).at(-1);
    const background = get("backgroundImage") && get("backgroundImage") !== "none"
      ? null : paint?.backgroundColor || paint?.background;
    const line = String(border?.border || border?.borderLeft || "");
    // Read a width only when a unique paragraph matches this text sample.
    const matches = [...(root?.querySelectorAll("p") || [])].filter(el =>
      el.textContent.trim() && el.textContent.trim() === p?.textContent.trim());
    const para = matches.length === 1 && matches[0];
    const fraction = para && root.clientWidth ? para.clientWidth/root.clientWidth : 0;
    const metrics = fraction > 0 && fraction <= 1 ? {
      widthRatio:Math.round(fraction*100)/100, fontPx:parseFloat(getComputedStyle(para).fontSize)
    } : {};
    return {...metrics, ink:get("color"), background, bordered:!!border && !/^(none|0px)/.test(line),
      standaloneImage:standaloneImage(group),
      border:border?.borderColor || line.match(/#[a-f0-9]{3,8}|rgb\([^)]+\)/i)?.[0],
      leading:leading >= 1.6 && leading <= 2.1 ? String(leading) : null,
      protected:!!sample.content.textContent.match(/微信公众号|终审[：:]|扫码关注|责编[：:]/) || slots.some(s => /微信公众号|终审[：:]|扫码关注|责编[：:]/.test(s.plain || "")),
      review:!text || slots.some(s => s.kind === "image" && !s.itemPath)};
  }

  async function inventory() {
    const b = batch();
    const nodes = b.snapshot();
    const roots = document.querySelectorAll(".tn-paper-document-root .tn-comp-top-level");
    const groups = b.describe().map((g, i) => {
      const options = candidates(nodes[i]), style = design(nodes[i], g.slots, roots[i]);
      if (sideHeading(nodes[i], g.slots)) options.sideHeading = true;
      if (!style.protected && donorRow(nodes[i], options.sideHeading)) options.pairSource = true;
      if (options.pairSource || options.nestedImages || options.equivalentPairs) style.review = true;
      return {...g, candidates:options, design:style};
    });
    return {fingerprint: await b.fingerprint(), groups};
  }

  async function compose(plan) {
    require(!applied, "ALREADY_APPLIED");
    const b = batch();
    require(eq(await b.fingerprint(), plan.fingerprint), "STALE_DRAFT");
    const slots = b.describe();
    const [start, count] = plan.replace;
    require(start + count <= slots.length, "INVALID_RANGE");
    const groups = plan.blocks.map(block => {
      let donor, borrowedPhoto;
      const pic = block.imageSource;
      if (pic !== undefined) {
        require(Number.isInteger(pic) && block.frame?.length === 1 && pic !== block.source &&
          [pic,block.source].every(i => i >= start && i < start+count) &&
          slots[block.source].slots.every(s=>s.kind==="text"), "IMAGE_SOURCE");
        borrowedPhoto = b.clone(pic);
        require(standaloneImage(borrowedPhoto), "IMAGE_SOURCE");
      }
      const source = block.pairSource;
      if (source !== undefined) {
        require(Number.isInteger(source) && block.frame?.length === (borrowedPhoto ? 1 : 2) && source !== block.source &&
          [source,block.source].every(i => i >= start && i < start+count), "PAIR_SOURCE");
        const sample = b.clone(source);
        donor = donorRow(sample, sideHeading(sample, slots[source].slots));
        require(donor, "PAIR_SOURCE");
      }
      return build(b.clone(block.source), slots[block.source].slots, block, plan, donor, borrowedPhoto);
    });
    if (plan.rhythm) {
      // Keep the first outer edge and complex offsets used by layered decorations.
      const simple = s => typeof s === "object" && !s.margin && !s.transform && !s.position &&
        [s.marginTop, s.marginBottom].every(v => !v || /^(?:0|\d+(?:\.\d+)?px)$/.test(v));
      const styles = groups.map(g => g._comp.style ??= {});
      for (let i = 1; i < groups.length; i++) {
        const gap = plan.blocks[i].slots.find(Boolean)?.gap;
        if (gap === undefined || !simple(styles[i-1]) || !simple(styles[i])) continue;
        styles[i-1].marginBottom = "0px";
        styles[i].marginTop = gap+"px";
      }
      if (plan.rhythm.tail && start + count === slots.length && simple(styles.at(-1)))
        styles.at(-1).marginBottom = plan.rhythm.tail+"px";
    }
    // All groups are detached clones until the one guarded canvas update.
    const changes = b.apply(start, count, groups);
    applied = b;
    return changes;
  }

  function rollback() {
    require(applied, "NOT_APPLIED");
    const result = applied.rollback();
    applied = undefined;
    return result;
  }

  // Patch only reviewed native clones. No replacement HTML, source text or URLs from callers.
  let lastRepair;
  async function repair({fingerprint, changes, apply}) {
    const b = batch();
    require(eq(await b.fingerprint(),fingerprint), "STALE_DRAFT");
    const descriptions = b.describe(), pending = new Map(), edits = [];
    for (const {group,part,role,style} of changes) {
      if (!pending.has(group)) pending.set(group,b.clone(group));
      const copy=pending.get(group), cells=[];
      for (const slot of descriptions[group].slots) {
        const cell=at(copy,slot.path);
        if (slot.kind==="image") cells.push({slot,cell});
        else {
          const tpl=document.createElement("template");
          tpl.innerHTML=cell.text;
          const paragraphs=tpl.content.querySelectorAll("p");
          require(paragraphs.length && !tpl.content.querySelector("script,iframe,img"),"REPAIR_COMPLEX");
          paragraphs.forEach((p,i)=>cells.push({slot,cell,p,tpl,i}));
        }
      }
      const target=cells[part];
      require(target && (role==="image") === (target.slot.kind==="image"),"REPAIR_LOCATION");
      const {slot,p,tpl,cell,i}=target;
      const item=slot.itemPath ? at(copy,slot.itemPath) : copy;
      const set=(obj,key,v) => {
        const old=obj[key] || "";
        if (old===v) return;
        obj[key]=v;
        require(obj[key]!==old, "REPAIR_STYLE");
        edits.push({group,part,key,before:old,after:obj[key]});
      };
      let editText=false;
      for (const [name,value] of Object.entries(style)) {
        if (name==="group_before" || name==="group_after" || name==="gap") {
          require(Number.isInteger(value) && value>=0 && value<=48,"REPAIR_GAP");
          const key=name==="group_after" ? "marginBottom" : "marginTop";
          const component=name==="gap" ? item : copy;
          if (name==="gap" && i>0) {
            set(p.style,key,value+"px"); editText=true;
          } else {
            require(component?._comp && (name!=="gap" ||
              cells.filter(c=>eq(c.slot.itemPath || [],slot.itemPath || []) && !c.i).length===1),
              "REPAIR_SHARED_GAP");
            const css=component._comp.style ??= {};
            require(!css.transform && !css.position && !css.margin &&
              (!css[key] || /^(?:0|\d+(?:\.\d+)?px)$/.test(css[key])),"REPAIR_OFFSET");
            set(css,key,value+"px");
          }
        } else if (name==="heading_width") {
          require(role==="heading" && candidates(copy).headingCandidate &&
            [84,88,92].includes(value),"REPAIR_HEADING");
          const row=unwrap(copy);
          for (const side of [row.col1,row.col3]) set(side.style ??= {},"width",(100-value)/2+"%");
          set(row.col2.style ??= {},"width",value+"%");
        } else if (name==="natural") {
          require(role==="image" && value===true && photo(item) && item.img1===cell, "REPAIR_IMAGE");
          if (cell.clipPosition!=null) {
            cell.clipPosition=null;
            edits.push({group,part,key:"clipPosition",before:"crop",after:"natural"});
          }
          set(cell.style ??= {},"width","100%");
          set(cell.style,"height","auto");
        } else if (name==="wrap") {
          require(p && ["heading","body","caption"].includes(role) && ["balance","pretty","wrap"].includes(value),
            "REPAIR_WRAP");
          set(p.style,"textWrap",value); editText=true;
        } else if (name==="caption_px" || name==="caption_color") {
          require(role==="caption" && p && (name==="caption_px" ?
            Number.isFinite(value) && value>=8 && value<=36 : /^#[0-9a-f]{6}$/i.test(value)),
            "REPAIR_CAPTION");
          set(p.style,name==="caption_px" ? "fontSize" : "color",name==="caption_px" ? value+"px" : value);
          editText=true;
        } else throw Error("REPAIR_UNKNOWN");
      }
      if (editText) cell.text=tpl.innerHTML;
    }
    require(edits.length,"REPAIR_NO_CHANGE");
    if (apply===true) {
      b.batch([...pending].map(([start,clone])=>({start,removeCount:1,groups:[clone]})));
      lastRepair=b;
    }
    return {edits,groups:[...pending.keys()]};
  }

  function undoRepair() {
    require(lastRepair,"NO_REPAIR");
    const result=lastRepair.rollback();
    lastRepair=undefined;
    return result;
  }

  const school = "华中科技大学光学与电子信息学院";
  function signatures(html, names) {
    const root = document.createElement("template");
    root.innerHTML = html;
    const text = root.content.textContent.replace(/\s/g, "");
    require(text.includes(school) && text.includes("微信公众号"), "FOOTER_IDENTITY");
    const roles = new Map();
    for (const line of root.content.querySelectorAll("p,section,div")) {
      if (line.querySelector("p,section,div")) continue;
      const label = line.textContent.trim().match(/^([^：:]{1,12})[：:]/)?.[1]?.trim();
      if (!label || label === "微信公众号") continue;
      require(!roles.has(label) && !line.querySelector("a,img"), "FOOTER_COMPLEX");
      roles.set(label, line);
    }
    require(["排版", "审核", "终审"].every(k => roles.has(k)), "FOOTER_FIELDS");
    for (const label of Object.keys(names)) {
      require(/^[\u3400-\u9fff]{1,10}$/.test(label) && label !== "微信公众号" &&
        typeof names[label] === "string", "INVALID_ROLE");
      if (!roles.has(label)) {
        const line = roles.get("审核").cloneNode(true);
        roles.get(label === "责编" ? "终审" : "排版").before(line);
        roles.set(label, line);
      }
    }
    for (const [label, line] of roles) {
      const span = line.querySelector("span")?.cloneNode(false);
      const value = label + "：" + (names[label] || "");
      if (span) span.textContent = value;
      line.replaceChildren(span || value);
    }
    return root.innerHTML;
  }

  function mark() {
    // Clicking the next favorite toggles _comp.$$tnEditingAttr.selected asynchronously.
    // Ignore only that UI flag here. Do not change the draft or its save fingerprint.
    const strip = item => JSON.stringify(item, (key, value) => {
      if (key === "$$hashKey") return undefined;
      if (key !== "_comp" || !value?.$$tnEditingAttr ||
          typeof value.$$tnEditingAttr.selected !== "boolean") return value;
      const {selected, ...rest} = value.$$tnEditingAttr;
      return {...value, $$tnEditingAttr: Object.keys(rest).length ? rest : undefined};
    });
    let before = batch().snapshot().map(strip);
    const inserted = [];
    const check = () => {
      const b = batch();
      require(eq(before, b.snapshot().map(strip)), "STALE_DRAFT");
      return b;
    };
    return {
      check: () => { check(); return before.length; },
      added: () => {
        const after = batch().snapshot().map(strip);
        let index = 0;
        while (index < before.length && before[index] === after[index]) index++;
        require(after.length === before.length + 1 &&
          eq(before.slice(index), after.slice(index + 1)), "FAVORITE_INSERT_UNCONFIRMED");
        inserted.forEach((x, i) => { if (x >= index) inserted[i]++; });
        inserted.push(index);
        before = after;
        return index;
      },
      finish: ({names, cardPath, existing}) => {
        const b = check();
        const indices = existing || inserted;
        require(indices.length === 2, "FOOTER_INCOMPLETE");
        const [footer, card] = indices.map(i => b.clone(i));
        require(footer.txt1?.text && card.img1?.src &&
          new URL(card.img1.src, location.href).pathname === cardPath, "FAVORITE_MISMATCH");
        footer.txt1.text = signatures(footer.txt1.text, names);
        b.footer(indices, [footer, card]);
        applied = b;
        return {roles: Object.keys(names), tail: before.length - 2};
      }
    };
  }

  let favorites;
  globalThis.XiumiPlan = Object.freeze({
    inventory, compose, rollback, repair, undoRepair,
    footerStart: () => {
      favorites = mark();
      return favorites.check();
    },
    footerCheck: () => favorites.check(),
    footerAdded: () => favorites.added(),
    footerFinish: options => favorites.finish(options),
    checkSignature: ({html, names}) => signatures(html, names).includes("终审："),
  });
})();
