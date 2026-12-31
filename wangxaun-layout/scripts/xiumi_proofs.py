"""Numbered local review sheets. Never change source files or the original phone captures."""

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from itertools import islice
from math import ceil
from pathlib import Path
from uuid import uuid4


def cover_proof(browser, path, cache):
    """Compare both center crops in a disposable offline context, never in the editor."""
    from playwright.sync_api import Error
    from xiumi_plan import photo_size

    # The browser measures the oriented image after decoding it. Reading PNG EXIF
    # here can otherwise force a second full decode even with no orientation tag.
    if not path.is_file() or not photo_size(path, orient=False):
        raise ValueError("COVER_IMAGE 请核对本地封面图片")
    output = cache / f"cover-{uuid4().hex[:8]}.png"
    html = Path(__file__).with_name("xiumi_cover.html").read_text(encoding="utf-8")
    with browser.new_context(offline=True, service_workers="block",
                             viewport={"width":1281, "height":480}) as context:
        page = context.new_page()
        try:
            page.set_content(html)
            page.locator("input").set_input_files(path)
            report = page.evaluate("""async () => {
              const url = URL.createObjectURL(document.querySelector('input').files[0]);
              const images = [...document.images];
              for (const img of images) img.src = url;
              await Promise.all(images.map(img => img.decode()));
              const [original, ...crops] = images;
              const w=original.naturalWidth, h=original.naturalHeight, report={size:[w,h]};
              const label = img => img.closest('figure').querySelector('small');
              label(original).textContent = w+' × '+h+' px';
              for (const img of crops) {
                const scale=(img.clientWidth/img.clientHeight)/(w/h);
                const pct=Math.round((1-Math.min(scale,1/scale))*500)/10;
                const axis=pct===0 ? 'none' : scale<1 ? 'horizontal' : 'vertical';
                report[img.id]={axis,percentPerEdge:pct};
                label(img).textContent = pct===0 ? '完整显示' :
                  (scale<1 ? '左右' : '上下')+'各裁去约 '+pct+'%';
              }
              return report;
            }""")
            page.locator("body").screenshot(path=output, animations="disabled")
        except Error as exc:
            raise RuntimeError("COVER_PREVIEW 请核对图片格式并手动检查裁切") from exc
    return {**report, "preview":str(output)}


def _sheet(tiles, output, columns):
    from PIL import Image, ImageDraw, ImageFont

    cols = min(columns, len(tiles))
    w = max(im.width for _, im in tiles)
    h = max(im.height for _, im in tiles)
    gutter, label = 10, 28
    board = Image.new("RGB", (cols*(w+gutter)+gutter, ceil(len(tiles)/cols)*(h+label+gutter)+gutter),
                      "#e9eef3")
    pen = ImageDraw.Draw(board)
    try:
        font = ImageFont.load_default(size=16)
    except TypeError:  # Older Pillow
        font = ImageFont.load_default()
    for i, (name, im) in enumerate(tiles):
        x = gutter + i % cols * (w+gutter)
        y = gutter + i // cols * (h+label+gutter)
        pen.rectangle((x, y, x+w-1, y+h+label-1), fill="white")
        pen.text((x+7, y+5), name, fill="#183957", font=font)
        board.paste(im, (x+(w-im.width)//2, y+label+(h-im.height)//2))
    board.save(output, compress_level=1)
    return output


def photo_sheets(parts, cache, *, sizes=None):
    """Preserve occurrence IDs including repeated and unreadable pictures."""
    from PIL import Image, ImageOps

    def tile(path):
        try:
            if not path:
                raise ValueError("missing")
            with Image.open(path) as im:
                width, height = im.size
                if im.getexif().get(274) in (5, 6, 7, 8):
                    width, height = height, width
                im.thumbnail((390, 390))
                small = ImageOps.exif_transpose(im).convert("RGBA")
                picture = Image.new("RGB", (390, 300), "white")
                small.thumbnail(picture.size)
                picture.paste(small, ((390-small.width)//2, (300-small.height)//2), small)
                return (width, height), picture
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            return None, Image.new("RGB", (390, 300), "#f8e5df")

    pages, errors = [], []
    photos = ((i, Path(p["file"]) if p["file"] else None)
              for i, p in enumerate(parts, 1) if "file" in p)
    # Submit on the caller thread so duplicate references share even an unfinished
    # decode. Bound outstanding work to one sheet, not the entire manuscript.
    with ThreadPoolExecutor(max_workers=4) as pool:
        @lru_cache(maxsize=12)
        def submit(path):
            return pool.submit(tile, path)

        while batch := list(islice(photos, 12)):
            tiles = []
            pending = [submit(path) for _, path in batch]
            for (index, path), job in zip(batch, pending):
                size, picture = job.result()
                if sizes is not None and path:
                    sizes[path] = size
                title = f"#{index:02}"
                if size:
                    title += f"    {size[0]} x {size[1]}"
                else:
                    errors.append(index)
                    title += "    UNREADABLE"
                tiles.append((title, picture))
            pages.append(_sheet(tiles, cache / f"photos-{len(pages):03}.png", 3))
    return {"sheets": pages, "unreadable": errors}


def phone_sheets(paths):
    """Tile complete full-resolution phone screenshots, with page numbers in a separate gutter."""
    from PIL import Image

    if len(paths) < 2:
        return paths
    widths, heights = [], []
    for path in paths:
        with Image.open(path) as im:
            widths.append(im.width)
            heights.append(im.height)
    cols = max(1, min(3, 1440 // (max(widths)+10)))
    count = cols * max(1, min(2, 1870 // (max(heights)+38)))

    def render(start):
        tiles = []
        for path in paths[start:start+count]:
            with Image.open(path) as im:
                tiles.append((path.stem, im.convert("RGB")))
        return _sheet(tiles, paths[start].parent / f"review-{start//count:03}.png", cols)

    if len(paths) <= count:
        return [render(0)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        return list(pool.map(render, range(0, len(paths), count)))
