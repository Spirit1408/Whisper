"""Opt-in policy startup and first Smart result using an empty local LM service."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from config import load_config
from history import HistoryStore
from synthetic_speech import synthetic_speech, expected_meaning
from lmstudio import LMStudioManager
from main import DictationApp, RECOMMENDED_MODEL


def measure(policy, profile):
    config = load_config()
    config.resource_policy, config.lm_service = policy, "dedicated"
    config.postprocess.model = RECOMMENDED_MODEL
    config.dedicated_idle_seconds = 30  # Test fixture lease, scoped to this fresh instance.
    manager = LMStudioManager(config.postprocess.base_url)
    if not manager.is_server_up() or manager._run_json(["ps", "--json"], 3) != []:
        raise RuntimeError("Requires an empty loopback LM Studio service")
    qt = QApplication.instance() or QApplication([])
    qt.setQuitOnLastWindowClosed(False)
    pcm = synthetic_speech()
    db = profile / "artifacts.sqlite3"
    seed = HistoryStore(db, profile)
    seed.set_preference("active_preset", "strict")
    seed.close()
    with patch("main.load_config", return_value=config):
        app = DictationApp(qt, database=db, legacy_dir=profile)
    result = {"policy": policy, "model": RECOMMENDED_MODEL, "lease_s": config.dedicated_idle_seconds}
    start = monotonic()
    issued = None
    timer = QTimer()

    def tick():
        nonlocal issued
        if monotonic() - start > 90:
            timer.stop()
            qt.quit()
            return
        if app._stt_state != "ready" or not app.window.lm_recheck_btn.isEnabled():
            return
        if not app.window._lm_ready:
            if policy != "performance" and "load_requested_s" not in result:
                result["load_requested_s"] = monotonic()-start
                app.window.lm_recheck_btn.click()
            return
        if issued is None:
            result["ready_s"] = monotonic()-start
            issued = monotonic()
            with app._capture_lock:
                job = app._admit()
                if job:
                    app._start_worker(pcm, job)
            return
        if app.jobs.active is None:
            rows = app.history.page()
            row = rows[0] if rows else {}
            result.update(first_result_s=monotonic()-issued, processing=row.get("processing"),
                          saved=row.get("storage"), delivery=row.get("delivery"),
                          meaning=expected_meaning(row.get("text", "")))
            timer.stop()
            qt.quit()

    timer.timeout.connect(tick)
    timer.start(25)
    with patch.object(app.hotkey, "start"), patch.object(app.hotkey, "stop"), patch.object(app.tray, "show"):
        app.run()
    identifier = app.lm.owned.get(RECOMMENDED_MODEL)
    if identifier:
        limit = monotonic()+45
        while monotonic() < limit:
            rows = manager._run_json(["ps", "--json"], 3)
            if isinstance(rows, list) and all(r.get("identifier") != identifier for r in rows):
                result["lease_expired"] = True
                break
            sleep(.5)
    print(json.dumps(result), flush=True)
    if (result.get("processing"), result.get("saved"), result.get("delivery"), result.get("meaning"),
            result.get("lease_expired")) != ("ready", "result", "not_requested", True, True):
        raise RuntimeError("Policy acceptance incomplete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", choices=("balanced", "performance", "economy"), required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="whisper-m3-policy-") as directory:
        measure(args.policy, Path(directory))
