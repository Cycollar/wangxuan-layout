// Read only the composed range. Return group numbers and issues, never article text.
async (groups, {start, rows, lineHeight}) => {
  const imageKey = __IMAGE_KEY__;
  const selected = groups.slice(start, start + rows.length);
  const issues = [], warnings = [], headings = [];
  let paragraphs = 0, pictures = 0, bold = 0;
  const styles = new Set();
  const note = (list, group, item, code) => list.push({group, item, code});

  // Allow pending images and fonts to settle together. Broken URLs remain visible in the report.
  const loaded = selected.flatMap(group => [...group.querySelectorAll("img")])
    .filter(img => !img.complete).map(img => img.decode());
  await Promise.race([Promise.allSettled([...loaded, document.fonts.ready]),
    new Promise(resolve => setTimeout(resolve, 4000))]);

  function read(p) {
    let ink;
    const runs = [];
    const walk = node => {
      if (node.nodeType === Node.TEXT_NODE || node.nodeName === "BR") {
        const el = node.parentElement;
        const text = node.nodeName === "BR" ? "\n" : node.textContent;
        const css = getComputedStyle(el);
        const bold = +css.fontWeight >= 600;
        const href = el.closest("a")?.getAttribute("href") || null;
        if (!ink && text.trim() && !href)
          ink = {size:parseFloat(css.fontSize), color:css.color};
        if (text) runs.push({text, bold, href});
      } else node.childNodes.forEach(walk);
    };
    walk(p);
    return {runs, ink};
  }

  function merged(runs) {
    const output = [];
    for (const run of runs) {
      const prev = output.at(-1);
      if (prev && prev.bold === !!run.bold && prev.href === (run.href || null)) prev.text += run.text;
      else if (run.text) output.push({text:run.text, bold:!!run.bold, href:run.href || null});
    }
    return JSON.stringify(output);
  }

  function checkHeading(group, p) {
    // Use the current rendered text and relative column widths. No test insertion or preview.
    let fraction = 1;
    for (let node = p; node && node !== group; node = node.parentElement) {
      if (node.style.width.endsWith("%")) fraction *= parseFloat(node.style.width) / 100;
    }
    const walker = document.createTreeWalker(p, NodeFilter.SHOW_TEXT);
    const r = document.createRange();
    let width = 0, node;
    while ((node = walker.nextNode())) {
      r.selectNodeContents(node);
      for (const box of r.getClientRects()) width += box.width;
    }
    // The desktop editing desk scales the canvas with a changing CSS transform.
    // Range rectangles are scaled whereas clientWidth and the reader are in CSS pixels.
    const scale = p.getBoundingClientRect().width / p.offsetWidth;
    if (scale > 0 && Number.isFinite(scale)) width /= scale;
    // Xiumi's phone reader reserves 16px on either side. Report estimates, never rewrite.
    const available = Math.floor(p.clientWidth - Math.max(0, group.clientWidth - 288) * fraction);
    return {width:Math.ceil(width), available, wrapRisk:width > available};
  }

  rows.forEach((expected, index) => {
    const group = selected[index], id = start + index;
    if (!group) return note(issues, id, -1, "MISSING_GROUP");
    const nodes = [...group.querySelectorAll("p,img")].filter(e =>
      e.tagName !== "P" || !e.querySelector("img") || e.textContent.trim());
    if (nodes.length !== expected.length) note(issues, id, -1, "ITEM_COUNT");
    // Compare against nearby body text inside this component, never a heading,
    // hyperlink, template ornament or text from an unrelated frame.
    const body = [], captions = [];
    expected.forEach((value, item) => {
      const e = nodes[item];
      const issue = code => note(issues, id, item, code);
      if (!e || (e.tagName === "IMG") !== (value.kind === "image")) return issue("ORDER");
      if (value.decoration) return;
      if (value.kind === "image") {
        pictures++;
        if (!e.complete || !e.naturalWidth) issue("IMAGE_UNLOADED");
        if (!e.closest(".tn-cell-image")) issue("IMAGE_EDIT");
        if (imageKey(e.src) !== imageKey(value.url)) issue("IMAGE_SOURCE");
        return;
      }
      paragraphs++;
      const {runs, ink} = read(e), text = value.runs.map(r => r.text).join("");
      if (ink && value.role === "body") body.push({item, ...ink});
      if (ink && value.role === "caption") captions.push({item, ...ink});
      bold += value.runs.filter(r => r.bold).length;
      if (runs.map(r => r.text).join("") !== text) issue("TEXT");
      else if (merged(runs) !== merged(value.runs)) issue("BOLD_OR_LINK");
      if (!e.isContentEditable) issue("TEXT_EDIT");
      const css = getComputedStyle(e);
      const size = parseFloat(css.fontSize), line = parseFloat(css.lineHeight);
      if (/[a-z]/i.test(text) && css.wordBreak !== "break-all") issue("WORD_BREAK");
      if (value.role === "body") {
        if (Math.abs(parseFloat(css.textIndent) - 2 * size) > 0.5) issue("INDENT");
        if (lineHeight && Number.isFinite(+lineHeight) && Math.abs(line - size * +lineHeight) > 0.5)
          issue("LINE_HEIGHT");
        styles.add(css.fontSize + "/" + css.lineHeight);
      }
      if (value.role === "heading") {
        const m = checkHeading(group, e);
        headings.push({group:id, item, ...m});
        if (m.wrapRisk) note(warnings, id, item, "NARROW_HEADING");
      }
    });
    let b = 0;
    for (const cap of captions) {
      if (!body.length) break;
      while (b+1 < body.length && body[b+1].item <= cap.item) b++;
      const reference = body[b];
      if (cap.size >= reference.size) note(warnings, id, cap.item, "CAPTION_SIZE");
      if (cap.color === reference.color) note(warnings, id, cap.item, "CAPTION_COLOR");
    }
  });
  if (styles.size > 1) note(warnings, -1, -1, "BODY_STYLES");
  return {groups:selected.length, paragraphs, pictures, bold, bodyStyles:[...styles], headings, issues, warnings};
}
