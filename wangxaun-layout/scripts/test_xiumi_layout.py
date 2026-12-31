"""Offline checks for local suggestions, safety boundaries and editorial overrides."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from xiumi_layout import split_points, template_brief
from xiumi_plan import make_plan
from xiumi_sections import propose, summarize


def suggest(parts, **opts):
    _, outline = summarize(parts)
    return propose(parts, {"groups": [{}]}, outline, body=0, replace=(0, 1), **opts)


class LayoutTests(unittest.TestCase):
    @patch("xiumi_plan.photo_size", side_effect=[(4096,3072)]*2 + [(3271,2739),(3428,2200)])
    def test_landscape_grid(self, size):
        parts = [{"file": f"{i}.jpg"} for i in range(4)]
        _, outline = summarize(parts)
        def plan(**opts):
            return propose(parts, {"groups": [{}]}, outline, body=0, replace=(0, 1),
                           frame=(1, 0, 2), pairs="auto", **opts)
        self.assertEqual(plan()["groups"], [(0, [(1, 2), (3, 4)])])
        rows = make_plan(parts, **plan())["blocks"][0]["slots"]
        self.assertEqual(rows[0]["leftWidth"], 50)
        self.assertAlmostEqual(rows[1]["leftWidth"], 43.4, delta=0.1)
        self.assertEqual(plan(photo_tags={1:"合影", 2:"领学", 3:"自述", 4:"自述"})["groups"],
                         [(0, [1, 2, (3, 4)])])
        self.assertEqual(size.call_count, 4)

    def test_genres_and_overrides(self):
        for title, genre in [
            ("喜报 | 荣获一等奖", "喜报"), ("报名通知", "活动预告"), ("人物专访", "人物采访"),
            ("备考攻略", "经验分享"), ("二十四节气", "节日推文"), ("活动回顾", "活动回顾"),
            ("学院开展冬日送暖行活动", "学院新闻"),
        ]:
            layout = summarize([{"text": title}, {"text": "学院举行座谈会"}])[1]["layout"]
            self.assertEqual(layout["genre"], genre)
            self.assertTrue(layout["style"])
        self.assertEqual(summarize([{"text": "喜报"}], "学院新闻")[1]["layout"]["genre"], "学院新闻")
        with self.assertRaises(ValueError):
            summarize([], "未知")

    def test_split_respects_source_and_protected_content(self):
        a, b = "消息" * 42 + "。", "随后" + "活动" * 41 + "。"
        content = [{"text": a + b, "runs": [
            {"text": a[:30]}, {"text": a[30:] + b[:5], "bold": True}, {"text": b[5:]}]}]
        before = deepcopy(content)
        opts = suggest(content)
        self.assertEqual(opts["splits"], {1: [len(a)]})
        para = make_plan(content, **opts)["blocks"][0]["slots"][0]["paragraphs"]
        self.assertEqual(["".join(r["text"] for r in p["runs"]) for p in para], [a, b])
        self.assertEqual([r["text"] for p in para for r in p["runs"] if r.get("bold")], [a[30:], b[:5]])
        self.assertEqual(content, before)
        self.assertNotIn("splits", suggest(content, split=False))
        for p in [{"text": a + b, "runs": [{"text": a+b, "href": "https://example.invalid"}]},
                  {"text": "“" + a + b + "”"}, {"text": "问：" + a + b}, {"text": "01、" + a + b},
                  {"text": a + "\n" + b}, {"text": a + b, "captionSource": "word_style"},
                  {"text": "字" * 400}, {"text": "字" * 149 + "。短句。"}]:
            self.assertFalse(split_points(p))
        for cuts in ([-1], [2], [len(a), len(a)], [], [True]):
            with self.assertRaises(ValueError):
                suggest(content, split={1: cuts})
        with self.assertRaises(ValueError):
            make_plan(content, [(0, [1])], (0, 1), captions=[1], splits={1: [len(a)]})

    def test_long_story_and_no_cut_in_quotes(self):
        text = "正文" * 40 + "。“" + "内容" * 35 + "。还没结束。”" + "随后" + "交流" * 40 + "。"
        for cut in split_points({"text": text}):
            self.assertFalse(text.index("“") < cut < text.index("”"))
        story = {"text": ("老师分享" * 19 + "。") * 18}
        opts = suggest([story])
        self.assertGreater(len(opts["splits"][1]), 5)
        self.assertEqual(suggest([story], split={1: opts["splits"][1][:1]})["groups"], [(0, [1])])

    @patch("xiumi_plan.photo_size", return_value=(600, 800))
    def test_pairing_protects_scenes_breaks_and_captions(self, size):
        photos = [{"file": f"{i}.jpg"} for i in range(4)]
        opts = dict(frame=(0, 1, 2), pairs="auto")
        def slots(parts, **kw):
            return suggest(parts, **opts, **kw)["groups"][0][1]
        self.assertEqual(slots(photos), [(1, 2), (3, 4)])
        self.assertEqual(size.call_count, 4)
        self.assertEqual(slots(photos, photo_tags={1: "合影", 2: "交流", 3: "交流", 4: "送暖"}),
                         [1, (2, 3), 4])
        self.assertEqual(slots(photos, breaks=[2]), [1])
        self.assertEqual(slots(photos, skip={1: "封面"}), [(2, 3), 4])
        self.assertEqual(slots(photos + [{"text": "图1 现场", "captionSource": "word_field"}]),
                         [1, 2, 3, 4, 5])
        self.assertEqual(suggest(photos, pairs="auto", flow=(0, 1))["groups"], [(0, [1, 2, 3, 4])])
        self.assertEqual(slots([{"text": "人物专访"}, *photos]), [1, 2, 3, 4, 5])
        with self.assertRaises(ValueError):
            slots(photos, photo_tags={5: "合影"})

    @patch("xiumi_plan.photo_size", side_effect=[(800, 600), (600, 800), (600, 800)])
    def test_template_hints_are_numbered_without_reordering(self, size):
        parts = [{"text": "校园活动回顾"}, {"text": "正文。" * 66}, *[{"file": f"{i}.jpg"} for i in range(3)]]
        _, outline = summarize(parts)
        rows = [{"title": "冬季"}, {"title": "校园回顾 简约 双图"}, {"title": "通栏"}]
        expected = deepcopy(rows)
        fit = template_brief(outline, rows)
        self.assertEqual(fit["photos"], {"横": 1, "竖": 2, "方": 0})
        self.assertEqual(fit["titleHints"], {"2": ["题材", "长文", "组图"], "3": ["横图"]})
        self.assertEqual(rows, expected)
        self.assertEqual(size.call_count, 3)
        self.assertEqual(template_brief({}, rows), {})

    @patch("xiumi_plan.photo_size", return_value=(1200,900))
    def test_group_hint_precedes_caption_confirmation_but_does_not_pair(self, size):
        parts = [{"file":f"p{i}.jpg"} for i in range(4)]
        caption = {"text":"图1 活动现场","captionSource":"word_style"}
        outline = summarize([*parts,caption], "活动回顾")[1]
        hints = template_brief(outline, [{"title":"校园回顾 四宫格"}])
        self.assertEqual(hints["titleHints"], {"1":["题材","组图"]})
        self.assertIn("图注", hints["needs"])
        self.assertFalse(outline["layout"]["pairs"])
        separate = summarize([parts[0],caption,parts[1]], "活动回顾")[1]
        self.assertNotIn("组图",template_brief(separate,[])["needs"])
