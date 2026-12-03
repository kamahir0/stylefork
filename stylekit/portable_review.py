"""Portable reviews: no server, no original-file modifications."""
import base64
import hashlib
import io
import json
import mimetypes
import re
from pathlib import Path

from .review import VERDICTS

SCHEMA = "stylefork.portable-review.v1"
MARKER = "STYLEFORK_PORTABLE_REVIEW_JSON:"
WEB = Path(__file__).with_name("web")


def _fingerprint(review):
    items = [[i["number"], i.get("experiment_id"), i.get("output_index"),
              i.get("image_path"), i.get("path"), i.get("role")] for i in review["items"]]
    return hashlib.sha256(json.dumps(items, ensure_ascii=False).encode("utf-8")).hexdigest()


def _jpeg_preview(raw, path):
    """Return a same-size candidate only when the color and error checks pass."""
    if path.suffix.lower() != ".png":
        return None
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return None
    with Image.open(io.BytesIO(raw)) as source:
        # Leave transparency, non-RGB PNG modes and nonstandard color metadata alone.
        if (source.mode != "RGB" or "transparency" in source.info
                or any(key in source.info for key in ("gamma", "chromaticity"))
                or source.getexif().get(274, 1) != 1
                or getattr(source, "n_frames", 1) != 1):
            return None
        opts = {"quality": 95, "subsampling": 0, "optimize": True}
        if source.info.get("icc_profile"):
            opts["icc_profile"] = source.info["icc_profile"]
        out = io.BytesIO()
        source.save(out, format="JPEG", **opts)
        if out.tell() > len(raw) * .9:
            return None
        out.seek(0)
        with Image.open(out) as decoded:
            if decoded.size != source.size:
                return None
            hist = ImageChops.difference(source, decoded).histogram()
        n = source.width * source.height
        for channel in range(3):
            counts = hist[channel * 256:(channel + 1) * 256]
            if sum(v * count for v, count in enumerate(counts)) > n * 1.5 or sum(counts[13:]) > n * .005:
                return None
        return out.getvalue()


def _render_html(data):
    html = (WEB / "index.html").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    adapter = (WEB / "portable.js").read_text(encoding="utf-8")
    csp = ("default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
           "script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'")
    html = html.replace('<link rel="stylesheet" href="/style.css">', f'<style>{css}</style>', 1)
    html = html.replace('<script defer src="/app.js"></script>', "", 1)
    html = html.replace('<head>', f'<head>\n<meta http-equiv="Content-Security-Policy" content="{csp}">', 1)
    # Disable navigation before the JS runs, including in read-only file previews.
    html = re.sub(r'<a href="/(?:reviews)?">', '<a hidden>', html)
    html = html.replace('<body class="review-page">',
                        '<body class="review-page"><noscript>操作するにはブラウザで開いてください。</noscript>', 1)
    help_anchor = '<p class="quiet" id="review-receipt-help">'
    html = html.replace(help_anchor, '<button id="download-feedback" type="button">評価JSONを保存</button>'
                        '<textarea id="handoff-text" readonly aria-label="引き継ぎ文"></textarea>' + help_anchor, 1)
    # The assets are first-party source; user-controlled strings are confined to escaped JSON.
    scripts = (f'<script id="portable-review-data" type="application/json">{data}</script>\n'
               f'<script>{adapter}</script>\n<script>{app}</script>')
    return html.replace('</body>', scripts + '\n</body>', 1)


def export_review(store, review_id, destination, image_mode="auto"):
    review = store.get(review_id)
    target = Path(destination).expanduser().resolve()
    if target.suffix.lower() != ".html":
        raise ValueError("Output must be an .html file")
    items = []
    total_original = total_embedded = jpeg_count = 0
    for item in review["items"]:
        number = item["number"]
        path = store.image(review_id, number)
        raw = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0]
        if mime not in {"image/png", "image/jpeg", "image/webp"}:
            raise ValueError(f"Unsupported image type (#{number})")
        total_original += len(raw)
        if image_mode == "auto":
            candidate = _jpeg_preview(raw, path)
            if candidate is not None:
                raw, mime = candidate, "image/jpeg"
                jpeg_count += 1
        total_embedded += len(raw)
        items.append({"number": number, "label": str(item.get("label") or ""),
                      "role": item.get("role"), "src": f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")})
    draft = review["draft"]
    payload = {"schema": SCHEMA, "review_id": review_id, "title": review["title"],
               "fingerprint": _fingerprint(review), "revision": draft["revision"],
               "ratings": draft["ratings"], "overall_note": draft["overall_note"],
               "verdicts": VERDICTS, "items": items}
    data = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    html = _render_html(data)
    # Exclusive create: do not overwrite previous exports or unrelated user files.
    with target.open("x", encoding="utf-8", newline="") as stream:
        stream.write(html)
    return {"review_id": review_id, "file": str(target), "items": len(items),
            "original_image_bytes": total_original, "embedded_image_bytes": total_embedded,
            "jpeg_converted": jpeg_count, "html_bytes": target.stat().st_size}


def import_feedback(store, text):
    # The handoff text uses one final marker followed by a single JSON object.
    # Standalone JSON from the optional download is also accepted.
    cleaned = text.lstrip("\ufeff").strip()
    if not cleaned.startswith("{"):
        _, marker, cleaned = cleaned.partition(MARKER)
        if not marker:
            raise ValueError("Missing StyleFork portable review JSON")
    feedback = json.loads(cleaned)
    if not isinstance(feedback, dict) or feedback.get("schema") != SCHEMA:
        raise ValueError("Unsupported portable review format")
    review_id = feedback.get("review_id")
    revision = feedback.get("revision")
    if not isinstance(review_id, str) or type(revision) is not int:
        raise ValueError("Invalid review ID or revision")
    review = store.get(review_id)
    if feedback.get("fingerprint") != _fingerprint(review):
        raise ValueError("画像一覧が変わりました。新しいHTMLを書き出してください。")
    # The canonical save rechecks the revision under its lock and validates ratings.
    result = store.save(review_id, {"revision": revision, "ratings": feedback.get("ratings"),
                                   "overall_note": feedback.get("overall_note")}, submit=True)
    return result["submitted"]
