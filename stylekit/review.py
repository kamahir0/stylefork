"""Local review sets: stable image numbers and human feedback, separate from research state."""
from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .storage import ResearchLock, atomic_write_json, atomic_write_text, make_id, now_iso, safe_id

VERDICTS = {"": "未評価", "good": "良い", "neutral": "普通", "bad": "微妙", "unsure": "判断困難"}


def _find_agentapi() -> str | None:
    for candidate in ("agentapi", "agentapi.bat"):
        found = shutil.which(candidate)
        if found:
            return found
    for rel in (".gemini/antigravity/bin/agentapi.bat", ".gemini/antigravity/bin/agentapi"):
        path = Path.home() / rel
        if path.is_file():
            return str(path)
    return None


def _continuation_message(review_id: str, revision: int) -> str:
    return (
        f"StyleForkの画像レビュー {review_id} の評価が確定されました（revision {revision}）。"
        f"python .agents/stylefork.py review show --id {review_id} --feedback で提出済みフィードバックを読み取り、"
        "分析結果と方針案を報告してください。メモ内で次回の画像生成が明示的に指示されている場合のみ生成を進め、"
        "そうでなければ勝手に生成を開始せず指示を待ってください。"
    )


def _notify_agentapi_conversation(conversation_id: str, review_id: str, revision: int) -> bool:
    exe = _find_agentapi()
    if not exe:
        return False
    message = _continuation_message(review_id, revision)
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [exe, "send-message", "--title", "StyleFork レビュー確定", conversation_id, message],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=False,
            **kwargs,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _find_codex() -> str | None:
    desktop_cli = os.environ.get("CODEX_APP_RUNTIME_CLI_PATH")
    if desktop_cli and Path(desktop_cli).is_absolute() and Path(desktop_cli).is_file():
        return desktop_cli
    return shutil.which("codex.exe" if os.name == "nt" else "codex")


def _queue_codex_review(exe: str, thread_id: str, root: Path, review_id: str, revision: int) -> bool:
    message = f"データワークスペースは「{root}」です。" + _continuation_message(review_id, revision)
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        result = subprocess.run(
            [exe, "queue", "--thread", thread_id, "--message", message, "--resume"],
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, **kwargs,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"StyleFork: Could not queue the Codex review: {exc}", file=sys.stderr)
        return False
    if result.returncode != 0:
        print(f"StyleFork: Could not queue the Codex review: {result.stderr.strip()}", file=sys.stderr)
        return False
    # A loaded desktop chat can consume the queue even if the CLI could not resume it directly.
    return True


