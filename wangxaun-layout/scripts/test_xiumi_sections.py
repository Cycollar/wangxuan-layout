"""Local article planning, input sheets and full-resolution review boards."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image, ImageChops

from xiumi_fast import FastLayout, prepare_word
from xiumi_plan import make_plan
from xiumi_proofs import phone_sheets, photo_sheets
from xiumi_runlog import append_entries, timing_report


def strong(text):
    return {"text": text, "runs": [{"text": text, "bold": True}]}


class SectionsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.fast = f = FastLayout(None, self.home / "run.jsonl")
        f.log.touch()
        f.cache.mkdir()
        f.inventory = {"groups": [{"slots":[{"kind":"text"}]},
                                  {"candidates":{"headingCandidate":True}}, {}, {}]}
        self.photos = []
        for i, size in enumerate(((80,60),(60,80),(61,80),(32,80),(60,80))):
            path = self.home / f"image-{i}.jpg"
            Image.new("RGB",size,"navy").save(path)
            self.photos.append({"file":path})

    def test_report_merges_nested_durations_and_excludes_unrelated_data(self):
        log = self.fast.log
        events = []
        for second, stage, status, ms in [(0,"run","start",0),(2,"create","start",0),
                                         (4,"upload","ok",1000),(6,"create","ok",4000),
                                         (9,"save","error",1000),(12,"save","error",1000)]:
            events.append(dict(time=f"2026-01-01T00:00:{second:02}.000Z", source="agent",
                               stage=stage, status=status, detail="原文不可进报告"))
            if ms:
                events[-1]["elapsed_ms"] = ms
            if status == "error":
                events[-1]["code"] = "STALE_DRAFT"
        events.append(dict(time="2026-01-01T00:00:50.000Z", source="browser", stage="open"))
        append_entries(log, events)
        original = log.read_bytes()
        report = timing_report(log)
        self.assertEqual(report["wall_ms"], 12000)
        self.assertEqual(report["timed_ms"], 6000)
        self.assertEqual(report["untimed_ms"], 6000)
        self.assertEqual(report["outside_preview_ms"],6000)
        self.assertEqual(report["stage_ms"], {"create":4000,"upload":1000,"save":2000})
        self.assertEqual(report["longest_gaps"][0]["ms"], 2000)
        self.assertEqual(report["errors"], [{"stage":"save","code":"STALE_DRAFT","count":2}])
        self.assertNotIn("原文", str(report))
        self.assertEqual(log.read_bytes(), original)

    def test_report_parallel_read_and_nested_proof_are_not_added_twice(self):
        log = self.fast.log
        append_entries(log,[dict(time=f"2026-01-01T00:00:{s:02}.000Z", source="agent",
                                 stage=stage, status="ok", elapsed_ms=ms)
                            for s,stage,ms in ((4,"labels",3000),(3,"read_word",3000),
                                               (7,"cover_options",1000),(8,"pick",4000),
                                               (12,"preview_capture",2000))])
        report=timing_report(log)
        self.assertEqual(report["wall_ms"],12000)
        self.assertEqual(report["timed_ms"],10000)
        self.assertEqual(report["preview_ms"],2000)
        self.assertEqual(report["outside_preview_ms"],8000)
        self.assertEqual(report["stage_ms"]["cover_options"],1000)

    def test_numbered_story_with_optional_pairs_and_unfilled_credits(self):
        f = self.fast
        f.source([strong("活动回顾"), {"text":"导语"}, strong("01 交流"),
                  {"text":"正文"}, self.photos[0], {"text":"图后"}, strong("02 走访"),
                  {"text":"第二节"}, *self.photos[1:3], {"text":"结语"},
                  {"text":"文字 | 甲"}, {"text":"摄影｜\n排版：乙"}, {"text":"审核 | \n责编 | "}])
        self.assertEqual(f.outline["images"],[5,9,10])
        self.assertEqual(f.outline["names"], {"文字":"甲","摄影":"","排版":"乙","审核":"","责编":""})
        self.assertEqual(f.outline["pairs"],[(9,10)])
        self.assertIn("[3] **01 交流**",f.reading)
        opts = dict(heading=1,body=2,frame=(3,0,4),intro=0,closing=(11,3),replace=(0,4))
        self.assertEqual(f.propose(**opts)["groups"][4],(2,[8,9,10]))
        result = f.propose(**opts,pairs=True,heading_size="100%")
        self.assertEqual(result["groups"],[(0,[2]),(1,[None,3,None]),(2,[4,5,6]),
                                           (1,[None,7,None]),(2,[8,(9,10)]),(3,[11])])
        self.assertEqual(set(result["skip"]),{1,12,13,14})
        self.assertEqual(result["fit_headings"],{1:"100%"})
        self.assertIsNone(f.plan)
        self.assertFalse(f.composed)
        self.assertIsNone(f.session)
        result["groups"].pop()
        with self.assertRaisesRegex(ValueError,"SOURCE_ORDER"):
            make_plan(f.parts, **result)

    def test_ambiguous_roles_stay_in_body(self):
        f = self.fast
        f.source([strong("我在校园里。"), {"text":"摄影：介绍如何拍摄"}, {"text":"01 列表项目"},
                  {"text":"正文"}, {"text":"审核 | 甲"}, {"text":"审核 | 乙"}])
        self.assertIsNone(f.outline["title"])
        self.assertEqual(f.outline["headings"],[])
        self.assertEqual(f.outline["credits"],[])
        self.assertEqual(f.outline["check"][0][0],3)
        p=f.propose(body=0,replace=(0,1),breaks=[4])
        self.assertEqual(p["groups"],[(0,[[1,2,3]]),(0,[[4,5,6]])])
        self.assertFalse(p["skip"])
        self.assertFalse(f.outline["names"])
        f.source([strong("标题"),strong("一、分节"),{"text":"正文"}])
        corrected = dict(f.outline, title=None)
        self.assertEqual(f.propose(body=2,heading=0,replace=(0,2),outline=corrected)["groups"],
                         [(2,[1]),(0,[2]),(2,[3])])
        self.assertEqual(f.outline["title"],1)

    def test_pairing_never_crosses_a_paragraph_or_reuses_a_slot(self):
        f = self.fast
        f.source([self.photos[1],self.photos[1],self.photos[3],self.photos[2],
                  {"text":"图后文字"},self.photos[4]])
        self.assertFalse(f.outline["pairs"])
        opts=dict(body=2,frame=(0,1,2),replace=(0,3))
        for kwargs in ({"pairs":[(4,6)]}, {"pairs":[(4,5)]}, {"pairs":[(1,2),(2,3)]},
                       {"pairs":[(2,3)],"breaks":[3]}, {"pairs":[(2,3)],"skip":{2:"已移出"}},
                       {"outline":dict(f.outline,title=3)}, {"breaks":[5,5]}, {"closing":(5,8)}):
            with self.subTest(options=kwargs), self.assertRaises(ValueError):
                f.propose(**opts,**kwargs)
        with self.assertRaises(ValueError):
            f.propose(body=2,flow=(0,1),pairs=[(1,2)],replace=(0,2))

    def test_multiphoto_caption_requires_source_check(self):
        f=self.fast
        f.source([*self.photos[1:3], {"text":"图1 合影","captionSource":"word_field"},
                  self.photos[0], {"text":"图2 现场","captionSource":"adjacent_label"}])
        self.assertFalse(f.outline["captions"])
        self.assertEqual([i for i,_ in f.outline["check"]],[3,5])
        opts=dict(body=2,frame=(0,1,2),replace=(0,3),pairs=True)
        p=f.propose(**opts,outline=dict(f.outline,captions=[3,5]))
        self.assertEqual(p["groups"],[(2,[(1,2),3,4,5])])
        self.assertEqual(p["captions"],[3,5])
        with self.assertRaises(ValueError):
            f.propose(**opts,outline=dict(f.outline,captions=[3]),breaks=[3])

    def test_closing_cannot_split_a_pair_or_its_shared_caption(self):
        f = self.fast
        f.source([*self.photos[1:3], {"text":"图1 交流", "captionSource":"word_style"},
                  {"text":"后续总结。"}])
        opts = dict(body=2, frame=(0,1,2), replace=(0,4))
        shared = dict(shared_captions={3:[1,2]}, pairs="auto")
        for start in (2,3):
            with self.subTest(start=start):
                with self.assertRaisesRegex(ValueError, "SHARED_CAPTION") as e:
                    f.propose(**opts, **shared, closing=(start,3))
                self.assertIn(start, e.exception.context["refs"])
        valid = f.propose(**opts, **shared, closing=(4,3))
        self.assertEqual(valid["groups"], [(2,[(1,2),3]), (3,[4])])
        f.source([*self.photos[1:3], {"text":"后续总结。"}])
        for mode in (True, [(1,2)]):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError,"PAIR_ORDER"):
                f.propose(**opts, pairs=mode, closing=(2,3))
        self.assertEqual(f.propose(**opts, pairs="auto", closing=(2,2))["groups"],
                         [(2,[1]),(2,[2,3])])
        self.assertIsNone(f.plan)
        self.assertFalse(f.composed)

    def test_word_caption_and_parallel_photo_proof(self):
        docx=self.home / "稿件.docx"
        with ZipFile(docx,"w") as z:
            z.writestr("word/document.xml", """<w:document
              xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
              xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
              xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><w:body>
              <w:p><w:r><w:drawing><a:blip r:embed="i"/></w:drawing></w:r></w:p>
              <w:p><w:pPr><w:pStyle w:val="caption"/></w:pPr><w:r><w:t>同学合影</w:t></w:r></w:p>
              </w:body></w:document>""")
            z.writestr("word/_rels/document.xml.rels",
                       '<Relationships><Relationship Id="i" Target="media/p.jpg"/></Relationships>')
            z.write(self.photos[0]["file"],"word/media/p.jpg")
        f = self.fast
        sizes = {}
        parts,warnings,proofs=prepare_word(docx,f.cache,sizes=sizes)
        self.assertFalse(warnings)
        self.assertTrue(proofs["sheets"][0].exists())
        self.assertFalse(proofs["unreadable"])
        self.assertEqual(sizes,{Path(parts[0]["file"]):(80,60)})
        with patch("xiumi_plan.photo_size", side_effect=AssertionError("reopened Word image")):
            f.source(parts,_sizes=sizes)
        self.assertEqual(f.outline["captions"],[2])
        self.assertEqual(f.propose(body=2,flow=(0,1),replace=(0,3))["captions"],[2])

    def test_large_word_orders_assets_and_reuses_sizes_across_sheets(self):
        docx = self.home/"多图.docx"
        ids = [*range(13),0]
        with ZipFile(docx,"w") as z:
            z.writestr("word/document.xml", """<w:document
              xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
              xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
              xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><w:body>""" +
              "".join(f'<w:p><w:r><w:drawing><a:blip r:embed="i{i}"/></w:drawing></w:r></w:p>'
                      for i in ids) + "</w:body></w:document>")
            z.writestr("word/_rels/document.xml.rels", "<Relationships>" +
                "".join(f'<Relationship Id="i{i}" Target="media/{i}.jpg"/>' for i in range(13)) +
                "</Relationships>")
            for i in reversed(range(13)):
                z.write(self.photos[i%5]["file"], f"word/media/{i}.jpg")
        f, sizes = self.fast, {}
        parts,warnings,proofs=prepare_word(docx,f.cache,sizes=sizes)
        self.assertFalse(warnings or proofs["unreadable"])
        self.assertEqual(len(proofs["sheets"]),2)
        self.assertEqual(len(sizes),13)
        self.assertEqual([Path(p["file"]).name for p in parts],[f"image-{i+1:02d}.jpg" for i in ids])
        self.assertEqual([Path(p["file"]).read_bytes() for p in parts],
                         [self.photos[i%5]["file"].read_bytes() for i in ids])
        with patch("xiumi_plan.photo_size",side_effect=AssertionError("read twice")):
            f.source(parts,_sizes=sizes)

    def test_sheet_sizes_preserve_orientation_and_expire_on_reread(self):
        f = self.fast
        path = self.home/"图.png"
        broken = self.home/"坏图.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB",(240,120),"blue").save(path,exif=exif)
        broken.write_bytes(b"not a jpeg")
        parts = [{"file":path},{"file":broken},{"file":path},{"file":broken}]
        sizes = {}
        proofs = photo_sheets(parts,f.cache,sizes=sizes)
        self.assertEqual(proofs["unreadable"],[2,4])
        self.assertEqual(sizes,{path:(120,240),broken:None})
        with patch("xiumi_plan.photo_size", side_effect=AssertionError("second read")):
            f.source(parts,_sizes=sizes)
        self.assertEqual(f.outline["layout"]["ratios"],{1:0.5,3:0.5})
        self.assertEqual([i for i,_ in f.outline["check"]],[2,4])
        Image.new("RGB",(360,240),"red").save(path)
        f.source(parts)
        self.assertEqual(f.outline["layout"]["ratios"],{1:1.5,3:1.5})
        self.assertIn("360×240",f.reading)

    def test_sheets_keep_repeats_and_flag_missing_photos(self):
        f = self.fast
        expected = self.photos[1]["file"].read_bytes()
        f.source([{"text":"原稿"},self.photos[1],{"file":None},*([self.photos[1]]*11)])
        with patch.object(Image,"open",wraps=Image.open) as opened:
            result=f.photos()
        self.assertEqual(sum(call.args[0] == self.photos[1]["file"] for call in opened.call_args_list),1)
        self.assertEqual(result["unreadable"],[3])
        self.assertEqual(len(result["sheets"]),2)
        self.assertEqual(expected,self.photos[1]["file"].read_bytes())

    def test_concurrent_photos_keep_source_order_when_first_finishes_last(self):
        from threading import Event
        first, second = self.photos[:2]
        ready = Event()
        original = Image.open

        def delayed(path, *args, **kwargs):
            if path == first["file"]:
                self.assertTrue(ready.wait(5))
            if path == second["file"]:
                ready.set()
            return original(path, *args, **kwargs)

        with patch.object(Image, "open", side_effect=delayed), patch("xiumi_proofs._sheet") as draw:
            photo_sheets([first, {"text":"正文"}, second, first], self.fast.cache)
            self.assertEqual([name for name, _ in draw.call_args.args[0]],
                             ["#01    80 x 60", "#03    60 x 80", "#04    80 x 60"])

    def test_review_boards_preserve_each_screen_pixel(self):
        paths=[]
        for index in range(7):
            path=self.home/f"phone-{index:03}.png"
            im = Image.new("RGB",(375,620),(index*40,13,205))
            im.putpixel((374,619),(255,255,0))
            im.save(path)
            paths.append(path)
        boards=phone_sheets(paths)
        self.assertEqual(len(boards),2)
        for i,path in enumerate(paths):
            x, y = 10+i%3*385, 38+(i%6//3)*658
            with Image.open(boards[i//6]) as board, Image.open(path) as original:
                part = board.crop((x,y,x+375,y+620))
                self.assertIsNone(ImageChops.difference(part,original).getbbox())
