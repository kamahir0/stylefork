import json
import tempfile
import unittest
from pathlib import Path

from stylekit.portable_review import MARKER, SCHEMA, _fingerprint, _jpeg_preview, export_review, import_feedback
from stylekit.review import ReviewStore


class PortableReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = ReviewStore(self.root)
        self.id = "review-portable"
        folder = self.store.directory / self.id
        folder.mkdir(parents=True)
        (self.root / "one.png").write_bytes(b"fixture bytes")
        (folder / "review.json").write_text(json.dumps({
            "review_id": self.id, "title": "</script><script>unexpected()</script>",
            "items": [{"number": 1, "experiment_id": "fixture", "path": "one.png", "image_path": "one.png", "label": "candidate", "role": "candidate"}]
        }), encoding="utf-8")
        (folder / "draft.json").write_text('{"revision":0,"ratings":{},"overall_note":""}', encoding="utf-8")

    def test_single_file_original_export(self):
        target = self.root / "one.html"
        result = export_review(self.store, self.id, target, "original")
        html = target.read_text(encoding="utf-8")
        self.assertIn("data:image/png;base64,Zml4dHVyZSBieXRlcw==", html)
        self.assertNotIn("<script>unexpected()", html)
        self.assertIn(r"\u003c/script>", html)
        self.assertNotIn("one.png", html)
        self.assertIn('id="focus-view"', html)
        self.assertIn('id="compare-toggle"', html)
        self.assertIn('id="handoff-text"', html)
        self.assertIn("default-src 'none'", html)
        self.assertNotIn('src="/app.js"', html)
        self.assertNotIn('href="/style.css"', html)
        self.assertEqual(result["original_image_bytes"], result["embedded_image_bytes"])
        self.assertEqual((self.root / "one.png").read_bytes(), b"fixture bytes")
        with self.assertRaises(FileExistsError):
            export_review(self.store, self.id, target, "original")

    def feedback(self):
        return {"schema": SCHEMA, "review_id": self.id, "revision": 0,
                "fingerprint": _fingerprint(self.store.get(self.id)),
                "ratings": {"1": {"verdict": "good", "note": "線が明瞭"}},
                "overall_note": "テスト"}

    def test_import_submits_once_through_canonical_store(self):
        payload = "依頼文\n" + MARKER + "\n" + json.dumps(self.feedback())
        receipt = import_feedback(self.store, payload)
        self.assertEqual(receipt["items"][0]["note"], "線が明瞭")
        self.assertEqual(self.store.get(self.id)["submitted"]["revision"], 1)
        with self.assertRaisesRegex(ValueError, "別の画面"):
            import_feedback(self.store, payload)

    def test_changed_images_rejected_before_write(self):
        payload = self.feedback()
        payload["fingerprint"] = "wrong"
        with self.assertRaisesRegex(ValueError, "画像一覧"):
            import_feedback(self.store, json.dumps(payload))
        self.assertIsNone(self.store.get(self.id)["submitted"])

    def test_auto_jpeg_does_not_resize_or_discard_alpha(self):
        try:
            from PIL import Image, JpegImagePlugin
        except ImportError:
            self.skipTest("Pillow is optional")
        import io
        source = Image.new("RGB", (480, 320), (70, 135, 190))
        raw = io.BytesIO()
        source.save(raw, format="PNG", compress_level=0)
        candidate = _jpeg_preview(raw.getvalue(), Path("image.png"))
        self.assertIsNotNone(candidate)
        with Image.open(io.BytesIO(candidate)) as jpg:
            self.assertEqual(jpg.size, source.size)
            self.assertEqual(JpegImagePlugin.get_sampling(jpg), 0)
        alpha = io.BytesIO()
        source.convert("RGBA").save(alpha, format="PNG", compress_level=0)
        self.assertIsNone(_jpeg_preview(alpha.getvalue(), Path("alpha.png")))
