"""Review identity, persistence and research-state isolation in a temporary workspace."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stylekit.review import ReviewStore
from stylekit.review_export import review_html
from stylekit.storage import atomic_write_json


class TestReview(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / ".research/state.json"
        archive = {}
        for eid, batch, track in [("old", "b0", "art"), ("one", "b1", "art"), ("two", "b1", "art"), ("other", "b2", "other")]:
            image = self.root / "images" / f"{eid}.png"
            image.parent.mkdir(exist_ok=True)
            image.write_bytes(b"test image")
            snapshot = self.root / ".research/objects" / image.name
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            snapshot.write_bytes(b"immutable image")
            archive[eid] = {"experiment_id": eid, "batch_id": batch, "research_track": track,
                            "outputs": [{"path": f"images/{eid}.png", "snapshot_relpath": f".research/objects/{eid}.png"}]}
        atomic_write_json(self.state, {"archive": archive, "champion": {"experiment_id": "old"}})
        self.before = self.state.read_bytes()
        self.store = ReviewStore(self.root)

    def test_explicit_set_stable_numbers_and_snapshot(self):
        review = self.store.create(title="比較", batch_id="b1", references=["old"], labels={"one": "本屋"})
        self.assertEqual([i["experiment_id"] for i in review["items"]], ["one", "two", "old"])
        self.assertEqual(review["items"][0]["label"], "本屋")
        self.assertEqual(self.store.image(review["review_id"], 1).read_bytes(), b"immutable image")
        updated = self.store.add(review["review_id"], "other", 0)
        updated = self.store.add(review["review_id"], "old", updated["draft"]["revision"])
        self.assertEqual([(i["number"], i["experiment_id"]) for i in updated["items"]], [(1,"one"),(2,"two"),(3,"old"),(4,"other")])
        self.assertEqual(self.state.read_bytes(), self.before)

    def test_latest_batch_scoped_to_track(self):
        review = self.store.create(title="最新", track_id="art")
        self.assertEqual(review["batch_id"], "b1")
        self.assertEqual(len(review["items"]), 2)

    def test_draft_submission_and_edits_are_distinct(self):
        review = self.store.create(title="評価", batch_id="b1")
        rid = review["review_id"]
        payload = {"revision": 0, "ratings": {"1": {"verdict": "unsure", "note": "#03と比較したい"}}, "overall_note": "次は屋外"}
        draft = self.store.save(rid, payload)
        self.assertIsNone(draft["submitted"])
        payload["revision"] = draft["draft"]["revision"]
        submitted = self.store.save(rid, payload, submit=True)
        self.assertEqual(submitted["submitted"]["items"][0]["experiment_id"], "one")
        self.assertEqual(submitted["submitted"]["items"][0]["note"], "#03と比較したい")
        self.assertEqual(submitted["submitted"]["items"][1]["verdict"], "")
        receipt = json.dumps(submitted["submitted"], ensure_ascii=False)
        payload["revision"] = submitted["draft"]["revision"]
        payload["ratings"]["1"]["note"] = "修正中"
        changed = self.store.save(rid, payload)
        self.assertEqual(json.dumps(changed["submitted"], ensure_ascii=False), receipt)
        self.assertEqual(self.state.read_bytes(), self.before)
        self.assertIn("#01", (self.store._folder(rid)/"feedback.md").read_text(encoding="utf-8"))

    def test_offline_bundle_embeds_review_and_import_checks_id_and_revision(self):
        review = self.store.create(title='</script><script>alert(1)</script>', batch_id='b1', references=['old'])
        rid = review['review_id']
        html = review_html(self.store, rid)
        self.assertEqual(html.count(b'data:image/png;base64,'), 3)
        self.assertNotIn(b'</script><script>alert(1)', html)
        self.assertIn(b'\\u003c/script>', html)
        self.assertNotIn(b'href="/style.css"', html)
        self.assertNotIn(b'src="/app.js"', html)
        self.assertNotIn(b'snapshot_relpath', html)

        command = [sys.executable, '-m', 'stylekit', '--workspace', str(self.root),
                   'review', 'import', '--id', rid, '--input', '-']
        payload = {'review_id': rid, 'revision': 0, 'ratings': {'1': {'verdict': 'good', 'note': '配色 · 光'}},
                   'overall_note': '次は朝'}

        def run(data):
            return subprocess.run(command, input=json.dumps(data, ensure_ascii=False), capture_output=True,
                                  encoding='utf-8', errors='replace', timeout=10,
                                  env={**os.environ, 'PYTHONIOENCODING': 'cp932'})

        self.assertNotEqual(run({**payload, 'review_id': 'another-review'}).returncode, 0)
        self.assertIsNone(self.store.get(rid)['submitted'])
        submitted = run(payload)
        self.assertEqual(submitted.returncode, 0, submitted.stderr)
        self.assertEqual(json.loads(submitted.stdout)['items'][0]['note'], '配色 · 光')
        self.assertNotEqual(run({**payload, 'overall_note': '古いコピー'}).returncode, 0)
        self.assertEqual(self.store.get(rid)['submitted']['overall_note'], '次は朝')

    def test_submit_invokes_optional_local_hook_not_on_draft(self):
        hook = self.root / ".stylefork/hooks/on_review_submit.py"
        hook.parent.mkdir(parents=True, exist_ok=True)
        marker = self.root / ".stylefork/hook_event.json"
        hook.write_text(
            "import pathlib, sys\n"
            f"pathlib.Path({str(marker)!r}).write_text(sys.stdin.read(), encoding='utf-8')\n",
            encoding="utf-8",
        )
        review = self.store.create(title="Hook test", batch_id="b1")
        rid = review["review_id"]
        draft = self.store.save(rid, {"revision": 0, "overall_note": "draft only"}, submit=False)
        self.assertFalse(marker.exists())
        self.store.save(rid, {"revision": draft["draft"]["revision"], "overall_note": "submitted now"}, submit=True)
        self.assertTrue(marker.is_file())
        event = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(event["review_id"], rid)
        self.assertEqual(event["revision"], 2)
        self.assertTrue(Path(event["feedback_path"]).is_file())

    def test_invalid_feedback_and_stale_tabs_rejected(self):
        review = self.store.create(title="評価", batch_id="b1")
        rid = review["review_id"]
        for payload in [{"revision":0,"ratings":{"99":{"verdict":"good"}}},
                        {"revision":0,"ratings":{"1":{"verdict":"invented"}}}]:
            with self.assertRaises(ValueError): self.store.save(rid,payload)
        with self.assertRaises(ValueError): self.store.save(rid,{"revision":0},submit=True)
        self.store.save(rid,{"revision":0,"overall_note":"下書き"})
        with self.assertRaises(ValueError): self.store.save(rid,{"revision":0,"overall_note":"古い画面"})

    def test_no_arbitrary_files_or_traversal(self):
        for name in ["../state", "a/b", "..", "C:\\outside"]:
            with self.assertRaises(ValueError): self.store.get(name)
        with self.assertRaises(ValueError): self.store._local_image(".research/state.json")
        with self.assertRaises(ValueError): self.store._local_image("../outside.png")
        review = self.store.create(title="評価", batch_id="b1")
        with self.assertRaises(ValueError): self.store.image(review["review_id"], 100)
        with self.assertRaises(ValueError): self.store.create(title="空", batch_id="unknown")
        with self.assertRaises(ValueError): self.store.create(title="不明", experiments=["missing"])

    def test_positional_labels_markdown_link_and_wait(self):
        import threading
        review = self.store.create(title="比較テスト", batch_id="b1", references=["old"], labels=["候補A", "候補B", "参考旧"])
        self.assertEqual([i["label"] for i in review["items"]], ["候補A", "候補B", "参考旧"])
        self.assertIn(review["review_id"], review["url"])
        self.assertTrue(review["markdown_link"].startswith("[画像レビューを開く ("))
        rid = review["review_id"]

        def submit_later():
            import time
            time.sleep(0.15)
            self.store.save(rid, {"revision": 0, "ratings": {"1": {"verdict": "good", "note": "OK"}}, "overall_note": "良い"}, submit=True)

        t = threading.Thread(target=submit_later, daemon=True)
        t.start()
        waited = self.store.wait(rid, timeout=5.0, poll_interval=0.05, serve_port=None)
        self.assertEqual(waited["review_id"], rid)
        self.assertEqual(waited["overall_note"], "良い")
        self.assertIn("continuation_policy", waited)

    def test_wait_notifies_conversation_on_submission_and_validates_id(self):
        import threading
        from unittest import mock

        review = self.store.create(title="通知テスト", batch_id="b2")
        rid = review["review_id"]

        with self.assertRaises(ValueError):
            self.store.wait(rid, timeout=0.1, poll_interval=0.05, serve_port=None, notify_conversation="bad id")

        with mock.patch("stylekit.review._find_agentapi", return_value="agentapi"), mock.patch(
            "stylekit.review.subprocess.run", return_value=mock.Mock(returncode=0)
        ) as mock_run:
            with self.assertRaises(TimeoutError):
                self.store.wait(rid, timeout=0.08, poll_interval=0.02, serve_port=None, notify_conversation="conv-123")
            mock_run.assert_not_called()

            def submit_later():
                import time
                time.sleep(0.1)
                self.store.save(
                    rid,
                    {"revision": 0, "ratings": {"1": {"verdict": "good", "note": "OK"}}, "overall_note": "確定"},
                    submit=True,
                )

            t = threading.Thread(target=submit_later, daemon=True)
            t.start()
            waited = self.store.wait(
                rid,
                timeout=5.0,
                poll_interval=0.03,
                serve_port=None,
                notify_conversation="conv-123",
            )
            t.join(timeout=1.0)
            self.assertTrue(waited["conversation_notified"])
            mock_run.assert_called_once()
            cmd = mock_run.call_args[0][0]
            self.assertEqual(cmd[0], "agentapi")
            self.assertEqual(cmd[1], "send-message")
            self.assertEqual(cmd[2], "--title")
            self.assertEqual(cmd[4], "conv-123")
            self.assertIn(rid, cmd[5])

    def test_wait_queues_codex_message_after_commit(self):
        import threading
        import time
        from unittest import mock

        rid = self.store.create(title="Codex 通知", batch_id="b2")["review_id"]
        thread_id = "12345678-abcd-1234-abcd-123456789abc"
        workspace = self.root
        result = subprocess.CompletedProcess([], 0, "Queued message", "Warning: could not resume thread directly")
        with mock.patch("stylekit.review._find_codex", return_value="codex.exe"), mock.patch.object(
            self.store, "_run_submit_hook"
        ) as submit_hook, mock.patch("stylekit.review.subprocess.run", return_value=result) as queue:
            draft = self.store.save(rid, {"revision": 0, "overall_note": "下書き"})
            with self.assertRaises(TimeoutError):
                self.store.wait(rid, timeout=0.06, serve_port=None, notify_codex_thread=thread_id)
            queue.assert_not_called()

            def submit():
                time.sleep(0.12)
                self.store.save(rid, {"revision": draft["draft"]["revision"], "overall_note": "評価"}, submit=True)

            worker = threading.Thread(target=submit, daemon=True)
            worker.start()
            waited = self.store.wait(rid, timeout=5, poll_interval=0.03, serve_port=None, notify_codex_thread=thread_id)
            worker.join(timeout=1)
            self.assertTrue(waited["codex_message_queued"])
            self.assertEqual(waited["revision"], 2)
            submit_hook.assert_called_once()
            self.assertEqual(submit_hook.call_args.kwargs["agent"], "codex")
            queue.assert_called_once()
            args = queue.call_args.args[0]
            self.assertEqual(args[:5], ["codex.exe", "queue", "--thread", thread_id, "--message"])
            self.assertIn(f"review show --id {rid} --feedback", args[5])
            self.assertNotIn("下書き", args[5])
            self.assertEqual(args[6:], ["--resume"])
            self.assertEqual(queue.call_args.kwargs["cwd"], workspace.resolve())

    def test_wait_keeps_embedded_server_alive_until_transition_delivered(self):
        import socket
        import threading
        import time
        import urllib.request
        from stylekit.workspace import Workspace

        ws = Workspace(self.root)
        ws.init()
        cfg = ws.config()
        cfg["review_submit_url"] = "stylefork-focus://activate"
        (ws.data / "config.json").write_text(json.dumps(cfg), encoding="utf-8")

        review = self.store.create(title="遷移完了同期テスト", batch_id="b1")
        rid = review["review_id"]

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        longpoll_result: dict = {}

        def browser_flow():
            base = f"http://127.0.0.1:{port}"
            for _ in range(50):
                try:
                    urllib.request.urlopen(f"{base}/api/info", timeout=1).read()
                    break
                except Exception:
                    time.sleep(0.03)
            req = urllib.request.Request(
                f"{base}/api/review/{rid}/submit",
                data=json.dumps({"revision": 0, "ratings": {"1": {"verdict": "good", "note": "Go"}}, "overall_note": "確定"}).encode(),
                headers={"Content-Type": "application/json", "Origin": base},
            )
            urllib.request.urlopen(req, timeout=3).read()

            def delayed_transition():
                time.sleep(0.45)
                tlog = ws.data / "reviews" / "latest_ui_transition.json"
                tlog.write_text('{"focused": true}\n', encoding="utf-8")

            threading.Thread(target=delayed_transition, daemon=True).start()
            resp = json.load(urllib.request.urlopen(f"{base}/api/transition-status?wait=5", timeout=5))
            longpoll_result.update(resp)

        t = threading.Thread(target=browser_flow, daemon=True)
        t.start()
        waited = self.store.wait(rid, timeout=5.0, poll_interval=0.04, serve_port=port)
        t.join(timeout=3.0)
        self.assertTrue(longpoll_result.get("completed"))
        self.assertEqual(waited["overall_note"], "確定")


if __name__ == "__main__":
    unittest.main()
