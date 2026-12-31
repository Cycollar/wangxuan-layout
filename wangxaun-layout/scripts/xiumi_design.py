"""Choose editable prototypes from the confirmed sample range. No browser access."""

import re
import unicodedata

from xiumi_layout import auto_pairs
from xiumi_plan import PlanError, sibling_slots
from xiumi_sections import propose, reviewed_captions
from xiumi_spacing import spacing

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


def neutral_caption(body):
    """Fade toward a known background only while the caption remains readable."""
    bg, ink = rgb(body.get("background")), rgb(body.get("ink"))
    if not bg or not ink:
        return
    base = luminance(bg)
    for pct in range(60, 0, -2):
        shade = tuple(round(a + (b-a)*pct/100) for a,b in zip(ink,bg))
        low, high = sorted([base, luminance(shade)])
        if (high+.05)/(low+.05) >= 4.5 and shade != ink:
            return hex_color(shade)


def palette(body, heading):
    """Keep backgrounds and headings. Tint captions only on verified opaque colors."""
    bg = rgb(body.get("background"))
    hbg = rgb(heading.get("background")) if heading else None
    hints = [heading.get("ink"), body.get("border"), heading.get("border"), body.get("ink")]
    colors = [c for c in map(rgb, hints) if c and max(c)-min(c) >= 20]
    fallback = neutral_caption(body)
    if not colors:
        return {"caption":fallback} if fallback else {}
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
    if fallback:
        result.setdefault("caption", fallback)
    return result


def _flow(slots):
    """Mirror the contiguous native sibling checks in xiumi_plan.js."""
    if len(slots) not in (2, 3) or any(s["kind"] not in ("image", "text") for s in slots):
        return
    if not sibling_slots(slots):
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
    bodies, heads, singles, rejected = [], [], [], []
    photos = [i for i in indices if groups[i].get("design", {}).get("standaloneImage")]
    donors = [i for i in indices if groups[i].get("candidates", {}).get("pairSource")]
    for i in indices:
        g = groups[i]
        slots = g["slots"]
        info = g.get("design", {})
        c = g.get("candidates", {})
        frame = c.get("frameCandidates")
        if info.get("protected") or any(FOOTER.search(s.get("plain", "")) for s in slots):
            raise PlanError("PROTECTED_GROUP", "可能含落款或名片，请缩小替换范围", group=i)
        if c.get("unsafeFrame"):
            rejected.append({"group": i, "code": "FRAME_SHAPE"})
            continue
        if c.get("headingCandidate"):
            heads.append((i, True, 0))
            continue
        if c.get("sideHeading"):
            heads.append((i, False, 1))
            continue
        if len(slots) == 1 and slots[0]["kind"] == "text":
            slot = slots[0]
            sample = slot.get("plain", "")
            length = slot.get("characters", len(sample))
            if 0 < length <= 42 and not CAPTION.search(sample) and not re.search(r"[。！？]", sample):
                heads.append((i, False, int(bool(TITLE.search(sample)))))
            if not framed and not CAPTION.search(sample) and not TITLE.search(sample):
                if not images:
                    bodies.append((min(length, 60), i, {}))
                elif len(photos) == 1 and not info.get("bordered") and not frame:
                    singles.append((min(length, 35), i, {"image_group": photos[0]}))
        if framed and not info.get("bordered"):
            rejected.append({"group": i, "code": "BORDER_REQUIRED"})
            continue
        if images and c.get("unsafeImage"):
            rejected.append({"group": i, "code": "AMBIGUOUS_IMAGE"})
            continue
        borrow = bool(frame and images and not frame["image"] and len(photos) == 1 and
                      all(s["kind"] == "text" for s in slots))
        if frame and frame["text"] and (not images or frame["image"] or borrow):
            # Equivalent native prototypes were compared in the browser without their URLs.
            text_slots = {s["itemPath"][-1]: s for s in slots if s["kind"] == "text"
                          and len(s.get("itemPath", [])) == 3}
            choices = [k for k in frame["text"] if k in text_slots and
                       not CAPTION.search(text_slots[k].get("plain", "")) and
                       not (borrow and TITLE.search(text_slots[k].get("plain", "")))]
            if not choices or images and not borrow and len(frame["image"]) != 1 and not c.get("equivalentPhotos"):
                rejected.append({"group": i, "code": "FRAME_TEXT" if not choices else "AMBIGUOUS_IMAGE"})
                continue
            t = max(choices, key=lambda k: text_slots[k].get("characters", 0))
            ids = [t]
            if images and not borrow:
                ids.append(frame["image"][0])
            options = {}
            if borrow:
                options["image_source"] = photos[0]
            if pair_wanted and not borrow and (len(frame["pair"]) == 1 or c.get("equivalentPairs")):
                ids.append(frame["pair"][0])
            elif pair_wanted and (borrow or not frame["pair"]) and len(donors) == 1:
                options["pair_source"] = donors[0]
            bonus = 60 if len(ids) == 3 else 45 if "pair_source" in options else 0
            score = (55 if borrow else 80) + bonus + min(40, text_slots[t].get("characters", 0))
            bodies.append((score, i, {"frame": tuple(ids), **options}))
        elif (flow := _flow(slots)):
            bodies.append((70, i, {"flow": flow}))
        elif images and len(slots) > 1:
            rejected.append({"group": i, "code": "FLOW_PATH"})
    return bodies + singles, heads, rejected


