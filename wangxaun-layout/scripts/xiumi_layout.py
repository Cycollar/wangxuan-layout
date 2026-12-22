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
    "学院新闻": (r"学院|召开|举行|开展|座谈|调研|会议", "清晰分节，横图与合影通栏", "新闻|简报|会议|校园|活动"),
}
SINGLE_FIRST = {"人物采访", "节日推文", "活动预告", "喜报"}
PROTECTED = re.compile(r"^(?:[问答QA]\s*[：:]|[-•●◆]|[（(]?[一二三四五六七八九十\d]+[)）、.．]|图\s*\d)")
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
    cuts, start, k = [], 0, 0
    while len(text) - start > 150:
        target = min(115, (len(text) - start) // 2)
        choices = []
        while k < len(ends):
            point = ends[k]
            size = point - start
            if size >= 38 and len(text) - point >= 38:
                penalty = abs(size - target) - 18 * bool(TURN.match(text, point))
                choices.append((penalty, point))
            if size >= 150:
                break
            k += 1
        if not choices:
            break
        start = min(choices)[1]
        cuts.append(start)
    return cuts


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
    counts, splits, review = dict.fromkeys("横竖方", 0), {}, []
    for i, part in enumerate(parts, 1):
        if part.get("file"):
            size = sizes.get(Path(part["file"]))
            if size:
                w, h = size
                counts["横" if w > h else "方" if w == h else "竖"] += 1
        elif i not in exclude and len(part.get("text", "")) > 150:
            cuts = [] if genre == "节日推文" else split_points(part)
            if cuts:
                splits[i] = cuts
            if any(b-a > 150 for a, b in zip([0, *cuts], [*cuts, len(part["text"])])):
                review.append(i)
    return dict(genre=genre, style=STYLES[genre][1], photos=counts, splits=splits, long=review)


def auto_pairs(parts, outline, breaks, selected, photo_tags):
    """Review tags from the existing contact sheet, e.g. {3:'单图', 4:'交流', 5:'交流'}."""
    images = set(outline["images"])
    if not isinstance(photo_tags, dict) or any(
            type(i) is not int or i not in images or not isinstance(tag, str)
            or not tag or tag != tag.strip() for i, tag in photo_tags.items()):
        raise ValueError("请按照片编号标注单图或场景")
    excluded = set(selected)
    captions = set(outline["captions"]) | {i for i, reason in outline["check"] if "图注" in reason}
    for i in captions:
        while i > 1 and "file" in parts[i-2]:
            i -= 1
            excluded.add(i)
    # Optional scene/shot notation comes from reviewing the existing contact sheet.
    solo = {"合影", "单图", "主图", "海报", "截图", "全景", "远景", "证书", "二维码", "大合照", "主肖像"}
    scenes = {}
    for i, tag in photo_tags.items():
        scene, sep, shot = tag.partition("/")
        if sep and (not scene.strip() or not shot.strip() or "/" in shot):
            raise ValueError("照片标注请用场景/景别")
        if scene.strip() in solo or shot.strip() in solo:
            excluded.add(i)
        scenes[i] = scene.strip()
    # In these genres only pair explicitly matched scenes.
    strict = outline["layout"]["genre"] in SINGLE_FIRST
    result = []
    for a, b in outline["neighbors"]:
        if a in excluded or b in excluded or b in breaks or result and a == result[-1][1]:
            continue
        if scenes.get(a) != scenes.get(b) or strict and a not in scenes:
            continue
        if parts[a-1]["file"] != parts[b-1]["file"]:
            result.append((a, b))
    return result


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
    if layout["pairs"]:
        needs.append(("双图|双栏|组图|多图|拼图", "组图"))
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
