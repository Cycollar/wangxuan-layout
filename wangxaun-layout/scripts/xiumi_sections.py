"""Local, reviewable source suggestions and expansion into ordinary stage arguments."""

from pathlib import Path
import re

from extract_docx import FIGURE_LABEL
from xiumi_layout import auto_pairs, profile
from xiumi_plan import PlanError, brief, check_components, make_plan

CREDIT = re.compile(r"(文字|文案|摄影|图片|图文|撰稿|编辑|排版|审核|责编|终审|来源)\s*[|｜:：]\s*([^|｜:：\n]{0,40})")
NUMBERED = re.compile(r"(?:\d{1,2}(?:[、.．]|\s+)|[一二三四五六七八九十]+、)\s*\D")
SENTENCE = re.compile(r"[\n。！；？!?;]")


def _credits(parts):
    """Only whole, consecutive trailing paragraphs. Do not silently merge duplicate roles."""
    entries, used = {}, set()
    for i in range(len(parts), 0, -1):
        part = parts[i-1]
        lines = part.get("text", "").strip().splitlines()
        if not lines or any(r.get("href") for r in part.get("runs", [])):
            break
        fields = {}
        for line in lines:
            match = CREDIT.fullmatch(line.strip())
            if not match:
                return dict(sorted(entries.items()))
            role, name = match.groups()
            if role in used or role in fields:
                return {}
            fields[role] = name.strip()
        used.update(fields)
        entries[i] = fields
    return dict(sorted(entries.items()))


def summarize(parts, genre=None, *, sizes=None):
    if sizes is None:
        sizes = {}
    rows = brief(parts, sizes=sizes)
    credits = _credits(parts)
    images, pairs, headings, captions, check = [], [], [], [], []
    neighbors = []
    title = previous = None
    for i, part in enumerate(parts, 1):
        if i in credits:
            continue
        if "file" in part:
            path = Path(part["file"]) if part["file"] else None
            size = sizes.get(path)
            if path:
                images.append(i)
            if not size:
                check.append((i, "缺图或尺寸未知"))
            if not size or size[0] >= size[1]:
                previous = None
                continue
            ratio = size[0] / size[1]
            # Keep overlapping options so a protected lead image can free the next pair.
            if previous and path != previous[0] and abs(ratio / previous[1] - 1) <= 0.06:
                if ratio >= 0.5 and previous[1] >= 0.5:
                    neighbors.append((i-1, i))
                if not pairs or pairs[-1][1] != i-1:
                    pairs.append((i-1, i))
            previous = path, ratio
            continue
        previous = None
        text = part["text"].strip()
        runs = [r for r in part.get("runs", []) if r["text"].strip()]
        strong = runs and all(r.get("bold") is True for r in runs)
        if part.get("captionSource") or FIGURE_LABEL.match(text):
            if (part.get("captionSource") in ("word_style", "word_field") and i > 1 and
                    "file" in parts[i-2] and (i < 3 or "file" not in parts[i-3])):
                captions.append(i)
            else:
                check.append((i, "图注及对应照片"))
        elif text and not SENTENCE.search(text) and not any(r.get("href") for r in runs):
            if len(text) <= 42 and NUMBERED.match(text):
                if strong:
                    headings.append(i)
                else:
                    check.append((i, "小标题或编号列表"))
            elif i == 1 and len(text) <= 80 and strong and len(parts) > 1:
                title = i
    outline = {"title": title, "headings": headings, "images": images, "pairs": pairs,
               "captions": captions, "credits": list(credits),
               "names": {k: v for fields in credits.values() for k, v in fields.items()},
               "check": check, "neighbors": neighbors}
    outline["layout"] = profile(parts, outline, sizes, genre)
    outline["layout"]["pairs"] = auto_pairs(parts, outline, (), (), {})
    return rows, outline


def reading(parts, rows):
    """Numbered full text for inspection. Labels never enter the plan."""
    lines = []
    for part, (index, label) in zip(parts, rows):
        if "file" not in part:
            chunks = []
            for run in part.get("runs", [{"text": part["text"]}]):
                text = run["text"]
                if run.get("bold"):
                    text = "**" + text + "**"
                if run.get("href"):
                    text += " <" + run["href"] + ">"
                chunks.append(text)
            label = "".join(chunks)
        lines.append(f"[{index}] {label}")
    return "\n\n".join(lines)