def _head_score(head, groups, units, compact, repeat):
    i, decorated, cue = head
    style = groups[i].get("design", {})
    width = (.88 if compact else .84) if decorated else style.get("widthRatio", 1)
    # The 320px reader has 288px of content. This is a ranking hint only.
    risk = units * (style.get("fontPx") or 16) > 288 * width - 4
    return (not risk, cue if compact and repeat else decorated, decorated, cue, width)


def arrange(parts, inventory, outline, *, replace, photo_tags=None, breaks=(), skip=None, shared_captions=None,
            split=True, polish=True, compact=True, line_height=None, caption_color=None, rhythm=True):
    """Return ordinary stage arguments and a local explanation. Never infer replacement scope."""
    if not parts or not inventory or not outline:
        raise PlanError("NEED_SOURCE", "请先读稿并核对模板")
    groups = inventory["groups"]
    if (not isinstance(replace, (list, tuple)) or len(replace) != 2
            or any(type(x) is not int or x < 0 for x in replace)
            or not replace[1] or sum(replace) > len(groups)):
        raise PlanError("INVALID_RANGE", "请限定已确认可替换的模板示例范围")
    indices = range(replace[0], sum(replace))
    breaks = tuple(breaks)
    outline = reviewed_captions(parts, outline, shared_captions, breaks, skip)
    photos = [i for i in outline["images"] if i not in (skip or {})]
    pairs = auto_pairs(parts, outline, breaks, skip or {}, photo_tags or {})
    framed = outline["layout"]["genre"] == "喜报"
    bodies, heads, rejected = _options(groups, indices, photos, bool(pairs), framed)
    if not bodies:
        problem = rejected[0] if rejected else {}
        raise PlanError(problem.get("code", "NO_BODY"), "没有明确的可用正文原型，请核对外框和图文槽后用 propose 指定",
                        group=problem.get("group"), refs=photos)
    repeat = len(outline["headings"]) >= 3
    if any(type(i) is not int or not 1 <= i <= len(parts) or "text" not in parts[i-1]
           for i in outline["headings"]):
        raise PlanError("HEADING_ID", "请核对小标题原稿编号", refs=outline["headings"])
    units = max((sum(1 if unicodedata.east_asian_width(c) in "FW" else .55
                     for c in parts[i-1]["text"]) for i in outline["headings"]), default=0)
    heads.sort(key=lambda h: _head_score(h, groups, units, compact, repeat), reverse=True)
    long = sum(len(p.get("text", "")) for p in parts) > 600
    def rank(row):
        base, i, opts = row
        style = groups[i].get("design", {})
        width = style.get("widthRatio", .9)
        return round(base - (100 if long or photos else 45) * (1 - width)
                     + 12 * bool(outline["captions"] and len(opts.get("flow", ())) == 3)
                     - 10 * bool(style.get("review")))
    bodies.sort(key=lambda row: ("image_group" not in row[2], rank(row)), reverse=True)
    # A structural failure may try another local prototype. Never retry invalid source data.
    failed = None
    for candidate in bodies:
        _, body, base = candidate
        valid = False
        style = groups[body].get("design", {})
        choices = [h for h in heads if h[0] != body] if units else [(None, False, 0)]
        for heading, decorated, _ in choices:
            options = dict(base)
            if heading is not None:
                options["heading"] = heading
            if decorated:
                options["heading_size"] = "100%"
            hstyle = groups[heading].get("design", {}) if heading is not None else {}
            colors = palette(style, hstyle) if polish else {}
            leading = line_height if line_height is not None or not polish else style.get("leading") or "1.8"
            try:
                plan = propose(parts, inventory, outline, body=body, replace=replace, **options,
                               pairs="auto", photo_tags=photo_tags, breaks=breaks, skip=skip, split=split,
                               line_height=leading, caption_color=caption_color or colors.get("caption"),
                               validate=True)
            except PlanError as exc:
                if exc.code not in {"HEADING_SHAPE", "FRAME_SHAPE", "SLOT_MISMATCH", "FLOW_PATH", "FLOW_SLOTS",
                                    "IMAGE_SOURCE", "PAIR_SOURCE"}:
                    raise
                rejected.append({"code": exc.code, **exc.context})
                failed = exc
                if exc.context.get("group") == body:
                    break
                continue
            valid = True
            break
        if valid:
            break
    else:
        if failed:
            raise failed
        raise PlanError("NO_HEADING", "无法确认独立小标题原型，请用 propose 指定", refs=outline["headings"])
    if polish:
        plan["polish"] = {"heading": colors.get("heading"), "compact": bool(compact)}
    used = {source for source, _ in plan["groups"]}
    used.update(plan.get("pair_sources", {}).values())
    used.update(plan.get("image_sources", {}).values())
    actual = [item for _, items in plan["groups"] for item in items if isinstance(item, tuple)]
    paired = {i for pair in actual for i in pair}
    story = {}
    if polish and rhythm:
        plan["rhythm"], story = spacing(parts, outline, plan, photo_tags or {}, breaks,
                                        body_px=style.get("fontPx"), tail=sum(replace) == len(groups))
        if decorated and compact and units * (hstyle.get("fontPx") or 16) > 288*.88-4:
            plan["rhythm"]["titleWidth"] = 92
            story["wideHeading"] = True
        if long and style.get("widthRatio", 1) < .75:
            story["review"].append({"code":"NARROW_BODY", "group":body})
        frames = [n+replace[0] for n,(source, _) in enumerate(plan["groups"]) if source == body]
        if len(frames) >= 4 and style.get("bordered"):
            story["review"].append({"code":"REPEATED_FRAME", "groups":frames})
    report = {"body": body, **options, "palette": colors, "pairs": actual,
              "shared_captions": outline.get("shared_captions", {}),
              "unpaired": [pair for pair in pairs if pair not in actual],
              "story": story,
              "ranking": [{"group": row[1], "score": rank(row)} for row in bodies[:5]],
              "rejected": rejected,
              "single": [i for i in photos if i not in paired],
              "unused": [i for i in indices if i not in used],
              "check": [i for i in indices if groups[i].get("design", {}).get("review")]}
    return plan, report
