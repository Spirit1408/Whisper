"""M3 regressions use private SQLite, synthetic audio and controlled backends."""
from contextlib import closing
import sqlite3
import sys
from pathlib import Path
import threading
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch

from test_m0 import IsolatedApp, RAW, response


class TransportTests(unittest.TestCase):
    def test_wall_deadline_and_cancel_interrupt_dripping_or_stalled_server(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import requests
        with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "src"), *sys.path]):
            from local_http import request

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/stall":
                    sleep(.8)
                    return
                self.send_response(200)
                self.send_header("Content-Length", "100")
                self.end_headers()
                try:
                    for _ in range(100):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        sleep(.02)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            serve = threading.Thread(target=server.serve_forever, daemon=True)
            serve.start()
            base = f"http://127.0.0.1:{server.server_port}/v1"
            try:
                start = monotonic()
                with self.assertRaises(requests.Timeout):
                    request("GET", base, "/trickle", timeout=.15)
                self.assertLess(monotonic()-start, .7)
                cancel = threading.Event()
                timer = threading.Timer(.1, cancel.set)
                timer.start()
                try:
                    start = monotonic()
                    with self.assertRaises(requests.RequestException):
                        request("GET", base, "/stall", timeout=2, cancel=cancel)
                    self.assertLess(monotonic()-start, .7)
                finally:
                    timer.cancel()
            finally:
                server.shutdown()
                serve.join(2)


