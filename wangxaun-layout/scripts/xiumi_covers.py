"""Local comparison of cover candidates. Return inspection hints, never edit a source."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import struct
import subprocess
from uuid import uuid4


def _thumbnail(path):
    from PIL import Image, ImageOps
    try:
        with Image.open(path) as source:
            w, h = source.size
            if source.getexif().get(274) in (5, 6, 7, 8):
                w, h = h, w
            source.thumbnail((1280, 1280))
            small = ImageOps.exif_transpose(source).convert("RGBA")
            sheet = Image.new("RGB", small.size, "white")
            sheet.paste(small, mask=small.getchannel("A"))
            return (w, h), sheet
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("COVER_IMAGE 无法读取封面，请查看原图") from exc


def _regions(images):
    """One local process for all candidates. An unavailable detector is not a negative result."""
    unknown = [{"face":None, "text":None} for _ in images]
    if os.name != "nt":
        return unknown
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    payload = bytearray(struct.pack("<i",len(images)))
    for image in images:
        payload.extend(struct.pack("<ii", *image.size))
        payload.extend(image.convert("L").tobytes())
    try:
        output = subprocess.run(
            [str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-File",
             str(Path(__file__).with_name("cover_regions.ps1").resolve())],
            input=payload, capture_output=True, check=True, timeout=12,
            creationflags=subprocess.CREATE_NO_WINDOW)
        rows = [json.loads(line) for line in output.stdout.splitlines() if line.strip()]
        if len(rows) != len(images) or any(not isinstance(r, dict) or set(r) != {"face","text"}
                                           for r in rows):
            return unknown
        return rows
    except (OSError, subprocess.SubprocessError, ValueError):
        return unknown


def _crop(size, ratio, regions):
    w,h = size
    left,top = max(0,(w-h*ratio)/2), max(0,(h-w/ratio)/2)
    result = {"axis":"horizontal" if left else "vertical" if top else "none",
              "percentPerEdge":round(100*max(left/w,top/h),1)}
    for key, boxes in regions.items():
        result[key] = None if boxes is None else sum(
            x < left or y < top or x+width > w-left or y+height > h-top
            for x,y,width,height in boxes)
    return result


def _board(images, rows, output):
    """One proof sheet in input order. Original, square and wide crops per row."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    board = Image.new("RGB",(1192, 104+len(rows)*294),"#edf2f5")
    pen = ImageDraw.Draw(board)
    try:
        title = ImageFont.truetype("msyhbd.ttc",23)
        font = ImageFont.truetype("msyh.ttc",16)
        chinese = True
    except OSError:
        try:
            title, font = ImageFont.load_default(size=22), ImageFont.load_default(size=16)
        except TypeError:
            title = font = ImageFont.load_default()
        chinese = False
    pen.text((22,14),"封面取景对照" if chinese else "Cover comparison",fill="#162f42",font=title)
    note = ("按居中取景估算。数字是可能裁掉的人脸和文字区域数，未检出仍须看图。"
            if chinese else "Estimated center crops. Check faces and text visually, even when no risks are detected.")
    pen.text((258,20),note,fill="#405567",font=font)
    labels = ("完整原图","方形  1:1","横版  2.35:1") if chinese else ("Original","Square  1:1","Wide  2.35:1")
    for x,label in zip((24,391,648),labels):
        pen.text((x,61),label,font=font,fill="#34536a")
    for n,(im,row) in enumerate(zip(images,rows)):
        y = 94+n*294
        pen.rectangle((12,y,1179,y+282),fill="white")
        original = ImageOps.contain(im,(342,220),method=Image.Resampling.LANCZOS)
        board.paste(original,(24+(342-original.width)//2,y+14+(220-original.height)//2))
        w,h = row["size"]
        pen.text((24,y+245),f"#{n+1:02}    {w} x {h} px",font=font,fill="#163855")
        for label,x,width in (("square",391,220),("wide",648,517)):
            board.paste(ImageOps.fit(im,(width,220),method=Image.Resampling.LANCZOS),(x,y+14))
            cut = row[label]
            faces, words = [cut[k] if cut[k] is not None else "?" for k in ("face","text")]
            alert = bool(cut["face"] or cut["text"])
            s = f"裁及人脸 {faces}   文字 {words}" if chinese else f"Cut faces {faces}   Text {words}"
            if faces == words == "?":
                s = "需目检" if chinese else "Check manually"
            pen.text((x,y+245),s,font=font,fill="#a53f19" if alert else "#405567")
    board.save(output,compress_level=1)


def compare_covers(paths, cache, *, detect=True):
    if not 1 <= len(paths) <= 6:
        raise ValueError("COVER_COUNT 每张对照图可检查 1 至 6 张封面")
    files = [Path(path).resolve() for path in paths]
    if not all(path.is_file() for path in files):
        raise ValueError("COVER_IMAGE 请核对本地文件")
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = {path:pool.submit(_thumbnail,path) for path in dict.fromkeys(files)}
        entries = [tasks[path].result() for path in files]
    images = [im for _,im in entries]
    detections = _regions(images) if detect else [{"face":None,"text":None} for _ in images]
    rows = []
    for i,((size,im),areas) in enumerate(zip(entries,detections),1):
        w,h = size
        # Convert from preview locations to EXIF-corrected original coordinates.
        boxes = {k: None if v is None else [(x*w/im.width,y*h/im.height,bw*w/im.width,bh*h/im.height)
                                           for x,y,bw,bh in v] for k,v in areas.items()}
        counts = {k:len(v) if v is not None else None for k,v in boxes.items()}
        rows.append({"index":i, "size":list(size), "detected":counts,
                     "square":_crop(size,1,boxes), "wide":_crop(size,2.35,boxes)})
    output = cache / f"cover-options-{uuid4().hex[:8]}.png"
    _board(images,rows,output)
    # No automatic preference for a photo solely because OCR or face detection failed.
    inspect = [r["index"] for r in rows
               if all(n is not None for n in r["detected"].values()) and any(r["detected"].values())
               and not any(r[s][k] for s in ("square","wide") for k in ("face","text"))]
    return {"preview":str(output),"candidates":rows,"firstLook":inspect}
