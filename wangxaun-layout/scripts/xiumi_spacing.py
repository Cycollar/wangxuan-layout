"""Suggest spacing between source items. Never reorder text or synthesize headings."""

import re

from xiumi_layout import photo_context


QUESTION = re.compile(r"^(?:问|Q)\s*\d*\s*[：:]", re.I)
ANSWER = re.compile(r"^(?:答|A)\s*\d*\s*[：:]", re.I)
DETAIL = re.compile(r"^(?:活动|报名|讲座|比赛|签到|集合|面向|参与)?(?:时间|地点|对象|方式|入口|联系人|主题|嘉宾|主讲人|截止日期)\s*[：:]")
LIST = re.compile(r"^(?:[-•●◆]|[（(]?[一二三四五六七八九十\d]+[)）、.．])")
CLOSING = re.compile(r"^(?:下一步[，,]|未来[，,]|今后[，,]|展望未来|让我们|期待与|期待你|欢迎大家)")


def _gap(left, right, changed_scene):
    if right == "heading":
        return 24
    if left == "heading":
        return 12
    if right == "caption":
        return 4
    if left == "caption":
        return 16
    if left == "lead" or right == "closing":
        return 18
    if left == right == "photo":
        return 16 if changed_scene else 8
    if "photo" in (left, right):
        return 14
    if (left, right) == ("question", "answer") or left == right and right in ("detail", "list"):
        return 6
    if left == right == "verse":
        return 4
    if right == "question":
        return 18
    return 12


def spacing(parts, outline, plan, photo_tags, breaks, *, body_px, tail):
    """Only numeric hints enter the compiled plan. Review cues stay local."""
    genre = outline["layout"]["genre"]
    scenes, _, protected = photo_context(parts, outline, plan["skip"], photo_tags)
    breaks = set(breaks)
    ratios = outline["layout"].get("ratios", {})
    ids = [i for i in range(1, len(parts)+1) if i not in plan["skip"]]
    roles, gaps, review = {}, {}, []
    lead = closing = None
    heads, caps = set(plan["headings"]), set(plan["captions"])
    for i in ids:
        value = parts[i-1].get("text", "").strip()
        role = "body"
        if i in heads:
            role = "heading"
        elif i in caps:
            role = "caption"
        elif "file" in parts[i-1]:
            role = "photo"
        elif QUESTION.match(value):
            role = "question"
        elif ANSWER.match(value):
            role = "answer"
        elif genre == "活动预告" and DETAIL.match(value):
            role = "detail"
        elif LIST.match(value):
            role = "list"
        elif genre == "节日推文" and len(value) <= 24:
            role = "verse"
        elif i == ids[0] and heads and len(value) <= 120:
            lead, role = i, "lead"
        elif i == ids[-1] and len(ids) > 1 and CLOSING.match(value):
            closing, role = i, "closing"
        roles[i] = role
    for a, b in zip(ids, ids[1:]):
        gap = _gap(roles[a], roles[b], scenes.get(a) != scenes.get(b))
        gaps[b] = max(18, gap) if b in breaks else gap

    # Surface runs worth checking in the existing template. A carousel needs an actual
    # native prototype, so this planner never builds one by hiding or clipping pictures.
    run = []
    for i in [*ids, None]:
        eligible = (roles.get(i) == "photo" and i not in protected
                    and i in scenes and ratios.get(i, 0) >= 1)
        if run and (not eligible or i in breaks or i != run[-1]+1 or scenes[i] != scenes[run[0]]
                    or abs(ratios[i]/ratios[run[0]]-1) > .06):
            if len(run) >= 3 and len({parts[j-1]["file"] for j in run}) == len(run):
                review.append({"code":"ALBUM_OPTION", "refs":run})
            run = []
        if eligible:
            run.append(i)
    dense = []
    for i in ids:
        ends = [0, *plan.get("splits", {}).get(i, []), len(parts[i-1].get("text", ""))]
        if roles[i] == "body" and any(b-a > 150 for a, b in zip(ends, ends[1:])):
            dense.append(i)
    if dense:
        review.append({"code":"LONG_BODY", "refs":dense})
    # Count single photos across top-level image groups as well as inside frames.
    album = {n for r in review if r["code"] == "ALBUM_OPTION" for n in r["refs"]}
    column = []
    ordered = [item for _, items in plan["groups"] for item in items]
    for item in [*ordered, None]:
        standalone = type(item) is int and roles[item] == "photo" and item not in protected
        if column and (not standalone or item in breaks or item != column[-1]+1 or
                       scenes.get(item) != scenes.get(column[-1])):
            if len(column) >= 3 and not set(column) <= album:
                review.append({"code":"PHOTO_COLUMN", "refs":column})
            column = []
        if standalone:
            column.append(item)
    # A single modest bottom gap only when the replacement actually reaches the end.
    hints = {"gaps":gaps, "tail":12 if tail else None, "bodyPx":body_px}
    return hints, {"lead":lead, "closing":closing, "review":review}
