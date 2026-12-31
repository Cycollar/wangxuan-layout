"""The comparison sheet is an offline proof. A zero count is not a safety guarantee."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from xiumi_fast import FastLayout
from xiumi_covers import _crop


class CoverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.photo = root/"封面测试.jpg"
        sample = Image.new("RGB",(2400,1200),"teal")
        sample.paste("red",(0,0,100,1200))
        sample.save(self.photo)
        self.rotated = root/"竖.jpg"
        exif = Image.Exif()
        exif[274] = 6
        sample.save(self.rotated,exif=exif)
        log = root/"run.jsonl"
        log.touch()
        self.f = FastLayout(None,log)
        self.f.cache.mkdir()
        self.f.source([{"text":"正文。"},{"file":self.photo}])

    def test_crops_are_in_original_coordinates(self):
        areas = {"face":[(799,200,100,100),(200,2,300,80)], "text":[(200,100,600,200)]}
        square = _crop((1000,600),1,areas)
        self.assertEqual(square,{"axis":"horizontal","percentPerEdge":20,"face":1,"text":0})
        wide = _crop((1000,600),2.35,areas)
        self.assertEqual((wide["face"],wide["text"]), (1,0))

    def test_batch_detects_cropped_content_but_never_picks_unseen_candidates(self):
        raw = self.photo.read_bytes()
        with patch("xiumi_covers._regions",return_value=[
                {"face":[(0,230,85,100)], "text":[(600,4,30,16)]},
                {"face":[], "text":[(610,290,60,40)]},
                {"face":[], "text":[]}, {"face":None, "text":[(610,290,60,40)]}]) as detect:
            proof = self.f.cover_options([2,2,2,2])
        self.assertEqual(detect.call_count,1)
        self.assertEqual(detect.call_args.args[0][0].size,(1280,640))
        self.assertEqual(proof["firstLook"],[2])
        row = proof["candidates"][0]
        self.assertEqual((row["wide"]["text"],row["wide"]["face"]), (1,0))
        self.assertEqual((row["square"]["text"],row["square"]["face"]), (0,1))
        self.assertTrue(Path(proof["preview"]).is_file())
        self.assertEqual(self.photo.read_bytes(),raw)
        self.assertFalse(self.f.assets or self.f.session)
        self.assertNotIn(self.photo.name,self.f.log.read_text(encoding="utf8"))

    def test_optional_detection_and_rotation(self):
        with patch("xiumi_covers._regions", side_effect=AssertionError("detection disabled")):
            proof = self.f.cover_options([2,self.rotated],detect=False)
        self.assertEqual(proof["firstLook"],[])
        first,second = proof["candidates"]
        self.assertEqual(first["square"]["axis"],"horizontal")
        self.assertEqual(second["size"],[1200,2400])
        self.assertEqual(second["square"]["axis"],"vertical")
        self.assertIsNone(second["square"]["face"])
        with Image.open(proof["preview"]) as im:
            self.assertGreater(im.width,1000)
            self.assertEqual(im.height,692)

    def test_invalid_candidates_stop_before_detection(self):
        with patch("xiumi_covers._regions", side_effect=AssertionError("invalid candidate")):
            for images in ("cover.png",[],[2]*7,[1],[True],[0],[3],[self.f.log]):
                with self.subTest(images=images),self.assertRaisesRegex(ValueError,"COVER_"):
                    self.f.cover_options(images)
        self.assertFalse(list(self.f.cache.glob("cover-options-*.png")))

    def test_only_local_proof_runs_on_worker_and_error_keeps_the_same_preview(self):
        from threading import Event, get_ident
        main = get_ident()
        started, release = Event(), Event()
        f = self.f
        f.shop = Mock()
        def detect(images):
            self.assertNotEqual(get_ident(),main)
            started.set()
            self.assertTrue(release.wait(5))
            return [{"face":[], "text":[]}]
        def select(number):
            self.assertEqual(get_ident(),main)
            self.assertTrue(started.wait(5))
            release.set()
            return {"title":"已选模板","access":"member"}
        f.shop.pick.side_effect=select
        with patch("xiumi_covers._regions",side_effect=detect):
            result=f.pick(2,covers=[2])
        self.assertEqual(len(result["covers"]["candidates"]),1)
        f.shop.pick.assert_called_once_with(2)
        f.shop.pick.reset_mock()
        reply=f.pick(3,covers=[f.log])
        self.assertEqual(reply["covers"]["code"],"COVER_IMAGE")
        self.assertEqual(reply["access"],"member")
        f.shop.pick.assert_called_once_with(3)
