async ({rows, brief}) => {
  const sheet = document.createElement("div");
  sheet.id = "xiumi-member-sheet";
  sheet.style.cssText = "position:absolute;left:0;top:0;z-index:2147483647;width:1240px;background:#edf2f6";
  const root = sheet.attachShadow({mode: "open"});
  const style = document.createElement("style");
  style.textContent = [
    "main{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;padding:12px}",
    "article{min-width:0;background:white;padding:8px;font:14px/20px 'Microsoft YaHei',sans-serif;color:#132e44}",
    "img{display:block;width:100%;height:280px;object-fit:contain;margin:0 auto 6px}",
    "b{float:left;background:#184563;color:white;padding:2px 6px;margin-right:6px}",
    "div{height:44px;overflow:hidden;text-align:left;overflow-wrap:anywhere;text-wrap:balance}"
  ].join("\n");
  const grid = document.createElement("main");
  root.append(style);
  if (brief.type) {
    const header = document.createElement("header");
    header.style.cssText = "padding:12px 16px 0;color:#184563;font:16px/24px Microsoft YaHei,sans-serif";
    const {横, 竖, 方} = brief.photos;
    header.textContent = [brief.type, brief.style, brief.sections + " 个分节标题",
      "横 " + 横 + " / 竖 " + 竖 + " / 方 " + 方, ...brief.needs].join("  ·  ");
    root.append(header);
  }
  root.append(grid);
  document.body.appendChild(sheet);
  const ready = rows.map(async ({title, cover}, index) => {
    const src = cover.match(/^url\(["']?(.*?)["']?\)$/)?.[1] || cover;
    const item = document.createElement("article");
    const img = document.createElement("img");
    const label = document.createElement("div");
    const id = document.createElement("b");
    id.textContent = String(index + 1).padStart(2, "0");
    label.append(id, document.createTextNode(title));
    item.append(img, label);
    const hints = brief.titleHints?.[index + 1];
    if (hints) {
      const note = document.createElement("small");
      note.style.cssText = "display:block;color:#146851;line-height:20px;text-wrap:balance";
      note.textContent = "名称线索 · " + hints.join("·");
      item.append(note);
    }
    grid.append(item);
    img.src = src;
    await img.decode();
  });
  await Promise.race([
    Promise.all(ready),
    new Promise((_, reject) => setTimeout(() => reject(Error("COVER_TIMEOUT")), 8000))
  ]);
}
