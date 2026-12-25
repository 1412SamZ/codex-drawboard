import tempfile
import unittest
from pathlib import Path
from PIL import Image, ImageChops

from board import Board, center, line_ends, render


class DrawingTests(unittest.TestCase):
    def setUp(self):
        self.b = Board()
        self.a = self.b.add("client",220,240)
        self.z = self.b.add("db",710,240)
        self.e = self.b.link(self.a,self.z)

    def test_boundary_anchor_tracks_move(self):
        a,z = (self.b.find(k) for k in (self.a,self.z))
        self.assertEqual(line_ends(a,z),((323,240),(607,240)))
        z["y"] = 440
        self.assertGreater(line_ends(a,z)[0][1],240)
        self.assertEqual(center(-40,4000),(105,856))

    def test_duplicate_and_self_edges(self):
        self.assertIsNone(self.b.link(self.a,self.z))
        self.assertIsNone(self.b.link(self.a,self.a))
        self.assertEqual(len(self.b.doc["edges"]),1)

    def test_delete_undo_redo(self):
        self.b.remove(self.a)
        self.assertEqual(self.b.doc["edges"],[])
        self.b.history()
        self.assertEqual(self.b.find(self.e)["dst"],self.z)
        self.b.history(True)
        self.assertIsNone(self.b.find(self.a))

    def test_direction_and_full_labels(self):
        self.b.find(self.a)["name"]="客户端 SDK（iOS / Android & Web）"
        self.b.find(self.e)["name"]="写入"
        self.assertIn("N1「客户端 SDK（iOS / Android & Web）」 → N2「数据库 1」：写入",self.b.description())

    def test_export_has_all_object_types_not_editor_chrome(self):
        plain = render(self.b.doc)
        self.assertNotEqual(plain.getpixel((400,240)),plain.getpixel((20,20)))
        self.assertNotEqual(plain.getpixel((190,250)),plain.getpixel((20,20)))
        self.b.doc["ink"].append({"id":"i","points":[(40,60),(90,60)]})
        marked = render(self.b.doc)
        self.assertIsNotNone(ImageChops.difference(plain,marked).getbbox())
        self.assertNotEqual(marked.getpixel((62,60)),marked.getpixel((20,20)))
        self.assertIsNotNone(ImageChops.difference(marked,render(self.b.doc,selected=self.a)).getbbox())

    def test_fresh_draft_and_persistence(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"draft.json"
            self.b.save(p)
            self.assertEqual(Board(json.loads(p.read_bytes())).description(),self.b.description())
            self.assertEqual(p.stat().st_mode & 0o777,0o600)


if __name__=="__main__":
    unittest.main()