class ReviewStore:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        from .workspace import Workspace
        self.directory = Workspace(self.root).data / "reviews"

    def _folder(self, review_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", review_id):
            raise ValueError("Invalid review ID")
        legacy = self.root / ".research" / "reviews" / review_id
        current = self.directory / review_id
        return current if current.is_dir() or not legacy.is_dir() else legacy

    def _read(self, path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8"))

    def _local_image(self, path: str) -> Path:
        target = (self.root / path).resolve()
        if not target.is_relative_to(self.root) or target.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            raise ValueError("Image must be inside the workspace")
        if not target.is_file():
            raise FileNotFoundError(path)
        return target

    def _resolve_item_image(self, item: dict) -> Path:
        candidates: list[str] = []
        for key in ("image_path", "path"):
            rel = item.get(key)
            if isinstance(rel, str) and rel and rel not in candidates:
                candidates.append(rel)
        if not candidates:
            raise FileNotFoundError("Missing image path")
        last_missing: FileNotFoundError | None = None
        for rel in candidates:
            try:
                return self._local_image(rel)
            except FileNotFoundError as exc:
                last_missing = exc
        raise last_missing

    def catalog(self, track_id: str | None = None) -> list[dict]:
        from .workspace import Workspace
        return Workspace(self.root).catalog(track_id)

    def create(self, *, title: str, batch_id: str | None = None, experiments: list[str] | None = None,
               references: list[str] | None = None, track_id: str | None = None,
               labels: dict[str, str] | list[str] | None = None) -> dict:
        catalog = self.catalog(track_id)
        experiments, references = experiments or [], references or []
        if not experiments and not batch_id:
            batch_id = next((item["batch_id"] for item in catalog if item.get("batch_id")), None)
            if batch_id is None:
                raise ValueError("No batch found; specify --experiment")
        selected = list(reversed([item for item in catalog if item["experiment_id"] in experiments
                                  or (batch_id and item["batch_id"] == batch_id)]))
        for eid in experiments:
            if not any(item["experiment_id"] == eid for item in selected):
                raise ValueError(f"Experiment has no local image: {eid}")
        if not selected:
            raise ValueError("No images found for this review")
        for eid in references:
            matches = [item for item in reversed(catalog) if item["experiment_id"] == eid]
            if not matches:
                raise ValueError(f"Reference has no local image: {eid}")
            for item in matches:
                if not any((s["experiment_id"], s["output_index"]) == (eid, item["output_index"]) for s in selected):
                    selected.append(item)
        review = {"schema_version": 1, "review_id": make_id("review"), "title": title,
                  "created_at": now_iso(), "track_id": track_id, "batch_id": batch_id, "items": []}
        for index, item in enumerate(selected):
            num = index + 1
            if isinstance(labels, list):
                if index < len(labels) and labels[index]:
                    item["label"] = str(labels[index])
            elif isinstance(labels, dict):
                item["label"] = (
                    labels.get(item["experiment_id"])
                    or labels.get(item.get("path", ""))
                    or labels.get(str(num))
                    or labels.get(f"#{num}")
                    or item["label"]
                )
            review["items"].append({**item, "number": num,
                                    "role": "reference" if item["experiment_id"] in references else "candidate"})
        folder = self._folder(review["review_id"])
        atomic_write_json(folder / "review.json", review)
        atomic_write_json(folder / "draft.json", {"revision": 0, "ratings": {}, "overall_note": "", "updated_at": now_iso()})
        return self.get(review["review_id"])

    def get(self, review_id: str) -> dict:
        folder = self._folder(review_id)
        review = self._read(folder / "review.json")
        from .migration import resolve_aliases
        from .workspace import Workspace
        review = resolve_aliases(review,self.root)
        ws = Workspace(self.root)
        for item in review.get("items", []):
            if item.get("label") in (None, "", "0") and item.get("run_id"):
                run_file = ws.data / "runs" / f'{item["run_id"]}.json'
                if run_file.is_file():
                    run_data = self._read(run_file)
                    outputs = run_data.get("outputs", [])
                    idx = item.get("output_index", 0)
                    out_label = outputs[idx].get("label") if idx < len(outputs) else None
                    lbl = out_label or run_data.get("label")
                    if lbl and lbl != "0":
                        item["label"] = lbl
        review["draft"] = self._read(folder / "draft.json")
        review["submitted"] = self._read(folder / "feedback.json") if (folder / "feedback.json").exists() else None
        url = f'http://127.0.0.1:8767/reviews?review={review["review_id"]}'
        review["url"] = url
        review["markdown_link"] = f'[画像レビューを開く ({review["review_id"]})]({url})'
        return review

    def list_reviews(self) -> list[dict]:
        result = []
        paths = [*self.directory.glob("*/review.json"), *(self.root / ".research/reviews").glob("*/review.json")]
        for path in paths:
            review = self._read(path)
            draft_path = path.parent / "draft.json"
            draft = self._read(draft_path) if draft_path.is_file() else {"ratings": {}}
            sub_path = path.parent / "feedback.json"
            submitted = self._read(sub_path) if sub_path.is_file() else None
            items = review.get("items", [])
            candidates = [i for i in items if i.get("role") != "reference"]
            ratings = draft.get("ratings", {})
            rated_count = sum(
                1
                for i in candidates
                if ratings.get(str(i.get("number")), {}).get("verdict")
                or ratings.get(str(i.get("number")), {}).get("note", "").strip()
            )
            result.append(
                {
                    **{k: review.get(k) for k in ["review_id", "title", "created_at", "track_id", "batch_id"]},
                    "item_count": len(items),
                    "candidate_count": len(candidates),
                    "rated_count": rated_count,
                    "submitted": bool(submitted),
                    "submitted_at": submitted.get("submitted_at") if isinstance(submitted, dict) else None,
                }
            )
        return sorted(result, key=lambda r: r["created_at"], reverse=True)

    def add(self, review_id: str, experiment_id: str, revision: int) -> dict:
        with ResearchLock(self._folder(review_id) / ".lock"):
            review = self.get(review_id)
            if review["draft"]["revision"] != revision:
                raise ValueError("別の画面で更新されました。再読み込みしてください。")
            matches = [item for item in reversed(self.catalog()) if item["experiment_id"] == experiment_id]
            if not matches:
                raise ValueError("Image not found")
            for item in matches:
                if not any((s["experiment_id"], s["output_index"]) == (experiment_id, item["output_index"]) for s in review["items"]):
                    review["items"].append({**item, "number": len(review["items"]) + 1, "role": "reference"})
            review["draft"]["revision"] += 1
            draft = review.pop("draft")
            review.pop("submitted")
            atomic_write_json(self._folder(review_id) / "review.json", review)
            atomic_write_json(self._folder(review_id) / "draft.json", draft)
        return self.get(review_id)

    def save(self, review_id: str, payload: dict, *, submit: bool = False) -> dict:
        folder = self._folder(review_id)
        agent = None
        with ResearchLock(folder / ".lock"):
            review = self.get(review_id)
            if payload.get("revision") != review["draft"]["revision"]:
                raise ValueError("別の画面で更新されました。再読み込みしてください。")
            ratings = payload.get("ratings", {})
            if not isinstance(ratings, dict) or not isinstance(payload.get("overall_note", ""), str):
                raise ValueError("Invalid feedback")
            allowed = {str(item["number"]) for item in review["items"]}
            for number, rating in ratings.items():
                if number not in allowed or not isinstance(rating, dict) or rating.get("verdict", "") not in VERDICTS:
                    raise ValueError("Invalid image number or verdict")
                if not isinstance(rating.get("note", ""), str):
                    raise ValueError("Invalid note")
            draft = {"revision": review["draft"]["revision"] + 1, "updated_at": now_iso(),
                     "ratings": {n: {"verdict": r.get("verdict", ""), "note": r.get("note", "")} for n, r in ratings.items()},
                     "overall_note": payload.get("overall_note", "")}
            if submit and not draft["overall_note"].strip() and not any(
                r["verdict"] or r["note"].strip() for r in draft["ratings"].values()
            ):
                raise ValueError("評価かメモを一つ以上入力してください。")
            atomic_write_json(folder / "draft.json", draft)
            if submit:
                try:
                    watcher = self._read(self.directory / "watcher.pid")
                except (OSError, ValueError):
                    watcher = None
                if isinstance(watcher, dict) and watcher.get("review_id") == review_id:
                    agent = watcher.get("agent")
                feedback = {"review_id": review_id, "title": review["title"], "submitted_at": now_iso(),
                            "revision": draft["revision"], "overall_note": draft["overall_note"], "items": []}
                for item in review["items"]:
                    feedback["items"].append({**item, **draft["ratings"].get(str(item["number"]), {"verdict": "", "note": ""})})
                # Keep submissions immutable, and expose a convenient latest receipt for agents.
                atomic_write_json(folder / "submissions" / f'{draft["revision"]:06d}.json', feedback)
                atomic_write_json(folder / "feedback.json", feedback)
                lines = [f'# {review["title"]}', f'レビューID: `{review_id}`', f'提出日時: {feedback["submitted_at"]}', ""]
                for item in feedback["items"]:
                    lines += [f'## #{item["number"]:02d} {item["label"]} ({VERDICTS[item["verdict"]]})',
                              f'Experiment: `{item["experiment_id"]}`', f'Image: `{item["path"]}`', item["note"], ""]
                lines += ["## 全体メモ", draft["overall_note"], ""]
                atomic_write_text(folder / "feedback.md", "\n".join(lines))
        if submit:
            self._run_submit_hook(review_id, folder, feedback, agent=agent)
        return self.get(review_id)

    def _run_submit_hook(self, review_id: str, folder: Path, feedback: dict, *, agent: str | None) -> None:
        from .workspace import Workspace
        hook = Workspace(self.root).data / "hooks" / "on_review_submit.py"
        if not hook.is_file():
            return
        event = {
            "workspace": str(self.root),
            "review_id": review_id,
            "title": feedback["title"],
            "revision": feedback["revision"],
            "submitted_at": feedback["submitted_at"],
            "overall_note": feedback.get("overall_note", ""),
            "feedback_path": str(folder / "feedback.json"),
            "markdown_path": str(folder / "feedback.md"),
        }
        if agent in ("antigravity", "codex"):
            event["agent"] = agent
        try:
            exe = sys.executable
            if os.name == "nt":
                pyw = Path(sys.executable).with_name("pythonw.exe")
                if pyw.is_file():
                    exe = str(pyw)
            kwargs = {}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                [exe, "-B", str(hook)],
                cwd=self.root,
                input=json.dumps(event, ensure_ascii=False),
                text=True,
                encoding="utf-8",
                timeout=3,
                capture_output=True,
                check=False,
                **kwargs,
            )
        except Exception:
            pass

    def wait(
        self,
        review_id: str,
        *,
        since_revision: int | None = None,
        timeout: float = 86400.0,
        poll_interval: float = 0.4,
        serve_port: int | None = 8767,
        notify_conversation: str | None = None,
        notify_codex_thread: str | None = None,
    ) -> dict:
        codex = None
        agent = None
        if notify_conversation is not None and notify_codex_thread is not None:
            raise ValueError("Choose one review continuation target")
        if notify_conversation is not None:
            safe_id(notify_conversation)
            agent = "antigravity"
        if notify_codex_thread is not None:
            safe_id(notify_codex_thread)
            codex = _find_codex()
            if not codex:
                raise ValueError("Codex CLI was not found. Run the waiter from Codex Desktop.")
            agent = "codex"
        folder = self._folder(review_id)
        if not (folder / "review.json").is_file():
            raise FileNotFoundError(f"Review not found: {review_id}")
        feedback_path = folder / "feedback.json"
        if since_revision is not None:
            baseline_rev = int(since_revision)
        elif feedback_path.is_file():
            try:
                baseline_rev = int(self._read(feedback_path).get("revision", 0))
            except Exception:
                baseline_rev = 0
        else:
            baseline_rev = 0

        from .workspace import Workspace
        has_transition_url = bool(Workspace(self.root).config().get("review_submit_url"))
        transition_log = self.directory / "latest_ui_transition.json"

        def _transition_stamp() -> tuple[int, bytes]:
            try:
                return (transition_log.stat().st_mtime_ns, transition_log.read_bytes())
            except OSError:
                return (0, b"")

        pre_transition_stamp = _transition_stamp()

        watcher_file = self.directory / "watcher.pid"
        if watcher_file.is_file():
            try:
                prev = self._read(watcher_file)
                prev_pid = int(prev.get("pid", 0))
                if prev_pid and prev_pid != os.getpid():
                    os.kill(prev_pid, signal.SIGTERM)
            except Exception:
                pass
        try:
            atomic_write_json(watcher_file, {"pid": os.getpid(), "review_id": review_id, "started_at": now_iso(), "agent": agent})
        except Exception:
            pass

        embedded_server = None
        lan_server = None
        deadline = time.monotonic() + float(timeout)
        try:
            if serve_port:
                from .server import create_http_server, lan_host
                try:
                    embedded_server = create_http_server(self.root, int(serve_port))
                    threading.Thread(target=embedded_server.serve_forever, daemon=True).start()
                except OSError:
                    embedded_server = None
                lan_file = folder / 'lan.json'
                if lan_file.is_file():
                    access = self._read(lan_file)
                    host = lan_host(access['host'])
                    try:
                        lan_server = create_http_server(self.root, access['port'], host=host,
                                                        lan_review=(review_id, access['key_hash']))
                        threading.Thread(target=lan_server.serve_forever, daemon=True).start()
                    except OSError as exc:
                        print(f'StyleFork LAN listener unavailable on {host}:{access["port"]}: {exc}', file=sys.stderr, flush=True)
            while time.monotonic() < deadline:
                if feedback_path.is_file():
                    try:
                        data = self._read(feedback_path)
                    except Exception:
                        data = None
                    if isinstance(data, dict) and int(data.get("revision", 0)) > baseline_rev:
                        if notify_conversation:
                            data["conversation_notified"] = _notify_agentapi_conversation(
                                notify_conversation, review_id, int(data.get("revision", 0))
                            )
                        elif codex is not None:
                            data["codex_message_queued"] = _queue_codex_review(
                                codex, notify_codex_thread, self.root, review_id, int(data.get("revision", 0))
                            )
                        if embedded_server is not None or lan_server is not None:
                            if has_transition_url and embedded_server is not None:
                                grace_deadline = time.monotonic() + 6.0
                                transition_detected = False
                                while time.monotonic() < grace_deadline:
                                    if _transition_stamp() != pre_transition_stamp:
                                        transition_detected = True
                                        break
                                    time.sleep(0.06)
                                if transition_detected:
                                    delivered = getattr(embedded_server, "transition_delivered", None)
                                    if delivered is not None:
                                        delivered.wait(timeout=1.5)
                                    time.sleep(0.15)
                            else:
                                time.sleep(0.8)
                        data["continuation_policy"] = (
                            "Analyze the submitted feedback and report your findings/proposals. "
                            "Do NOT start generating the next batch automatically unless the user explicitly requested "
                            "next generation in overall_note, item notes, or chat."
                        )
                        return data
                time.sleep(max(0.05, float(poll_interval)))
            raise TimeoutError(f"Timed out waiting for review submission: {review_id}")
        finally:
            for server in (lan_server, embedded_server):
                if server is not None:
                    server.transition_stop.set()
                    server.shutdown()
                    server.server_close()
            try:
                if watcher_file.is_file() and self._read(watcher_file).get("pid") == os.getpid():
                    watcher_file.unlink(missing_ok=True)
            except Exception:
                pass

    def image(self, review_id: str, number: int) -> Path:
        folder = self._folder(review_id)
        review = self._read(folder / "review.json")
        from .migration import resolve_aliases
        review = resolve_aliases(review, self.root)
        item = next((i for i in review["items"] if i["number"] == number), None)
        if item is None:
            raise ValueError("Unknown image")
        return self._resolve_item_image(item)

    def catalog_image(self, experiment_id: str, output_index: int) -> Path:
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}", experiment_id):
            from .workspace import Workspace
            run_file = Workspace(self.root).data / "runs" / f"{experiment_id}.json"
            if run_file.is_file():
                run = self._read(run_file)
                outputs = run.get("outputs", [])
                if 0 <= output_index < len(outputs):
                    return self._resolve_item_image(outputs[output_index])
        item = next(
            (i for i in self.catalog() if i["experiment_id"] == experiment_id and i["output_index"] == output_index),
            None,
        )
        if not item:
            raise FileNotFoundError(experiment_id)
        return self._resolve_item_image(item)
