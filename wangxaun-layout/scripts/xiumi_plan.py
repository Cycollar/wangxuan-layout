"""Build one ordered native layout from numbered source parts, without copying prose into commands."""

import json
from pathlib import Path
import re

from extract_docx import extract
from xiumi_layout import paragraphs as split_runs, split_points


def from_word(docx, directory):
    extract(Path(docx), directory)
    data = json.loads((directory / "manifest.json").read_text(encoding="utf8"))
    captions = {img["captionParagraph"]: img for img in data["images"] if img.get("captionParagraph")}
    parts = []
    for paragraph in data["paragraphs"]:
        for value in paragraph["parts"]:
            part = dict(value, paragraph=paragraph["index"])
            if "file" in part:
                if part["file"]:
                    part["file"] = str(directory / part["file"])
            elif not part["text"].strip():
                continue
            elif (caption := captions.get(part["paragraph"])) and part["text"].strip() == caption["caption"]:
                part["captionSource"] = caption["captionSource"]
            parts.append(part)
    return parts, data["warnings"]


def brief(parts, width=26, *, sizes=None):
    """IDs are 1-based occurrences, including repeated images; never infer a shared caption."""
    rows = []
    if sizes is None:
        sizes = {}
    for i, part in enumerate(parts, 1):
        if "file" in part:
            label = Path(part["file"]).name if part["file"] else "缺图"
            if part["file"]:
                path = Path(part["file"])
                if path not in sizes:
                    sizes[path] = photo_size(path)
                if sizes[path]:
                    w, h = sizes[path]
                    orientation = "横" if w > h else "竖" if h > w else "方"
                    label += f" {orientation} {w}×{h}"
        else:
            text = part["text"]
            label = text if len(text) <= width else text[:width] + "…"
        rows.append((i, label))
    return rows


