"""Use a real FFmpeg clip, including tests seeded to fail."""
import base64
import copy
import json
from pathlib import Path
import shutil
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import shot_review as sr


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(shutil.which(x) for x in ("ffmpeg", "ffprobe")):
            raise unittest.SkipTest("FFmpeg and ffprobe are needed")
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.clip = cls.root / "clip.mp4"
        sr.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24",
                "-t", "2", "-an", "-c:v", "libx264", "-threads", "1", str(cls.clip)])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.manifest = self.root / "manifest.json"
        self.doc = {"version": 1, "title": "Review <script>alert(1)</script>", "shots": [
            {"id": "a", "title": "=evil", "source": "clip.mp4", "kind": "recorded-gameplay",
             "build": "toy-test-v1", "in_ms": 100, "out_ms": 1600, "camera": "<b>test</b>"}]}
        self.write()
        self.out = self.root / self._testMethodName

    def write(self):
        self.manifest.write_text(json.dumps(self.doc), encoding="utf-8")

    def test_valid_real_output_and_html_escaping(self):
        receipt = sr.review(self.manifest, self.out)
        self.assertEqual(receipt["sources"]["clip.mp4"]["sha256"], sr.sha256(self.clip))
        self.assertEqual(len(list((self.out / "frames").glob("*.png"))), 3)
        for p in (self.out / "frames").glob("*.png"):
            self.assertTrue(p.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(int.from_bytes(p.read_bytes()[16:20], "big"), 480)
        html = (self.out / "index.html").read_text()
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;b&gt;test&lt;/b&gt;", html)
        inline = re.findall(r'src="data:image/png;base64,([^"]+)"', html)
        self.assertEqual(len(inline), 3)
        self.assertEqual(base64.b64decode(inline[0]), (self.out / "frames/a-1.png").read_bytes())
        self.assertIn("'=evil", (self.out / "shotlist.csv").read_text())

    def test_range_overrun_no_partial_output(self):
        self.doc["shots"][0]["out_ms"] = 5000
        self.write()
        with self.assertRaisesRegex(sr.ReviewError, "exceeds source duration"):
            sr.review(self.manifest, self.out)
        self.assertFalse(self.out.exists())

    def test_missing_build_for_gameplay(self):
        del self.doc["shots"][0]["build"]
        self.write()
        with self.assertRaisesRegex(sr.ReviewError, "requires build"):
            sr.validate_manifest(self.manifest)

    def test_duplicate_id(self):
        self.doc["shots"].append(copy.deepcopy(self.doc["shots"][0]))
        self.write()
        with self.assertRaisesRegex(sr.ReviewError, "duplicate id"):
            sr.validate_manifest(self.manifest)

    def test_unknown_key(self):
        self.doc["shots"][0]["duration"] = 1
        self.write()
        with self.assertRaisesRegex(sr.ReviewError, "unknown"):
            sr.validate_manifest(self.manifest)

    def test_local_path_only(self):
        for source in ("../clip.mp4", "/tmp/foo.mp4", "https://example.com/clip.mp4"):
            self.doc["shots"][0]["source"] = source
            self.write()
            with self.assertRaisesRegex(sr.ReviewError, "relative local path"):
                sr.validate_manifest(self.manifest)

    def test_existing_output_refused(self):
        self.out.mkdir()
        (self.out / "keep.txt").write_text("not disposable")
        with self.assertRaisesRegex(sr.ReviewError, "already exists"):
            sr.review(self.manifest, self.out)
        self.assertEqual((self.out / "keep.txt").read_text(), "not disposable")

    def test_compare_changed_hash_and_time(self):
        copy_path = self.root / "same-name.mp4"
        shutil.copyfile(self.clip, copy_path)
        self.doc["shots"][0]["source"] = copy_path.name
        self.write()
        old = sr.review(self.manifest, self.out)
        # Seed a replacement with the same filename; use a metadata-only change.
        alt = self.root / "alt.mp4"
        sr.run(["ffmpeg", "-v", "error", "-i", str(copy_path), "-c", "copy",
                "-metadata", "comment=changed receipt", "-y", str(alt)])
        alt.replace(copy_path)
        self.doc["shots"][0]["out_ms"] = 1500
        self.write()
        new = sr.review(self.manifest, self.root/"compare-after")
        self.assertEqual(sr.compare(old, old), [])
        fields = sr.compare(old, new)[0]["fields"]
        self.assertIn("out_ms", fields)
        self.assertIn("source_sha256", fields)

    def test_cli_exit_status(self):
        r = sr.review(self.manifest, self.out)
        newer = copy.deepcopy(r)
        newer["shots"][0]["build"] = "toy-test-v2"
        other = self.out/"newer.json"
        other.write_text(json.dumps(newer))
        p = subprocess.run([sys.executable, str(Path(sr.__file__)), "compare",
             str(self.out/"receipt.json"), str(other)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["status"], "changed")


if __name__ == "__main__":
    unittest.main()
