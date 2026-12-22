"""Choose editable prototypes from the confirmed sample range. No browser access."""

import re

from xiumi_layout import auto_pairs
from xiumi_sections import propose

FOOTER = re.compile(r"排版\s*[|｜：:]|终审\s*[|｜：:]|微信公众号|长按识别|扫码关注|责编\s*[|｜：:]")
CAPTION = re.compile(r"^(?:图\s*\d|图注|图片说明|摄影[：:]|▲|△)")
TITLE = re.compile(r"标题|章节|PART|^0\d|^第.{1,3}节", re.I)


def rgb(value):
    """Read only opaque CSS literals. Expressions, gradients and alpha need review."""
    value = str(value or "").strip().lower()
    if value == "white":
        return (255, 255, 255)
    if re.fullmatch(r"#[0-9a-f]{3}", value):
        value = "#" + "".join(c*2 for c in value[1:])
    if re.fullmatch(r"#[0-9a-f]{6}", value):
        return tuple(bytes.fromhex(value[1:]))
    m = re.fullmatch(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", value)
    if m:
        channels = tuple(map(int, m.groups()))
        if max(channels) <= 255:
            return channels


def luminance(color):
    def linear(channel):
        c = channel / 255
        return c/12.92 if c <= 0.04045 else ((c+0.055)/1.055)**2.4
    return sum(linear(c)*w for c, w in zip(color, (0.2126, 0.7152, 0.0722)))


def hex_color(color):
    return "#%02x%02x%02x" % color


def palette(body, heading):
    """Keep existing backgrounds. Only tint text on a verified light sample background."""
    bg = rgb(body.get("background"))
    hbg = rgb(heading.get("background")) if heading else None
    hints = [heading.get("ink"), body.get("border"), heading.get("border"), body.get("ink")]
    colors = [c for c in map(rgb, hints) if c and max(c)-min(c) >= 20]
    if not colors:
        return {}
    primary = colors[0]
    result = {"primary": hex_color(primary)}
    if hbg and luminance(hbg) > 0.7 and (luminance(hbg)+0.05)/(luminance(primary)+0.05) >= 4.5:
        result["heading"] = hex_color(primary)
    if bg and luminance(bg) > 0.7:
        ink = rgb(body.get("ink"))
        # Keep a small amount of the accent in a softer neutral, measured against the frame.
        for gray in range(132, 59, -4):
            tint = tuple(round(0.18*c + 0.82*gray) for c in primary)
            if (luminance(bg)+0.05)/(luminance(tint)+0.05) >= 4.5:
                if not ink or luminance(ink) < luminance(tint):
                    result["caption"] = hex_color(tint)
                break
    return result


def _flow(slots):
    """Mirror the contiguous native sibling checks in xiumi_plan.js."""
    if len(slots) not in (2, 3) or any(s["kind"] not in ("image", "text") for s in slots):
        return
    paths = [s.get("itemPath") or [] for s in slots]
    if any(not p or p[:-1] != paths[0][:-1] or not isinstance(p[-1], int)
           or s["path"][:-1] != p for s, p in zip(slots, paths)):
        return
    indices = sorted(p[-1] for p in paths)
    if indices != list(range(indices[0], indices[0]+len(slots))):
        return
    images = [i for i, s in enumerate(slots) if s["kind"] == "image"]
    texts = [i for i, s in enumerate(slots) if s["kind"] == "text"]
    if len(images) != 1:
        return
    if len(texts) == 2:
        caps = [i for i in texts if CAPTION.search(slots[i].get("plain", ""))]
        if len(caps) != 1:
            return
        texts.remove(caps[0])
        return (texts[0], images[0], caps[0])
    return (texts[0], images[0])


def _options(groups, indices, images, pair_wanted, framed):
    bodies, heads = [], []
    for i in indices:
        g = groups[i]
        slots = g["slots"]
        info = g.get("design", {})
        c = g.get("candidates", {})
        frame = c.get("frameCandidates")
        if info.get("protected") or any(FOOTER.search(s.get("plain", "")) for s in slots):
            raise ValueError(f"第 {i} 组可能含落款或名片，请缩小替换范围")
        if c.get("headingCandidate"):
            heads.append((i, True, 0))
            continue
        if len(slots) == 1 and slots[0]["kind"] == "text":
            slot = slots[0]
            sample = slot.get("plain", "")
            length = slot.get("characters", len(sample))
            if length <= 42 and not CAPTION.search(sample) and not re.search(r"[。！？]", sample):
                heads.append((i, False, int(bool(TITLE.search(sample)))))
            if not images and not framed and not CAPTION.search(sample):
                bodies.append((min(length, 60), i, {}))
        if framed and not info.get("bordered"):
            continue
        if frame and frame["text"] and (not images or frame["image"]):
            # Prefer prose over tiny caption samples. Do not guess between several pictures.
            text_slots = {s["itemPath"][-1]: s for s in slots if s["kind"] == "text"
                          and len(s.get("itemPath", [])) == 3}
            choices = [k for k in frame["text"] if k in text_slots and
                       not CAPTION.search(text_slots[k].get("plain", ""))]
            if not choices or images and len(frame["image"]) != 1:
                continue
            t = max(choices, key=lambda k: text_slots[k].get("characters", 0))
            ids = [t]
            if images:
                ids.append(frame["image"][0])
            if pair_wanted and len(frame["pair"]) == 1:
                ids.append(frame["pair"][0])
            score = 80 + 60*(len(ids) == 3) + min(40, text_slots[t].get("characters", 0))
            bodies.append((score, i, {"frame": tuple(ids)}))
        elif (flow := _flow(slots)):
            bodies.append((70, i, {"flow": flow}))
    return bodies, heads


def arrange(parts, inventory, outline, *, replace, photo_tags=None, breaks=(), skip=None,
            split=True, polish=True, compact=True, line_height=None, caption_color=None):
    """Return ordinary stage arguments and a local explanation. Never infer replacement scope."""
    if not parts or not inventory or not outline:
        raise ValueError("请先读稿并核对模板")
    groups = inventory["groups"]
    if (not isinstance(replace, (list, tuple)) or len(replace) != 2
            or any(type(x) is not int or x < 0 for x in replace)
            or not replace[1] or sum(replace) > len(groups)):
        raise ValueError("请限定已确认可替换的模板示例范围")
    indices = range(replace[0], sum(replace))
    photos = [i for i in outline["images"] if i not in (skip or {})]
    pairs = auto_pairs(parts, outline, breaks, skip or {}, photo_tags or {})
    framed = outline["layout"]["genre"] == "喜报"
    bodies, heads = _options(groups, indices, photos, bool(pairs), framed)
    if not bodies:
        raise ValueError("没有明确的可用正文原型，请核对外框和图文槽后用 propose 指定")
    repeat = len(outline["headings"]) >= 3
    for _, body, options in sorted(bodies, key=lambda row: -row[0]):
        if not outline["headings"]:
            heading = None
            break
        available = [h for h in heads if h[0] != body]
        if available:
            heading, decorated, _ = max(available, key=lambda h: (
                h[2] if compact and repeat else h[1], h[1], h[2]))
            options["heading"] = heading
            if decorated:
                options["heading_size"] = "100%"
            break
    else:
        raise ValueError("无法确认独立小标题原型，请用 propose 指定")
    style = groups[body].get("design", {})
    hstyle = groups[heading].get("design", {}) if heading is not None else {}
    colors = palette(style, hstyle) if polish else {}
    if polish and line_height is None:
        line_height = style.get("leading") or "1.8"
    plan = propose(parts, inventory, outline, body=body, replace=replace, **options,
                   pairs="auto", photo_tags=photo_tags, breaks=breaks, skip=skip, split=split,
                   line_height=line_height, caption_color=caption_color or colors.get("caption"))
    if polish:
        plan["polish"] = {"heading": colors.get("heading"), "compact": bool(compact)}
    used = {source for source, _ in plan["groups"]}
    actual = [item for _, items in plan["groups"] for item in items if isinstance(item, tuple)]
    paired = {i for pair in actual for i in pair}
    report = {"body": body, **options, "palette": colors, "pairs": actual,
              "single": [i for i in photos if i not in paired],
              "unused": [i for i in indices if i not in used],
              "check": [i for i in indices if groups[i].get("design", {}).get("review")]}
    return plan, report
