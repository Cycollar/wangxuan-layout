"""Local editorial suggestions. No network, image decoding or source mutation."""

from pathlib import Path
import re


# Type, high-signal text in title/lead, structural preference, candidate title cues.
STYLES = {
    "喜报": (r"喜报|斩获|荣获|获奖名单|获佳绩", "同框图文，奖项与合影单列", "喜报|表彰|荣誉"),
    "活动预告": (r"预告|招募|报名通知|报名通道|诚邀|招新|邀请函", "首屏突出时间地点，报名入口独立", "预告|招募|报名|邀请|通知"),
    "人物采访": (r"专访|人物访谈|人物风采|对话[｜|]|人物故事", "人物主图单列，保留问答", "人物|专访|访谈|风采"),
    "经验分享": (r"经验[帖贴谈]|经验分享|攻略|指南|备考心得|干货", "短节标题，长文宽栏，保留列表", "经验|攻略|指南|干货|目录"),
    "节日推文": (r"节日快乐|新年快乐|二十四节气|中秋佳节|元旦快乐|春节快乐", "主题插画单列，保留诗行", "节气|节日|祝福|佳节"),
    "活动回顾": (r"回顾|精彩瞬间|圆满落幕|花絮|现场直击|活动纪实", "现场组图，分节串联", "回顾|纪实|活动|花絮"),
    "学院新闻": (r"学院|召开|举行|开展|座谈|调研|会议", "清晰分节，现场组图与通栏合影", "新闻|简报|会议|校园|活动"),
}
SINGLE_FIRST = {"人物采访", "节日推文", "活动预告", "喜报"}
PROTECTED = re.compile(r"^(?:[问答QA]\s*\d*\s*[：:]|[-•●◆]|[（(]?[一二三四五六七八九十\d]+[)）、.．]|图\s*\d)", re.I)
# Split only after independent sentences, not after punctuation inside dialogue.
BOUNDARY = re.compile(r"[“‘「『（【《(”’」』）】》)]|[。！？]+")
TURN = re.compile(r"随后|接着|与此同时|此外|最后|下一步|会后|活动中|交流中|学院|同学们")
BRACKETS = dict(zip("“‘「『（【《(", "”’」』）】》)"))


def split_points(part):
    """Choose sentence boundaries near the target length, never inside quotations or links."""
    text = part["text"]
    if (len(text) <= 150 or "\n" in text or "\r" in text or PROTECTED.match(text.lstrip())
            or part.get("captionSource") or re.search(r'https?://|www\.|["]', text)
            or any(r.get("href") for r in part.get("runs", []))):
        return []
    stack, ends = [], []
    for match in BOUNDARY.finditer(text):
        token = match.group()
        if token in BRACKETS:
            stack.append(BRACKETS[token])
        elif stack and token == stack[-1]:
            stack.pop()
        elif not stack and token[0] in "。！？":
            pos = match.end()
            if pos < len(text) and not text[pos].isspace() and text[pos] not in "，、；：”’」』）】》)":
                ends.append(pos)
    if stack or not ends:
        return []
    # Optimize the whole paragraph so an attractive first cut cannot strand a dense tail.
    # Keep one earlier choice for sentences that alone exceed the preferred length.
    points = [0, *ends, len(text)]
    costs, parents = {0: 0}, {}
    for k, end in enumerate(points[1:], 1):
        for j in range(k-1, -1, -1):
            start = points[j]
            length = end-start
            if length < 38 or start not in costs:
                continue
            penalty = (length-105)**2 + 900 + max(0, length-150)**2 * 12 + 10000*(length > 150)
            if start and TURN.match(text, start):
                penalty -= 800
            cost = costs[start] + penalty
            if cost < costs.get(end, float("inf")):
                costs[end], parents[end] = cost, start
            if length > 150:
                break
    cuts, cursor = [], len(text)
    while parents.get(cursor):
        cursor = parents[cursor]
        cuts.append(cursor)
    return cuts[::-1]


def paragraphs(runs, cuts):
    """Slice by Python character offsets and keep all run attributes."""
    current, pos, index = [], 0, 0
    for run in runs:
        value = run["text"]
        offset = 0
        while index < len(cuts) and cuts[index] <= pos + len(value):
            stop = cuts[index] - pos
            current.append(dict(run, text=value[offset:stop]))
            yield current
            current = []
            offset = stop
            index += 1
        if offset < len(value):
            current.append(dict(run, text=value[offset:]))
        pos += len(value)
    if current:
        yield current


def profile(parts, outline, sizes, genre=None):
    if genre is None:
        # Specific headline signals take precedence over incidental words in the lead.
        samples = [p["text"][:90] for p in parts[:3] if p.get("text")]
        genre = next((name for text in samples for name, (pattern, _, _) in STYLES.items()
                      if re.search(pattern, text)), "学院新闻")
    if genre not in STYLES:
        raise ValueError("未知稿件类型，请核对类型名称")
    exclude = {outline["title"], *outline["headings"], *outline["credits"], *outline["captions"],
               *(i for i, _ in outline["check"])}
    counts, splits, review, ratios = dict.fromkeys("横竖方", 0), {}, [], {}
    for i, part in enumerate(parts, 1):
        if part.get("file"):
            size = sizes.get(Path(part["file"]))
            if size:
                w, h = size
                ratios[i] = round(w/h, 4)
                counts["横" if w > h else "方" if w == h else "竖"] += 1
        elif i not in exclude and len(part.get("text", "")) > 150:
            cuts = [] if genre == "节日推文" else split_points(part)
            if cuts:
                splits[i] = cuts
            if any(b-a > 150 for a, b in zip([0, *cuts], [*cuts, len(part["text"])])):
                review.append(i)
    return dict(genre=genre, style=STYLES[genre][1], photos=counts, splits=splits, long=review,
                ratios=ratios)