def photo_size(path):
    """Use only the local image header and EXIF rotation to help plan single and paired photos."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            w, h = im.size
            if im.getexif().get(274) in (5, 6, 7, 8):
                w, h = h, w
    except (ImportError, OSError, ValueError, SyntaxError):
        return None
    return (w, h) if w and h else None


def catalog(groups):
    """Summarize repeated kinds once. Slot paths and long samples stay in the cache."""
    rows = {}
    for g in groups:
        slots = g["slots"]
        layout = "".join("T" if s["kind"] == "text" else "I" for s in slots)
        sample = next((s["plain"][:16] for s in slots if s["kind"] == "text"), "")
        candidates = g.get("candidates", {})
        key = (g["template"], layout, tuple(tuple(s["path"]) for s in slots), json.dumps(candidates))
        entry = rows.setdefault(key, {"groups": [], "template": g["template"], "slots": layout,
                                      "sample": sample, **candidates})
        entry["groups"].append(g["index"])
        paths = [s.get("itemPath", [])[:-1] for s in slots]
        if paths and paths[0] and all(p == paths[0] for p in paths) and sorted(layout) in (
                ["I", "T"], ["I", "T", "T"]):
            entry["flowCandidate"] = True
    return list(rows.values())


def make_plan(parts, groups, replace, *, skip=None, captions=(), headings=(), flow=None,
              frames=None, fit_headings=None, line_height=None, caption_color=None, splits=None, polish=None):
    """Compile source references once. Image addresses are bound after receipt matching."""
    skip = skip or {}
    flow = flow or {}
    frames = frames or {}
    fit_headings = fit_headings or {}
    sources = {source for source, _ in groups}
    modes = [set(flow), set(frames), set(fit_headings)]
    if (not set.union(*modes) <= sources or len(set.union(*modes)) != sum(map(len, modes)) or
            any(type(i) is not int for mode in modes for i in mode)):
        raise ValueError("每个模板组最多选一种扩展方式，组号须在本计划内")
    if (len(replace) != 2 or any(type(i) is not int or i < 0 for i in replace)
            or not groups or not parts):
        raise ValueError("请明确替换范围 (起点, 移除数量)、来源及组件")
    ids = set(range(1, len(parts) + 1))
    if (not (set(skip) | set(captions) | set(headings)) <= ids or set(captions) & set(headings)
            or not all(isinstance(reason, str) and reason.strip() for reason in skip.values())):
        raise ValueError("请核对图注、小标题和移出正文的原因")
    splits = {} if splits is None else splits
    if not isinstance(splits, dict):
        raise ValueError("请核对分段映射")
    for i, points in splits.items():
        if (type(i) is not int or i not in ids or i in skip or i in headings or i in captions
                or "file" in parts[i-1] or not isinstance(points, (list, tuple)) or not points
                or any(type(x) is not int for x in points) or sorted(set(points)) != list(points)
                or not set(points) <= set(split_points(parts[i-1]))):
            raise ValueError(f"请核对第 {i} 项分段位置")
    order, blocks = [], []

    def slot(ref):
        if ref is None:  # explicitly keep a verified decoration
            return None
        refs = ref if isinstance(ref, list) else [ref]
        if not refs or any(type(x) is not int or x not in ids for x in refs):
            raise ValueError(f"未知原稿编号 {ref}")
        order.extend(refs)
        values = [parts[x - 1] for x in refs]
        if any("file" in p for p in values):
            if len(refs) != 1 or not values[0]["file"] or refs[0] in captions or refs[0] in headings:
                raise ValueError(f"缺图或将图片与文字合用槽位 {refs}")
            return {"kind": "image", "file": str(Path(values[0]["file"]).resolve())}
        paragraphs = []
        for i, p in zip(refs, values):
            role = "caption" if i in captions else "heading" if i in headings else "body"
            runs = p.get("runs", [{"text": p["text"]}])
            if not p["text"].strip() or "".join(r["text"] for r in runs) != p["text"]:
                raise ValueError(f"第 {i} 项文字或字重范围不完整")
            if i in splits:
                paragraphs.extend({"role": role, "runs": chunk} for chunk in split_runs(runs, splits[i]))
            else:
                paragraphs.append({"role": role, "runs": runs})
        return {"kind": "text", "paragraphs": paragraphs}

    for source, refs in groups:
        if type(source) is not int or source < 0:
            raise ValueError("请使用真实的画布组下标")
        frame = frames.get(source)
        if source in frames and (not isinstance(frame, (tuple, list)) or not 1 <= len(frame) <= 3
                or any(type(i) is not int or i < 0 for i in frame) or len(set(frame)) != len(frame)):
            raise ValueError("请指定同框的文字、可选单图和双栏子组件下标")
        slots = []
        for ref in refs:
            if isinstance(ref, tuple):
                if not frame or len(frame) != 3 or len(ref) != 2 or any(type(x) is not int for x in ref):
                    raise ValueError("双图须指定同框双栏原型和两个原稿图片编号")
                pair = [slot(i) for i in ref]
                if any(s["kind"] != "image" for s in pair):
                    raise ValueError("双栏只能放两张已确认的图片")
                slots.append({"kind": "pair", "images": pair})
            else:
                slots.append(slot(ref))
        if frame and (not slots or None in slots or len(frame) < 2 and any(s["kind"] != "text" for s in slots)):
            raise ValueError("同框内容不能为空，图片须指定相应原型")
        prototypes = flow.get(source)
        if prototypes is not None and (len(prototypes) not in (2, 3) or
                any(type(x) is not int or x < 0 for x in prototypes) or None in slots):
            raise ValueError("流式组需指定文字、图片、可选图注的同框原型槽位")
        block = {"source": source, "slots": slots, "flow": prototypes}
        if frame:
            block["frame"] = list(frame)
        if source in fit_headings:
            size = fit_headings[source]
            if (not isinstance(size, str) or not re.fullmatch(r"[1-9]\d*(?:\.\d+)?(?:px|%|em)", size)
                    or len(slots) != 3 or slots[0] is not None or slots[2] is not None
                    or not slots[1] or slots[1]["kind"] != "text" or
                    [p["role"] for p in slots[1]["paragraphs"]] != ["heading"]):
                raise ValueError("窄屏标题须为两侧保留装饰的单个小标题，并明确字号")
            block["headingSize"] = size
        blocks.append(block)
    if not order:
        raise ValueError("EMPTY_PLAN 计划中至少应包含一项原稿内容")
    if order != [i for i in range(1, len(parts) + 1) if i not in skip]:
        raise ValueError("SOURCE_ORDER 原稿漏排、重复或乱序。仅用 skip 标记标题、摘要、署名等已核实的非正文项")
    result = {"replace": replace, "blocks": blocks, "lineHeight": line_height,
              "captionColor": caption_color, "skip": skip}
    if polish is not None:
        if (not isinstance(polish, dict) or set(polish) != {"heading", "compact"}
                or type(polish["compact"]) is not bool or polish["heading"] is not None and
                not re.fullmatch(r"#[0-9a-fA-F]{6}", str(polish["heading"]))):
            raise ValueError("请核对标题色和装饰设置")
        result["polish"] = polish
    return result


def slots_in(block):
    """Expand a pair in reading order, retaining decorations and text slots."""
    for slot in block["slots"]:
        if slot and slot["kind"] == "pair":
            yield from slot["images"]
        else:
            yield slot


def bind_images(plan, assets):
    """Never pass file paths or a provisional match to the page."""
    result = json.loads(json.dumps(plan))
    result.pop("skip", None)
    for block in result["blocks"]:
        for slot in slots_in(block):
            if slot and slot["kind"] == "image":
                file = slot.pop("file")
                if file not in assets:
                    raise ValueError(f"UNCONFIRMED_IMAGE {Path(file).name}")
                slot["url"] = assets[file]
    return result
