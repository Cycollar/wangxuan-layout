"""Editorial regression cases, without signing in or decoding photos a second time."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from xiumi_design import arrange, luminance, palette, rgb
from xiumi_layout import auto_pairs, split_points
from xiumi_plan import make_plan
from xiumi_sections import summarize


def heading(value):
    return {"text":value, "runs":[{"text":value, "bold":True}]}


def sample(parts, genre, **options):
    parts = [{"text":p} if isinstance(p,str) else p for p in parts]
    original = deepcopy(parts)
    info = {"bordered":True, "fontPx":18, "background":"#fff", "ink":"#222"}
    frame = {"design":info,
             "slots":[{"kind":"text", "plain":"示例正文。", "itemPath":["col1","items",0]}],
             "candidates":{"frameCandidates":{"text":[0],"image":[1],"pair":[2]}}}
    title = {"slots":[{"kind":"text", "plain":"小标题"}]}
    outline = summarize(parts, genre)[1]
    p, d = arrange(parts, {"groups":[frame,title]}, outline, replace=(0,2), **options)
    result = make_plan(parts, **p)
    assert original == parts
    return p, d, result


class SpacingTests(unittest.TestCase):
    def test_news_lead_headings_closing_and_opt_out(self):
        parts = [heading("学院新闻"), "同学们走进实验室。", heading("01 现场交流"),
                 "老师介绍仪器。", "同学们动手操作。", "下一步，学院将继续开展交流。", "摄影 | 甲"]
        p, d, r = sample(parts, "学院新闻")
        self.assertEqual(d["story"], {"lead":2,"closing":6,"review":[]})
        self.assertEqual(p["rhythm"]["gaps"], {3:24,4:12,5:12,6:18})
        self.assertEqual(r["rhythm"], {"bodyPx":18, "tail":12})
        self.assertEqual(p["groups"], [(0,[2]),(1,[3]),(0,[4,5,6])])
        for choice in ({"rhythm":False},{"polish":False}):
            plain,_,plan = sample(parts, "学院新闻",**choice)
            self.assertNotIn("rhythm",plan)
            self.assertEqual(plain["groups"],p["groups"])

    def test_genre_interview_schedule_list_and_verse(self):
        for genre, rows, gaps in [
            ("人物采访", ["问：出发点是什么？", "答：好奇。", "Q2: 遇到了哪些困难？","A2: 时间紧。"], [6,18,6]),
            ("活动预告", ["活动时间：周五", "活动地点：报告厅", "报名方式：现场","欢迎大家参与。"], [6,6,18]),
            ("经验分享", ["（一）阅读资料","（二）写下想法","（三）整理实践"], [6,6]),
            ("节日推文", ["月光洒在湖面","风吹动树梢","我们在路上"], [4,4]),
        ]:
            with self.subTest(genre):
                p, _, plan = sample(rows, genre)
                self.assertEqual(list(p["rhythm"]["gaps"].values()),gaps)
                self.assertEqual([s["paragraphs"][0]["runs"][0]["text"]
                                  for s in plan["blocks"][0]["slots"]], rows)

    @patch("xiumi_plan.photo_size",return_value=(600,800))
    def test_award_grouping_and_mixed_scene(self,size):
        photos = [{"file":f"{i}.jpg"} for i in range(5)]
        p,d,plan = sample(["获奖名单。", *photos], "喜报",
                          photo_tags={2:"展示/近景",3:"展示/近景",4:"展示/细节",5:"领奖/合照",6:"奖状"})
        self.assertEqual(d["pairs"],[(3,4)])
        self.assertEqual(d["single"],[2,5,6])
        self.assertEqual(size.call_count,5)
        self.assertEqual(p["rhythm"]["gaps"][5],16)
        self.assertEqual(len(plan["blocks"]),1)
        self.assertEqual(plan["blocks"][0]["slots"][2]["gap"],8)
        self.assertEqual(plan["blocks"][0]["frame"],[0,1,2])

    @patch("xiumi_plan.photo_size",return_value=(800,600))
    def test_same_scene_album_advice_never_converts_or_drops_images(self,size):
        photos = [{"file":f"{i}.jpg"} for i in range(3)]
        tags = {i:"体验/近景" for i in range(1,4)}
        p,d,_ = sample(photos,"活动回顾",photo_tags=tags)
        self.assertEqual(p["groups"],[(0,[(1,2),3])])
        self.assertEqual(d["story"]["review"],[{"code":"ALBUM_OPTION","refs":[1,2,3]}])
        for items, opts in [(photos,{"breaks":[2]}), (photos,{"photo_tags":{1:"主图",2:"体验",3:"体验"}}),
                            (photos + [{"text":"图1 现场","captionSource":"word_style"}],{}),
                            ([photos[0],photos[0],photos[2]],{})]:
            _,d,_ = sample(items,"活动回顾",**{"photo_tags":tags,**opts})
            self.assertFalse(d["story"]["review"])

    @patch("xiumi_plan.photo_size", return_value=(1200,900))
    def test_reviewed_shared_caption_keeps_grid_and_protected_shots(self,size):
        photos = [{"file":f"{i}.jpg"} for i in range(4)]
        parts = [*photos, {"text":"图1 现场","captionSource":"word_style"}, "图后正文。"]
        opts = {"shared_captions":{5:[1,2,3,4]}}
        self.assertEqual(sample(parts,"学院新闻")[1]["pairs"],[])
        p,d,plan = sample(parts,"学院新闻",**opts)
        self.assertEqual(p["groups"],[(0,[(1,2),(3,4),5,6])])
        self.assertEqual(p["captions"],[5])
        self.assertEqual(d["shared_captions"],opts["shared_captions"])
        _,_,cap,body = plan["blocks"][0]["slots"]
        self.assertEqual((cap["paragraphs"][0]["role"],cap["gap"],body["gap"]),("caption",4,16))
        self.assertEqual(sample(parts,"学院新闻",photo_tags={1:"合影",2:"海报"},**opts)[1]["pairs"],[(3,4)])
        self.assertEqual(sample(parts,"喜报",**opts)[1]["pairs"],[])
        for bad in ({5:[3,4]}, {5:[2,1,3,4]}, {6:[1,2,3,4]}, {0:[1,2]}, {True:[1,2]}, [5]):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "SHARED_CAPTION"):
                sample(parts,"学院新闻",shared_captions=bad)
        for conflict in ({"skip":{2:"另作封面"}},{"breaks":[3]},{"skip":{5:"移出"}},{"breaks":[5]}):
            with self.assertRaisesRegex(ValueError,"SHARED_CAPTION"):
                sample(parts,"学院新闻",**opts,**conflict)

    @patch("xiumi_plan.photo_size", side_effect=[(600,800),(622,800),(621,800)])
    def test_pair_quality_breaks_tie(self,size):
        parts = [{"file":f"{i}.jpg"} for i in range(3)]
        outline = summarize(parts)[1]
        self.assertEqual(auto_pairs(parts,outline,(),{},{}),[(2,3)])
        self.assertEqual(auto_pairs(parts,outline,(3,),{},{}),[(1,2)])

    @patch("xiumi_plan.photo_size", return_value=(1200,900))
    def test_odd_landscape_scene_keeps_opener_only_on_equal_quality(self,size):
        parts = [{"file":f"p{i}.jpg"} for i in range(5)]
        for n,expected in ((3,[1,(2,3)]),(4,[(1,2),(3,4)]),(5,[1,(2,3),(4,5)])):
            tags = dict.fromkeys(range(1,n+1),"互动")
            p,d,_ = sample(parts[:n],"活动回顾",photo_tags=tags)
            self.assertEqual(p["groups"],[(0,expected)])
        outline = summarize(parts[:3])[1]
        outline["layout"]["ratios"][3] = 1.5
        self.assertEqual(auto_pairs(parts[:3],outline,(),{},dict.fromkeys(range(1,4),"互动")),[(1,2)])

    def test_long_narrow_and_repeated_frames_are_flagged_without_reordering(self):
        parts = [{"text":"学院组织活动。"*26} for i in range(4)]
        box = {"slots":[{"kind":"text","itemPath":["col1","items",0],"plain":"示例。"}],
               "candidates":{"frameCandidates":{"text":[0],"image":[],"pair":[]}},
               "design":{"bordered":True,"widthRatio":.65}}
        p,d = arrange(parts,{"groups":[box]},summarize(parts)[1],replace=(0,1),breaks=(2,3,4))
        self.assertEqual(p["groups"],[(0,[i]) for i in range(1,5)])
        self.assertEqual([r["code"] for r in d["story"]["review"]],["NARROW_BODY","REPEATED_FRAME"])

    @patch("xiumi_plan.photo_size", return_value=(1200,900))
    def test_column_review_covers_standalone_groups_and_honors_breaks(self,size):
        parts = [{"text":"报道。"}, *[{"file":f"{i}.jpg"} for i in range(3)]]
        groups = [{"slots":[{"kind":"text","plain":"正文。"}]},
                  {"slots":[{"kind":"image"}],"design":{"standaloneImage":True}}]
        outline = summarize(parts)[1]
        for opts, expected in (({},[{"code":"PHOTO_COLUMN","refs":[2,3,4]}]),
                               ({"breaks":[3]},[]), ({"photo_tags":{2:"合影"}},[])):
            _, d = arrange(parts,{"groups":groups},outline,replace=(0,2),**opts)
            self.assertEqual(d["story"]["review"],expected)

    def test_grid_aligns_only_small_gutter_drift_inside_one_scene(self):
        photos = [{"file":f"{i}.jpg"} for i in range(4)]
        def widths(last, **opts):
            sizes=[(1200,900)]*3+[(last,900)]
            with patch("xiumi_plan.photo_size",side_effect=sizes):
                _,_,result=sample(photos,"活动回顾",**opts)
            return [s["leftWidth"] for s in result["blocks"][0]["slots"]]
        left,right=widths(1230)
        self.assertEqual(left,right)
        self.assertLessEqual(abs(left-50),.4)
        for opts in ({"rhythm":False},{"polish":False},
                     {"photo_tags":{1:"交流",2:"交流",3:"互动",4:"互动"}}):
            self.assertEqual(widths(1230,**opts),[50,49.38])
        self.assertEqual(widths(1500),[50,44.44])

    def test_sentence_balance_and_protection(self):
        def prose(*lengths):
            return "".join("文"*(n-1)+"。" for n in lengths)
        value = prose(65,50,65,70,55)
        cuts = split_points({"text":value})
        self.assertEqual(cuts,[115,180])
        paragraphs = [value[i:j] for i,j in zip([0,*cuts],[*cuts,len(value)])]
        self.assertEqual("".join(paragraphs),value)
        for prefix in ("Q2: ", "答：", "“", "（一）", "http://"):
            self.assertFalse(split_points({"text":prefix+value}))
        _,d,_ = sample([value], "学院新闻", split=False)
        self.assertEqual(d["story"]["review"],[{"code":"LONG_BODY","refs":[1]}])

    def test_caption_contrast_on_known_light_and_dark_backgrounds(self):
        for bg, ink in [("#fff","#222"),("#111","#eee"),("#fee","#421")]:
            c = palette({"background":bg,"ink":ink},{})["caption"]
            low,high = sorted([luminance(rgb(bg)),luminance(rgb(c))])
            self.assertGreaterEqual((high+.05)/(low+.05),4.5)
            self.assertLess(high-low,abs(luminance(rgb(bg))-luminance(rgb(ink))))
        self.assertNotIn("caption",palette({"ink":"#333","background":"url(x)"},{}))

    def test_bad_spacing_is_rejected(self):
        for hints in [{"gaps":{1:999}}, {"gaps":{1:"12px"}}, {"gaps":{0:12}}, {"gaps":{},"bodyPx":-1}]:
            with self.assertRaisesRegex(ValueError,"SPACING_VALUE"):
                make_plan([{"text":"正文"}],[(0,[1])],(0,1),rhythm=hints,polish={"heading":None,"compact":True})
