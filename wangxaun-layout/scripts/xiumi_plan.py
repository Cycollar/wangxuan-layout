"""Build one ordered native layout from numbered source parts, without copying prose into commands."""

import json
from pathlib import Path
import re

from extract_docx import extract
from xiumi_layout import paragraphs as split_runs, split_points


class PlanError(ValueError):
    """Report only controlled codes, group numbers and source references to the log."""

    def __init__(self, code, advice, *, group=None, refs=()):
        self.code = code
        self.context = {"refs": [i for i in refs if type(i) is int][:12]}
        if type(group) is int:
            self.context["group"] = group
        at = f"组 {group} " if type(group) is int else ""
        if self.context["refs"]:
            at += f"原稿 {self.context['refs']} "
        super().__init__(f"{code} {at}{advice}")


def check_components(plan, inventory, groups):
    """Apply the same structural tests to ranked alternatives and the final numbered plan."""
    count = len(inventory["groups"])
    if sum(plan["replace"]) > count or inventory.get("fingerprint", {}).get("groups", count) != count:
        raise PlanError("INVALID_RANGE", "请刷新组件清单并核对替换范围")
    for block, (_, refs) in zip(plan["blocks"], groups):
        source = block["source"]
        def fail(code, hint):
            numbers = [n for r in refs for n in (r if isinstance(r, (list, tuple)) else [r])]
            raise PlanError(code, hint, group=source, refs=numbers)
        if source >= count:
            fail("GROUP_RANGE", "原型超出画布，核对组号")
        prototype = inventory["groups"][source]
        candidates = prototype.get("candidates", {})
        slots = prototype["slots"]
        if "headingSize" in block and (not candidates.get("headingCandidate") or
                [s["kind"] for s in slots] != ["image", "text", "image"]):
            fail("HEADING_SHAPE", "请换用三栏装饰标题或单文字组")
        if "frame" in block:
            frame = candidates.get("frameCandidates", {})
            if any(index not in frame.get(kind, []) for kind, index in
                   zip(("text", "image", "pair"), block["frame"])):
                fail("FRAME_SHAPE", "请核对单栏内的文字、单图和双图下标")
            if "imageSource" in block:
                donor = inventory["groups"][block["imageSource"]]
                style = donor.get("design", {})
                if (not style.get("standaloneImage") or style.get("protected") or
                        candidates.get("unsafeImage") or candidates.get("unsafeFrame") or
                        frame.get("image") or any(slot["kind"] != "text" for slot in slots) or
                        [s["kind"] for s in donor["slots"]] != ["image"]):
                    fail("IMAGE_SOURCE", "只可在纯文字框内借用已核实的独立单图")
            if "pairSource" in block:
                donor = inventory["groups"][block["pairSource"]]
                if (not donor.get("candidates", {}).get("pairSource") or
                        donor.get("design", {}).get("protected")):
                    fail("PAIR_SOURCE", "仅可借用已确认范围内的原生静态双栏")
        elif block["flow"] is not None:
            ids = block["flow"]
            if (sorted(ids) != list(range(len(slots))) or
                    [slots[i]["kind"] for i in ids] != ["text", "image", "text"][:len(ids)]):
                fail("FLOW_SLOTS", "依次指定文字、图片及可选图注，覆盖所有槽")
            if not sibling_slots(slots):
                fail("FLOW_PATH", "槽位不属于一组连续同级组件，请选固定槽或单栏框")
        elif len(block["slots"]) != len(slots) or any(
                value and value["kind"] != s["kind"] for value, s in zip(block["slots"], slots)):
            fail("SLOT_MISMATCH", "请核对文字、图片槽顺序和数量")


def sibling_slots(slots):
    paths = [s.get("itemPath") or [] for s in slots]
    if not paths or any(not p or p[:-1] != paths[0][:-1] or type(p[-1]) is not int or
                        s.get("path", [])[:-1] != p for s, p in zip(slots, paths)):
        return False
    indices = sorted(p[-1] for p in paths)
    return indices == list(range(indices[0], indices[0] + len(slots)))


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