class EngineTests(IsolatedApp):
    def setUp(self):
        super().setUp()
        self.block("sounddevice.InputStream")
        self.entered = threading.Event()
        self.resume = threading.Event()
        self.addCleanup(self.resume.set)

    def record(self):
        self.app._on_hotkey_press()
        self.assertTrue(self.app.recorder.is_recording)
        self.app.recorder._callback(self.audio[:, None], len(self.audio), None, None)
        self.app._on_hotkey_release()

    def hold_first(self):
        calls = []
        def transcribe(audio):
            calls.append(len(audio))
            if len(calls) == 1:
                self.entered.set()
                if not self.resume.wait(4):
                    raise RuntimeError("test gate timed out")
            return RAW
        self.block_app(self.app.transcriber, "transcribe", side_effect=transcribe)
        self.record()
        self.assertTrue(self.entered.wait(2))
        return calls

    def drain(self):
        self.resume.set()
        deadline = monotonic() + 4
        while self.app.jobs.active and monotonic() < deadline:
            self.qt.processEvents()
            sleep(.005)
        self.assertIsNone(self.app.jobs.active)
        self.qt.processEvents()

    def test_two_recordings_fifo_and_full_queue_preserves_next_selection(self):
        calls = self.hold_first()
        first = self.app.jobs.active.id
        self.record()
        second = self.app.jobs.waiting.id
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT processing FROM jobs WHERE id=?", (second,)).fetchone(), ("queued",))
        self.app.window.selection.once = "translator"
        self.app._on_hotkey_press()
        self.assertFalse(self.app.recorder.is_recording)
        self.assertEqual(self.app.window.selection.once, "translator")
        self.assertEqual(calls, [len(self.audio)])
        self.drain()
        self.assertEqual(calls, [len(self.audio)] * 2)
        self.assertEqual([row["id"] for row in self.app.history.page()], [second, first])
        self.http.assert_not_called()

    def test_queued_cancel_closes_target_and_never_dispatches(self):
        calls = self.hold_first()
        self.app.jobs.delivery = Mock()
        self.app.window.delivery_combo.setCurrentIndex(1)
        self.record()
        job = self.app.jobs.waiting
        target = job.target
        self.app.window.cancel_queue_btn.click()
        self.assertIsNone(self.app.jobs.waiting)
        self.assertIsNone(job.audio)
        self.drain()
        self.assertEqual(len(calls), 1)
        target.close.assert_called_once()
        target.deliver.assert_not_called()
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT processing,storage,delivery FROM jobs WHERE id=?",
                                        (job.id,)).fetchone(), ("cancelled", "none", "skipped"))

    def test_cancel_active_keeps_queued_and_discards_late_stt(self):
        calls = self.hold_first()
        self.record()
        second = self.app.jobs.waiting.id
        self.app._on_cancel()
        self.drain()
        self.assertEqual(len(calls), 2)
        self.assertEqual([row["id"] for row in self.app.history.page()], [second])

    def test_revoking_auto_includes_queued_jobs_after_promotion(self):
        self.app.jobs.delivery = Mock()
        self.app.window.delivery_combo.setCurrentIndex(1)
        self.hold_first()
        self.record()
        self.app.window.delivery_combo.setCurrentIndex(0)
        self.app.window.delivery_combo.setCurrentIndex(1)
        self.drain()
        self.assertEqual([r["delivery"] for r in self.app.history.page()], ["skipped", "skipped"])
        self.app.jobs.delivery.capture.return_value.deliver.assert_not_called()

    def test_queued_repeat_snapshot_survives_promotion(self):
        self.process(False)
        artifact = self.app.history.page()[0]["id"]
        self.hold_first()
        self.app._on_repeat(artifact, "original", 0)
        self.assertEqual(self.app.history.entry(artifact)["processing"], "queued")
        self.drain()
        self.assertEqual(self.app.history.versions(artifact)["raw"]["text"], RAW)
        self.send.assert_not_called()

    def test_promotion_during_capture_waits_for_release(self):
        calls = self.hold_first()
        self.app._on_hotkey_press()
        recording = self.app._capture_job
        self.assertIs(self.app.jobs.waiting, recording)
        worker = self.app._worker
        self.resume.set()
        worker.join(2)
        self.assertIs(self.app.jobs.active, recording)
        self.assertEqual(len(calls), 1)
        self.app.recorder._callback(self.audio[:, None], len(self.audio), None, None)
        self.app._on_hotkey_release()
        self.drain()
        self.assertEqual(len(calls), 2)

    def test_queued_metadata_recovers_without_replay(self):
        from history import HistoryStore
        self.app.history.start("dropped", "queued", auto=True)
        self.app.history.close()
        restored = HistoryStore(self.database, self.root)
        self.addCleanup(restored.close)
        self.assertEqual(restored.page(), [])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT processing,delivery FROM jobs").fetchone(),
                             ("interrupted", "skipped"))
        self.send.assert_not_called()

    def test_shutdown_cancels_both_and_closes_pending_target(self):
        self.hold_first()
        self.record()
        worker = self.app._worker
        self.app._shutdown()
        self.resume.set()
        worker.join(2)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT processing FROM jobs").fetchall(), [("cancelled",)] * 2)
        self.assertIsNone(self.app.jobs.waiting)
        self.send.assert_not_called()

    def test_cpu_policy_and_failed_stt_load(self):
        from transcriber import Transcriber
        folder = self.database.parent / "local-stt"
        folder.mkdir()
        for filename in ("model.bin", "tokenizer.json", "config.json"):
            (folder / filename).touch()
        states = []
        with patch("transcriber.WhisperModel"), patch.object(Transcriber, "_warmup"):
            Transcriber(str(folder), on_state=states.append)
        self.assertEqual(states, ["installed · loading", "resident · warming up"])
        self.app.config.resource_policy = "economy"
        with patch.object(self.app.hotkey, "start"), patch("transcriber.Transcriber") as model:
            self.app._load_model()
            self.assertEqual(model.call_args.kwargs["device"], "cpu")
            self.assertEqual(model.call_args.kwargs["compute_type"], "int8")
            model.side_effect = MemoryError()
            self.app._load_model()
            self.assertEqual(self.app._stt_state, "insufficient memory")

    def test_llm_memory_error_and_lost_instance_preserve_original(self):
        self.http.return_value = response({"error": "out of memory"}, 507)
        self.process()
        self.assertEqual(self.app.history.page()[0]["error"], "smart_memory")
        self.app._checked_models = True
        self.app._loaded_models = {"source": "synthetic"}
        with patch.object(self.app.lm, "still_ready", return_value=False) as verify:
            self.process()
        verify.assert_called_once()
        self.http.assert_called_once()
        self.assertEqual(self.app.history.page()[0]["error"], "smart_no_model")
        self.assertTrue(all(r["original"] == RAW for r in self.app.history.page()))
        self.send.assert_not_called()

    def test_instance_identity_ambiguity_busy_and_ownership(self):
        lm = self.app.lm
        one = {"modelKey": "model", "identifier": "instance", "status": "idle"}
        self.assertEqual(lm.ready_instances([one]), {"model": "instance"})
        for rows in ([one, dict(one, identifier="second")], [one, dict(one, modelKey="another")],
                     [dict(one, status="loading")], [dict(one, queued=1)], [{"modelKey": "model"}]):
            self.assertEqual(lm.ready_instances(rows), {})
        lm.dedicated = True
        self.assertEqual(lm.ready_instances([one]), {})
        with patch.object(lm, "list_llms", return_value=[("new", "new")]), \
                patch.object(lm, "_run_json", return_value=[one]), patch.object(lm, "_run") as cli:
            self.assertFalse(lm.load_model("new"))
            cli.assert_not_called()
        lm.owned["model"] = "instance"
        self.assertEqual(lm.ready_instances([one]), {"model": "instance"})
        self.assertEqual(lm.ready_instances([dict(one, identifier="replacement")]), {})

    def test_dedicated_lease_attached_only_to_new_private_load(self):
        from subprocess import CompletedProcess
        lm = self.app.lm
        lm.dedicated = True
        lm.idle_seconds = 30
        with patch.object(lm, "list_llms", return_value=[("key", "Local")]), \
                patch.object(lm, "_run_json", return_value=[]), \
                patch.object(lm, "_run", return_value=CompletedProcess([], 0, "", "")) as cli:
            self.assertTrue(lm.load_model("key"))
            args = cli.call_args.args[0]
            self.assertEqual(args[args.index("--identifier") + 1], lm.owned["key"])
            self.assertEqual(args[args.index("--ttl") + 1], "30")
            cli.return_value = CompletedProcess([], 1, "", "CUDA out of memory")
            self.assertFalse(lm.load_model("key"))
            self.assertIn("insufficient memory", lm.load_error)
            self.assertTrue(all(c.args[0][0] == "load" for c in cli.call_args_list))

    def test_preload_respects_preset_override_and_saved_global_choice(self):
        self.app.settings.set("lm_model", "global")
        lm = Mock(available=True)
        lm.list_llms.return_value = [("global", "Global"), ("alternate", "Alternate")]
        lm.loaded_llms.side_effect = [{}, {"alternate": "private-instance"}]
        lm.native_models.return_value = []
        self.app.lm = lm
        with patch("main.threading.Thread", side_effect=lambda *, target, **kwargs: Mock(start=target)):
            self.app._ensure_lm_ready(preload_key="alternate")
        lm.load_model.assert_called_once_with("alternate")
        self.assertEqual(self.app._loaded_models, {"alternate": "private-instance"})
        self.assertEqual(self.app.settings.get("lm_model"), "global")
        self.assertEqual(self.app.postprocessor.model, "")

    def test_diagnostics_in_background_and_missing_vram_does_not_block_raw(self):
        from PySide6.QtCore import QTimer
        from resources import Memory
        def slow_snapshot():
            self.entered.set()
            self.resume.wait(3)
            return Memory(ram_total=32000, ram_free=12000)
        window = self.app.window
        window.show()
        with patch("main.memory_snapshot", side_effect=slow_snapshot), \
                patch.object(self.app.lm, "is_server_up", return_value=False), \
                patch.object(self.app.lm, "lms_path", return_value=None):
            window.diagnostic_btn.click()
            self.assertTrue(self.entered.wait(1))
            tick = threading.Event()
            QTimer.singleShot(0, tick.set)
            self.process(False)
            self.assertTrue(tick.is_set())
            self.assert_result(RAW, "Raw")
            self.resume.set()
            limit = monotonic() + 2
            while "GPU 0 used unavailable" not in window.diagnostic_label.text() and monotonic() < limit:
                self.qt.processEvents()
                sleep(.005)
            self.assertIn("GPU 0 used unavailable", window.diagnostic_label.text())
            window.diagnostic_btn.click()
        self.http.assert_not_called()

    def test_missing_gpu_counter_is_unknown(self):
        from resources import memory_snapshot
        with patch("resources.subprocess.run", side_effect=FileNotFoundError()):
            snapshot = memory_snapshot()
        self.assertIsNone(snapshot.gpu_total)
        self.assertIsNone(snapshot.gpu_used)