SOLO = {"合影", "单图", "主图", "海报", "截图", "全景", "远景", "证书", "二维码", "大合照",
        "主肖像", "全家福", "大合影", "合照", "奖状", "流程图", "长图", "时间表", "通栏", "封面"}


def photo_context(parts, outline, selected, photo_tags):
    images = set(outline["images"])
    if not isinstance(photo_tags, dict) or any(
            type(i) is not int or i not in images or not isinstance(tag, str)
            or not tag or tag != tag.strip() for i, tag in photo_tags.items()):
        raise ValueError("请按照片编号标注单图或场景")
    excluded = set(selected)
    captions = set(outline["captions"]) | {i for i, reason in outline["check"] if "图注" in reason}
    for i in captions.difference(outline.get("shared_captions", {})):
        while i > 1 and "file" in parts[i-2]:
            i -= 1
            excluded.add(i)
    # Optional scene/shot notation comes from reviewing the existing contact sheet.
    scenes, shots = {}, {}
    for i, tag in photo_tags.items():
        scene, sep, shot = tag.partition("/")
        if sep and (not scene.strip() or not shot.strip() or "/" in shot):
            raise ValueError("照片标注请用场景/景别")
        if scene.strip() in SOLO or shot.strip() in SOLO:
            excluded.add(i)
        scenes[i] = scene.strip()
        if sep:
            shots[i] = shot.strip()
    return scenes, shots, excluded


def auto_pairs(parts, outline, breaks, selected, photo_tags):
    """Maximize disjoint pairs, then prefer complementary shots and similar ratios."""
    scenes, shots, excluded = photo_context(parts, outline, selected, photo_tags)
    # In these genres only pair explicitly matched scenes.
    strict = outline["layout"]["genre"] in SINGLE_FIRST
    ratios = outline["layout"].get("ratios", {})
    weights = {}
    # Keep legacy portrait hints. Two consecutive rows form a four-photo grid.
    candidates = set(outline["neighbors"])
    for b, right in ratios.items():
        left = ratios.get(b-1, 0)
        if 1 <= min(left, right) and max(left, right) <= 1.9 and max(left, right) <= 1.4 * min(left, right):
            candidates.add((b-1, b))
    for a, b in candidates:
        if a in excluded or b in excluded or b in breaks:
            continue
        if scenes.get(a) != scenes.get(b) or strict and a not in scenes:
            continue
        if parts[a-1]["file"] == parts[b-1]["file"]:
            continue
        complement = a in shots and b in shots and shots[a] != shots[b]
        error = abs(ratios[a]/ratios[b]-1) if a in ratios and b in ratios else 0
        weights[b] = 10 * int(complement) - round(100*error)
    # For equally good rows in a confirmed landscape scene with no shot
    # preferences, keep its opening image full width when there is an odd one.
    # Never prefer a lead over an extra pair or better matched proportions.
    best = [(0, 0, 0)] * (len(parts)+1)
    chosen = set()
    for b in range(1, len(parts)+1):
        best[b] = best[b-1]
        if b in weights:
            count, quality, leads = best[b-2]
            start = b-1 not in weights and b+1 in weights
            opening = (start and b in scenes and ratios.get(b, 0) >= 1 and
                       not any(i in shots for i in (b-1,b,b+1)))
            candidate = (count+1, quality+weights[b], leads-int(opening))
            if candidate > best[b]:
                best[b] = candidate
                chosen.add(b)
    result, b = [], len(parts)
    while b:
        if b in chosen:
            result.append((b-1, b))
            b -= 2
        else:
            b -= 1
    return result[::-1]


def template_brief(outline, rows):
    """Surface visible title evidence without inferring slots or changing shop order."""
    if not outline:
        return {}
    layout = outline["layout"]
    genre = layout["genre"]
    needs = [(STYLES[genre][2], "题材")]
    if outline["headings"]:
        needs.append(("分节|章节|序号|目录|多段", "分节"))
    if layout["splits"] or layout["long"]:
        needs.append(("长文|简约|简洁|极简|阅读", "长文"))
    if layout["photos"]["横"]:
        needs.append(("大图|横图|通栏", "横图"))
    # A pending shared caption suppresses automatic pairing, not the need to
    # look for a suitable template in the one allowed sheet.
    photos = outline["images"]
    if layout["pairs"] or any(b == a+1 for a, b in zip(photos, photos[1:])):
        needs.append(("双图|双栏|组图|多图|拼图|四宫格|轮播", "组图"))
    if outline["captions"] or any("图注" in why for _, why in outline["check"]):
        needs.append(("图注|图说|图文", "图注"))
    if genre == "喜报":
        needs.append(("边框|带框|图文框", "同框"))
    matches = {}
    for number, row in enumerate(rows, 1):
        hits = [label for pattern, label in needs if re.search(pattern, row["title"])]
        if hits:
            matches[str(number)] = hits  # Playwright requires string object keys.
    return {"type": genre, "style": layout["style"], "photos": layout["photos"],
            "sections": len(outline["headings"]), "needs": [label for _, label in needs[1:]],
            "titleHints": matches}
