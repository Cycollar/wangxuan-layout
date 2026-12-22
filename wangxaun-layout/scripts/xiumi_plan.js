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
    return value.paragraphs.map(({role, runs}, index) => {
      const p = document.createElement("p");
      if (sample) p.style.cssText = sample.style.cssText;
      if (span && span.textContent === sample.textContent) {
        for (const key of ["fontSize", "fontFamily", "letterSpacing", "color", "lineHeight"])
          if (span.style[key]) p.style[key] = span.style[key];
      }
      p.style.fontWeight = "normal";
      if (plan.polish) {
        p.style.marginTop = index ? (role === "caption" ? "4px" : "12px") : "0px";
        p.style.marginBottom = "0px";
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
        if (!p.style.fontSize || !plan.dedicatedCaption) p.style.fontSize = "0.9em";
        p.style.color = plan.captionColor || "#777";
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

  function candidates(group) {
    if (single(group)) {
      const frameCandidates = {text:[], image:[], pair:[]};
      group.col1.items.forEach((item, i) => {
        if (textNode(item)) frameCandidates.text.push(i);
        if (photo(item)) frameCandidates.image.push(i);
        if (twoCols(item)) frameCandidates.pair.push(i);
      });
      if (frameCandidates.text.length) return {frameCandidates};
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
    const gap = !previous ? 0 : role(value) === "caption" ? 4 :
      role(previous) === "caption" ? 16 : role(previous) === "body" && role(value) === "body" ? 12 :
      previous.kind !== "text" && value.kind !== "text" ? 8 : 14;
    Object.assign(item._comp.style ??= {}, {marginTop:gap+"px", marginBottom:"0px"});
  }

  function frameBody(group, block, plan) {
    const allowed = candidates(group).frameCandidates;
    const [t, i, pair] = block.frame;
    require(allowed?.text.includes(t) && (i === undefined || allowed.image.includes(i)) &&
      (pair === undefined || allowed.pair.includes(pair)), "FRAME_MISMATCH");
    const original = group.col1.items;
    const clone = index => XiumiBatch.cloneGroup(original[index]);
    const image = value => {
      require(i !== undefined, "FRAME_IMAGE_MISSING");
      const item = clone(i);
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
        require(pair !== undefined && value.images.length === 2, "FRAME_PAIR_MISSING");
        item = clone(pair);
        [item.col1, item.col2].forEach((column, side) => {
          Object.assign(column.style ??= {}, {width:"50%", paddingLeft:side ? "4px" : "0px",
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

  function build(group, slots, block, plan) {
    if (block.frame) return frameBody(group, block, plan);
    if (!block.flow) {
      require(slots.length === block.slots.length, "SLOT_COUNT");
      slots.forEach((slot, i) => fill(at(group, slot.path), slot, block.slots[i], plan));
      if (block.headingSize) {
        fitHeading(group, block);
        if (plan.polish?.compact) {
          const row = unwrap(group);
          for (const side of [row.col1, row.col3]) side.style.width = "6%";
          row.col2.style.width = "88%";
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
      if (plan.polish) space(item, value, block.slots[index-1]);
      return item;
    });
    children.splice(first, indices.length, ...items);
    return group;
  }

  function design(group, slots) {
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
    return {ink:get("color"), background, bordered:!!border && !/^(none|0px)/.test(line),
      border:border?.borderColor || line.match(/#[a-f0-9]{3,8}|rgb\([^)]+\)/i)?.[0],
      leading:leading >= 1.6 && leading <= 2.1 ? String(leading) : null,
      protected:!!sample.content.textContent.match(/微信公众号|终审[：:]|扫码关注|责编[：:]/) || slots.some(s => /微信公众号|终审[：:]|扫码关注|责编[：:]/.test(s.plain || "")),
      review:!text || slots.some(s => s.kind === "image" && !s.itemPath)};
  }

  async function inventory() {
    const b = batch();
    const nodes = b.snapshot();
    const groups = b.describe().map((g, i) => ({...g, candidates:candidates(nodes[i]), design:design(nodes[i], g.slots)}));
    return {fingerprint: await b.fingerprint(), groups};
  }

  async function compose(plan) {
    require(!applied, "ALREADY_APPLIED");
    const b = batch();
    require(eq(await b.fingerprint(), plan.fingerprint), "STALE_DRAFT");
    const slots = b.describe();
    const [start, count] = plan.replace;
    require(start + count <= slots.length, "INVALID_RANGE");
    const groups = plan.blocks.map(block =>
      build(b.clone(block.source), slots[block.source].slots, block, plan));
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
    inventory, compose, rollback,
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