def photo_size(path, *, orient=True):
    """Read local dimensions, applying EXIF rotation when planning the article."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as im:
            w, h = im.size
            if orient and im.getexif().get(274) in (5, 6, 7, 8):
                w, h = h, w
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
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


def _align_grid(slots):
    """Share a gutter only for adjacent rows with nearly identical ideal widths."""
    rows = []
    for slot in [*slots, None]:
        paired = slot and "leftWidth" in slot
        if rows and (not paired or slot.get("gap") != 8):
            widths = [r["leftWidth"] for r in rows]
            # At 375px a 0.8 percentage point drift is about three pixels.
            # Limit each correction to half that, leaving wider variations intact.
            if len(rows) > 1 and max(widths)-min(widths) <= .8:
                common = round((min(widths)+max(widths))/2, 2)
                for row in rows:
                    row["leftWidth"] = common
            rows = []
        if paired:
            rows.append(slot)


def make_plan(parts, groups, replace, *, skip=None, captions=(), headings=(), flow=None,
              frames=None, pair_sources=None, image_sources=None, fit_headings=None, line_height=None, caption_color=None, splits=None,
              polish=None, rhythm=None, pair_ratios=None):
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
    if pair_sources is None:
        pair_sources = {}
    scope = range(replace[0], sum(replace))
    image_sources = {} if image_sources is None else image_sources
    if not isinstance(image_sources, dict) or any(
            type(k) is not int or type(v) is not int or k not in frames or k == v or
            k not in scope or v not in scope for k, v in image_sources.items()):
        raise PlanError("IMAGE_SOURCE", "单图来源和正文框都须在已确认的示例范围内")
    if not isinstance(pair_sources, dict) or any(
            type(k) is not int or type(v) is not int or k not in frames or k == v or
            k not in scope or v not in scope for k, v in pair_sources.items()):
        raise PlanError("PAIR_SOURCE", "双栏来源和正文框都须在已确认的示例范围内")
    ids = set(range(1, len(parts) + 1))
    if (not (set(skip) | set(captions) | set(headings)) <= ids or set(captions) & set(headings)
            or not all(isinstance(reason, str) and reason.strip() for reason in skip.values())):
        raise ValueError("请核对图注、小标题和移出正文的原因")
    splits = {} if splits is None else splits
    if not isinstance(splits, dict):
        raise ValueError("请核对分段映射")
    gaps = {}
    if rhythm is not None:
        if not isinstance(rhythm, dict) or not polish or set(rhythm) - {"gaps", "tail", "bodyPx", "titleWidth"}:
            raise PlanError("SPACING_FORMAT", "请重新生成间距建议")
        gaps = rhythm.get("gaps")
        body_px = rhythm.get("bodyPx")
        if (not isinstance(gaps, dict) or any(type(i) is not int or i not in ids or i in skip or
                type(g) is not int or not 0 <= g <= 32 for i, g in gaps.items()) or
                rhythm.get("tail") not in (None, 12) or rhythm.get("titleWidth") not in (None, 92) or
                body_px is not None and (type(body_px) not in (int, float) or not 0 < body_px <= 200)):
            raise PlanError("SPACING_VALUE", "请核对间距、标题宽度和正文字号")
    for i, points in splits.items():
        if (type(i) is not int or i not in ids or i in skip or i in headings or i in captions
                or "file" in parts[i-1] or not isinstance(points, (list, tuple)) or not points
                or any(type(x) is not int for x in points) or sorted(set(points)) != list(points)
                or not set(points) <= set(split_points(parts[i-1]))):
            raise PlanError("SPLIT_POINT", "请核对分段位置或保留原段", refs=[i])
    order, blocks = [], []

    def slot(ref):
        if ref is None:  # explicitly keep a verified decoration
            return None
        refs = ref if isinstance(ref, list) else [ref]
        if not refs or any(type(x) is not int or x not in ids for x in refs):
            raise PlanError("SOURCE_ID", "请核对原稿编号", group=source, refs=refs)
        order.extend(refs)
        values = [parts[x - 1] for x in refs]
        if any("file" in p for p in values):
            if len(refs) != 1 or not values[0]["file"] or refs[0] in captions or refs[0] in headings:
                raise PlanError("IMAGE_SLOT", "缺图或将图片与文字合用槽位", group=source, refs=refs)
            return {"kind": "image", "file": str(Path(values[0]["file"]).resolve())}
        paragraphs = []
        for i, p in zip(refs, values):
            role = "caption" if i in captions else "heading" if i in headings else "body"
            runs = p.get("runs", [{"text": p["text"]}])
            if not p["text"].strip() or "".join(r["text"] for r in runs) != p["text"]:
                raise PlanError("SOURCE_RUNS", "请核对文字或字重范围", group=source, refs=[i])
            chunks = split_runs(runs, splits[i]) if i in splits else [runs]
            for index, chunk in enumerate(chunks):
                paragraph = {"role": role, "runs": chunk}
                if rhythm and paragraphs:
                    paragraph["gap"] = 10 if index else gaps.get(i, 12)
                paragraphs.append(paragraph)
        return {"kind": "text", "paragraphs": paragraphs}

    for source, refs in groups:
        if type(source) is not int or source < 0:
            raise ValueError("请使用真实的画布组下标")
        frame = frames.get(source)
        if source in frames and (not isinstance(frame, (tuple, list)) or not 1 <= len(frame) <= 3
                or any(type(i) is not int or i < 0 for i in frame) or len(set(frame)) != len(frame)):
            raise ValueError("请指定同框的文字、可选单图和双栏子组件下标")
        if source in image_sources and len(frame) != 1:
            raise PlanError("IMAGE_SOURCE", "框内已有图片原型，不能另借单图", group=source)
        if source in pair_sources and len(frame) != (1 if source in image_sources else 2):
            raise PlanError("PAIR_SOURCE", "请在框内双栏和借用双栏中选择一种", group=source)
        slots = []
        for ref in refs:
            offset = len(order)
            if isinstance(ref, tuple):
                if (not frame or len(frame) != 3 and source not in pair_sources or
                        len(ref) != 2 or any(type(x) is not int for x in ref)):
                    raise ValueError("双图须指定同框双栏原型和两个原稿图片编号")
                pair = [slot(i) for i in ref]
                if any(s["kind"] != "image" for s in pair):
                    raise ValueError("双栏只能放两张已确认的图片")
                row = {"kind": "pair", "images": pair}
                if pair_ratios and all(pair_ratios.get(i) for i in ref):
                    left, right = (pair_ratios[i] for i in ref)
                    row["leftWidth"] = round(100 * left / (left + right), 2)
                slots.append(row)
            else:
                slots.append(slot(ref))
            if len(order) > offset and order[offset] in gaps:
                slots[-1]["gap"] = gaps[order[offset]]
        if frame and (not slots or None in slots or len(frame) < 2 and source not in image_sources
                      and any(s["kind"] != "text" for s in slots)):
            raise ValueError("同框内容不能为空，图片须指定相应原型")
        if rhythm and frame and pair_ratios:
            _align_grid(slots)
        prototypes = flow.get(source)
        if prototypes is not None and (len(prototypes) not in (2, 3) or
                any(type(x) is not int or x < 0 for x in prototypes) or None in slots):
            raise ValueError("流式组需指定文字、图片、可选图注的同框原型槽位")
        block = {"source": source, "slots": slots, "flow": prototypes}
        if frame:
            block["frame"] = list(frame)
            if source in image_sources and any(s["kind"] != "text" for s in slots):
                block["imageSource"] = image_sources[source]
            if source in pair_sources and any(s["kind"] == "pair" for s in slots):
                block["pairSource"] = pair_sources[source]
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
    expected = [i for i in range(1, len(parts) + 1) if i not in skip]
    if order != expected:
        k = next((i for i, (a, b) in enumerate(zip(order, expected)) if a != b),
                 min(len(order), len(expected)))
        raise PlanError("SOURCE_ORDER", "原稿漏排、重复或乱序，核对首个差异和 skip",
                        refs=expected[k:k+1] + order[k:k+1])
    result = {"replace": replace, "blocks": blocks, "lineHeight": line_height,
              "captionColor": caption_color, "skip": skip}
    if polish is not None:
        if (not isinstance(polish, dict) or set(polish) != {"heading", "compact"}
                or type(polish["compact"]) is not bool or polish["heading"] is not None and
                not re.fullmatch(r"#[0-9a-fA-F]{6}", str(polish["heading"]))):
            raise ValueError("请核对标题色和装饰设置")
        result["polish"] = polish
    if rhythm:
        result["rhythm"] = {k: v for k, v in rhythm.items() if k != "gaps"}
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