def reviewed_captions(parts, outline, shared, breaks, skip):
    """Accept only an explicitly checked, complete run of photos just before its caption."""
    if shared is None:
        shared = outline.get("shared_captions")
    if shared is None:
        return outline
    if not isinstance(shared, dict):
        raise PlanError("SHARED_CAPTION", "请按图注编号列出整组照片")
    blocked = set(skip or {}) | set(breaks)
    for caption, refs in shared.items():
        if (type(caption) is not int or not 3 <= caption <= len(parts) or
                not parts[caption-1].get("text", "").strip() or not isinstance(refs, (tuple, list)) or
                len(refs) < 2 or any(type(i) is not int for i in refs)):
            raise PlanError("SHARED_CAPTION", "请核对图注和连续照片编号", refs=[caption])
        start = caption
        while start > 1 and "file" in parts[start-2]:
            start -= 1
        if list(refs) != list(range(start, caption)) or any(not parts[i-1]["file"] for i in refs):
            raise PlanError("SHARED_CAPTION", "图注须紧跟整组照片，请核对图序和缺图", refs=[caption, *refs])
        conflicts = [i for i in refs if i in (skip or {}) or i > start and i in blocked]
        if conflicts or caption in blocked:
            raise PlanError("SHARED_CAPTION", "整组照片至图注之间不能跳过、分节或另起结语",
                            refs=[caption, *conflicts])
    return dict(outline, captions=sorted(set(outline["captions"]) | set(shared)), shared_captions=shared)


