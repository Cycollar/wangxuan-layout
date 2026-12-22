async ({headings, captions}) => {
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const paper = document.querySelector(".tn-reader-paper");
  const root = paper.querySelector(".tn-board-body") || paper;
  const ps = [...paper.querySelectorAll("p")];
  const roles = new Map();
  let cursor = 0;
  const lines = headings.map(text => {
    const index = ps.findIndex((p, i) => i >= cursor && p.textContent.trim() === text.trim());
    if (index < 0) return null;
    cursor = index + 1;
    roles.set(ps[index], "heading");
    const range = document.createRange();
    range.selectNodeContents(ps[index]);
    const rects = [...range.getClientRects()].filter(r => r.width > 0);
    return new Set(rects.map(r => Math.round(r.top))).size;
  });
  const overflow = Math.max(0, document.documentElement.scrollWidth - innerWidth);
  // Read layout only. Ignore tiny ornaments, blank paragraphs, and off-axis slides.
  const notes = [], labels = new Set(captions);
  let total = 0, previous = null, first = null, firstText = null, count = 0;
  function flag(code, item, px) {
    total++;
    if (notes.length < 20) notes.push({code, item, px:Math.round(px)});
  }
  const bodySizes = [], captionSizes = [];
  for (const node of root.querySelectorAll("p,img")) {
    const photo = node.tagName === "IMG";
    const text = photo ? "" : node.textContent.trim();
    if (!photo && !text) continue;
    const r = node.getBoundingClientRect();
    if (!r.width || !r.height || r.left >= innerWidth || r.right <= 0 ||
        (photo && (r.width < innerWidth * 0.26 || r.height < 48))) continue;
    const role = photo ? "image" : roles.get(node) || (labels.has(text) ? "caption" : "body");
    const top = r.top + scrollY;
    count++;
    if (labels.size && role === "body" && text.length >= 30)
      bodySizes.push(parseFloat(getComputedStyle(node).fontSize));
    if (role === "caption") captionSizes.push([count, parseFloat(getComputedStyle(node).fontSize)]);
    if (first === null) first = top;
    if (!photo && firstText === null) firstText = top;
    if (role === "body" && r.height > innerHeight * 0.7 && text.length > 100)
      flag("DENSE_TEXT", count, r.height);
    // Pictures on the same row form one vertical unit, including unequal heights.
    if (previous && photo && previous.role === "image" && Math.abs(previous.top - top) < 5) {
      previous.bottom = Math.max(previous.bottom, r.bottom + scrollY);
      continue;
    }
    if (previous) {
      const gap = top - previous.bottom;
      const imageText = photo !== (previous.role === "image");
      if (gap < -4) flag("OVERLAP", count, gap);
      else if (role === "caption" && previous.role === "image" && gap > 14)
        flag("CAPTION_GAP", count, gap);
      else if (gap > (role === "heading" || previous.role === "heading" ? 64 : 44))
        flag("LARGE_GAP", count, gap);
      else if (imageText && gap >= 0 && gap < 3) flag("TIGHT_IMAGE", count, gap);
    }
    previous = {role, top, bottom:r.bottom + scrollY};
  }
  if (bodySizes.length) {
    bodySizes.sort((a,b) => a-b);
    const mid = Math.floor(bodySizes.length / 2);
    const bodySize = bodySizes.length % 2 ? bodySizes[mid] : (bodySizes[mid-1] + bodySizes[mid]) / 2;
    for (const [item, size] of captionSizes)
      if (size >= bodySize) flag("CAPTION_SIZE", item, size);
  }
  if (!count) flag("NO_CONTENT", 0, 0);
  else if (first > innerHeight * 0.35) flag("LATE_START", 1, first);
  if (firstText !== null && firstText >= innerHeight) flag("LATE_TEXT", 1, firstText);
  return {width:innerWidth, overflow, lines, visual:{count, total, notes},
          check:!!overflow || lines.some(n => n !== 1) || total > 0};
}
