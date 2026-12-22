"""Numbered local review sheets. Never change source files or the original phone captures."""

from math import ceil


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


def photo_sheets(parts, cache):
    """Preserve occurrence IDs including repeated and unreadable pictures."""
    from PIL import Image, ImageOps

    pages, errors, tiles = [], [], []
    for index, part in enumerate(parts, 1):
        if "file" not in part:
            continue
        title = f"#{index:02}"
        try:
            if not part["file"]:
                raise ValueError("missing")
            with Image.open(part["file"]) as im:
                width, height = im.size
                if im.getexif().get(274) in (5, 6, 7, 8):
                    width, height = height, width
                im.thumbnail((390, 390))
                small = ImageOps.exif_transpose(im).convert("RGBA")
                picture = Image.new("RGB", (390, 300), "white")
                small.thumbnail(picture.size)
                picture.paste(small, ((390-small.width)//2, (300-small.height)//2), small)
                title += f"    {width} x {height}"
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            errors.append(index)
            title += "    UNREADABLE"
            picture = Image.new("RGB", (390, 300), "#f8e5df")
        tiles.append((title, picture))
        if len(tiles) == 12:
            pages.append(_sheet(tiles, cache / f"photos-{len(pages):03}.png", 3))
            tiles.clear()
    if tiles:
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
    pages = []
    for start in range(0, len(paths), count):
        tiles = []
        for path in paths[start:start+count]:
            with Image.open(path) as im:
                tiles.append((path.stem, im.convert("RGB")))
        pages.append(_sheet(tiles, paths[start].parent / f"review-{len(pages):03}.png", cols))
    return pages