def propose(parts, inventory, outline, *, body, replace, heading=None, intro=None, closing=None,
            frame=None, flow=None, pairs=False, breaks=(), heading_size=None, line_height=None,
            caption_color=None, skip=None, photo_tags=None, split=True, image_group=None, validate=False,
            shared_captions=None, pair_source=None, image_source=None):
    """Build a local plan, without staging, uploading, changing the canvas or choosing an account."""
    if not parts or not inventory:
        raise ValueError("请先读稿并确认模板组件")
    if sum(value is not None for value in (frame, flow, image_group)) > 1:
        raise PlanError("BODY_MODE", "同一正文组只能选择一种排法", group=body)
    breaks = list(breaks)
    ending, end_group = closing if closing is not None else (len(parts)+1, None)
    boundaries = [*breaks, ending] if closing is not None else breaks
    outline = reviewed_captions(parts, outline, shared_captions, boundaries, skip)
    heads, caps = list(outline["headings"]), list(outline["captions"])
    if heads and heading is None:
        raise PlanError("HEADING_REQUIRED", "请指定模板标题组或更正分节", refs=heads)
    if not heads and (intro is not None or heading is not None or heading_size is not None):
        raise ValueError("没有分节标题时请用 breaks 标记起段，或手动指定小标题编号")
    template_ids = [body] + [g for g in (intro, heading, end_group, image_group) if g is not None]
    if (any(type(g) is not int or not 0 <= g < len(inventory["groups"]) for g in template_ids)
            or closing is not None and end_group is None):
        raise PlanError("GROUP_RANGE", "请核对画布上的正文、图片、标题、导语和结语组号",
                        group=next((g for g in template_ids if type(g) is int and
                                   not 0 <= g < len(inventory["groups"])), None))
    titles = [] if outline["title"] is None else [outline["title"]]
    text_ids = [*heads, *caps, *titles, *outline["credits"]]
    special = [*text_ids, *boundaries, *(skip or {})]
    if (any(type(i) is not int or not 1 <= i <= len(parts) for i in special)
            or len(set(special)) != len(special) or heads != sorted(heads)
            or any("file" in parts[i-1] for i in text_ids)
            or heads and heads[-1] >= ending):
        conflicts = [i for i in special if type(i) is int and
                     (not 1 <= i <= len(parts) or special.count(i) > 1 or
                      i in text_ids and "file" in parts[i-1])]
        raise PlanError("SOURCE_CONFLICT", "请核对标题、分段、图注、署名和结语编号",
                        refs=conflicts or heads)
    selected = dict(skip or {})
    selected.update(dict.fromkeys(titles, "标题栏"))
    selected.update(dict.fromkeys(outline["credits"], "落款"))
    if any(i < 2 or "file" not in parts[i-2] or i-1 in selected for i in caps):
        raise PlanError("CAPTION_ORDER", "图注必须紧跟已保留的对应照片，请核实多图共用关系", refs=caps)
    if image_source is not None and (not frame or len(frame) != 1):
        raise PlanError("IMAGE_SOURCE", "仅纯文字单栏框可借用独立单图", group=body)
    if pair_source is not None and (not frame or len(frame) != (1 if image_source is not None else 2)):
        raise PlanError("PAIR_SOURCE", "借用双栏时只指定框内文字和单图下标", group=body)
    can_pair = frame and (len(frame) == 3 or pair_source is not None)
    if pairs == "auto":
        refs = auto_pairs(parts, outline, boundaries, selected, photo_tags or {})
        if not can_pair:
            refs = []
    else:
        if photo_tags:
            raise ValueError("场景标注仅用于 pairs='auto'")
        refs = outline["pairs"] if pairs is True else [] if pairs is False else pairs
    if refs and not can_pair:
        raise PlanError("PAIR_REQUIRED", "请确认双栏原型或保留单图", group=body)
    paired = {}
    for left, right in refs:
        if (type(left) is not int or type(right) is not int or not 1 <= left < right <= len(parts)
                or right != left + 1 or any("file" not in parts[i-1] or i in selected or i in paired
                                             for i in (left, right)) or right in boundaries):
            raise PlanError("PAIR_ORDER", "双图必须是原稿同一组中相邻、不重复的照片",
                            group=body, refs=[left, right])
        paired[left], paired[right] = (left, right), None

    groups, pending = [], []
    heading_index, heading_count = 0, 1
    if heads:
        g = inventory["groups"][heading]
        candidates = g.get("candidates", {})
        if candidates.get("headingCandidate"):
            heading_index, heading_count = 1, 3
        elif (candidates.get("sideHeading") and heading_size is None and
              [s["kind"] for s in g["slots"]] == ["image", "image", "text"]):
            heading_index, heading_count = 2, 3
        elif [s["kind"] for s in g["slots"]] != ["text"] or heading_size is not None:
            raise PlanError("HEADING_SHAPE", "请核对单文字组或装饰标题，仅三栏标题可指定字号", group=heading, refs=heads)
    current = intro if intro is not None else body

    def flush():
        if not pending:
            return
        items = list(pending)
        if current != body or frame is None and flow is None:
            if any(isinstance(i, tuple) or "file" in parts[i-1] for i in items):
                raise PlanError("IMAGE_PROTOTYPE", "含图请指定框内原型或另选单图组",
                                group=current, refs=items)
            if len(items) > 1:
                items = [items]
        groups.append((current, items))
        pending.clear()

    for i in range(1, len(parts)+1):
        if i in selected:
            continue
        if i in heads or i == ending or i in breaks:
            flush()
            current = end_group if i >= ending else body
        if i in heads:
            labels = [None] * heading_count
            labels[heading_index] = i
            groups.append((heading, labels))
        elif image_group is not None and "file" in parts[i-1]:
            flush()
            groups.append((image_group, [i]))
        elif paired.get(i, i) is not None:
            pending.append(paired.get(i, i))
    flush()
    result = dict(groups=groups, replace=replace, skip=selected, headings=heads, captions=caps)
    if refs and pairs == "auto":
        result["pair_ratios"] = outline["layout"].get("ratios", {})
    if frame is not None:
        result["frames"] = {body: frame}
    if image_source is not None:
        result["image_sources"] = {body: image_source}
    if refs and pair_source is not None:
        result["pair_sources"] = {body: pair_source}
    if flow is not None:
        result["flow"] = {body: flow}
    if heading_size is not None:
        result["fit_headings"] = {heading: heading_size}
    if line_height is not None:
        result["line_height"] = line_height
    if caption_color is not None:
        result["caption_color"] = caption_color
    if split is True:
        cuts = {i: points for i, points in outline.get("layout", {}).get("splits", {}).items()
                if i not in selected and i not in heads and i not in caps}
    elif split is False:
        cuts = {}
    elif isinstance(split, dict):
        cuts = split
    else:
        raise ValueError("split 请用布尔值或编号到断点的映射")
    if cuts:
        result["splits"] = cuts
    plan = make_plan(parts, **result)
    if validate or pair_source is not None or image_source is not None:
        check_components(plan, inventory, groups)
    return result
