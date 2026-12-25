"""Offline review of the no-write component picker."""
from unittest import TestCase
from unittest.mock import patch

from xiumi_design import arrange, palette, luminance, rgb
from xiumi_sections import summarize
from xiumi_plan import make_plan


def text(value):
    return {"text":value, "runs":[{"text":value,"bold":True}]}


def group(value):
    return {"slots":[{"kind":"text","plain":value,"path":["txt1"]}]}


class DesignTests(TestCase):
    def test_fallback_skips_wrong_heading_shape_and_preserves_outline(self):
        parts = [text("01 开场"), {"text":"原稿正文。"}]
        groups = [group("示例正文。"), {"slots":[], "candidates":{"headingCandidate":True}},
                  group("小标题")]
        outline = summarize(parts)[1]
        p, d = arrange(parts, {"groups":groups}, outline, replace=(0,3))
        self.assertEqual(d["heading"], 2)
        self.assertEqual(d["rejected"], [{"group":1, "refs":[1], "code":"HEADING_SHAPE"}])
        self.assertEqual(p["groups"], [(2,[1]),(0,[2])])
        self.assertEqual(outline["headings"], [1])

    def test_reading_width_and_heading_lengths(self):
        parts = [text("01 走近实验室里的光学与电子信息世界"), {"text":"学术交流。"*130}]
        groups = [dict(group("正文。"*20), design={"widthRatio":.46}),
                  dict(group("正文。"*15), design={"widthRatio":.97}),
                  {"slots":[{"kind":k} for k in ("image","text","image")],
                   "candidates":{"headingCandidate":True}, "design":{"fontPx":20}},
                  dict(group("小标题"), design={"fontPx":15,"widthRatio":1})]
        _, d = arrange(parts, {"groups":groups}, summarize(parts)[1], replace=(0,4))
        self.assertEqual((d["body"],d["heading"]), (1,3))
        self.assertGreater(d["ranking"][0]["score"],d["ranking"][1]["score"])

    @patch("xiumi_plan.photo_size", return_value=(800,600))
    def test_standalone_only_when_unambiguous_and_not_award(self, size):
        parts = [{"text":"新闻正文。"}, {"file":"明确的单图.jpg"}, {"text":"图后正文。"}]
        image = {"slots":[{"kind":"image"}],"design":{"standaloneImage":True}}
        groups = [group("正文样例。"), image]
        p,d = arrange(parts, {"groups":groups}, summarize(parts)[1], replace=(0,2))
        self.assertEqual(d["image_group"],1)
        self.assertEqual(p["groups"],[(0,[1]),(1,[2]),(0,[3])])
        for examples, genre in [(groups, "喜报"), (groups+[image], "学院新闻")]:
            with self.assertRaises(ValueError):
                arrange(parts, {"groups":examples}, summarize(parts,genre)[1], replace=(0,len(examples)))

    def test_palette_respects_unknown_and_dark(self):
        for bg in ("#111", "transparent", "rgba(0,0,0,0.5)", None):
            style = {"background":bg,"ink":"#204780"}
            self.assertEqual(palette(style, style), {"primary":"#204780"})
        colors = palette({"background":"white","ink":"#111","border":"#852035"}, {})
        self.assertGreaterEqual(1.05/(luminance(rgb(colors["caption"]))+0.05),4.5)
        self.assertFalse(palette({"ink":"#333"}, {}))

    def test_scope_and_footer(self):
        parts = [{"text":"正文。"}]
        outline = summarize(parts)[1]
        groups = [group("示例正文。"),group("终审：张老师")]
        for replace in ((0,2), (0,0), (-1,1), (0,3)):
            with self.assertRaises(ValueError):
                arrange(parts, {"groups":groups}, outline, replace=replace)
        plan, report = arrange(parts, {"groups":groups}, outline, replace=(0,1),polish=False)
        self.assertNotIn("polish",plan)
        self.assertEqual(report["unused"], [])
        self.assertEqual(plan["groups"],[(0,[1])])
        with self.assertRaises(ValueError):
            arrange([text("喜报"),*parts], {"groups":groups},summarize([text("喜报"),*parts])[1],
                    replace=(0,1))

    def test_repeat_prefers_simple_heading(self):
        parts = [text("新闻"),text("01 开场"),{"text":"正文。"},text("02 交流"),
                 {"text":"交流。"},text("03 结束"),{"text":"结尾。"}]
        groups = [group("示例正文。"*10),group("小标题"),
                  {"slots":[{"kind":k} for k in ("image","text","image")],
                   "candidates":{"headingCandidate":True}}]
        for compact,expected in [(True,1),(False,2)]:
            p, d = arrange(parts, {"groups":groups}, summarize(parts)[1], replace=(0,3),compact=compact)
            self.assertEqual(d["heading"],expected)
            self.assertEqual(len(make_plan(parts,**p)["blocks"]),6)

    @patch("xiumi_plan.photo_size", return_value=(600,800))
    def test_pair_and_ambiguous_components(self, size):
        parts = [{"text":"交流。"}]+[{"file":f"{i}.jpg"} for i in range(4)]
        outline = summarize(parts)[1]
        candidates = {"text":[0],"image":[1],"pair":[2]}
        box = {"slots":[dict(kind="text",itemPath=["col1","items",0],plain="正文")],
               "candidates":{"frameCandidates":candidates}}
        opts = dict(replace=(0,1), photo_tags={2:"交流/全景",3:"交流/近景",4:"交流/细节",5:"送暖/近景"})
        p,d = arrange(parts,{"groups":[box]},outline,**opts)
        self.assertEqual(d["single"],[2,5])
        self.assertEqual(p["groups"],[(0,[1,2,(3,4),5])])
        candidates["image"].append(3)
        with self.assertRaises(ValueError):
            arrange(parts,{"groups":[box]},outline,**opts)
