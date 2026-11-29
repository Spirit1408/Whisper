"""Drive the LM Studio local server and models through the `lms` CLI.

Status is probed over the OpenAI-compatible HTTP endpoint; lifecycle actions
(start the server, list/load models) shell out to the `lms` CLI so the
app can bring LM Studio to a ready state on demand.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from collections import Counter
from uuid import uuid4

import requests

from local_http import LocalEndpointError, local_base, request
from resources import memory_error

logger = logging.getLogger(__name__)

# Suppress console windows for child processes when running under pythonw.exe.
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class LMStudioManager:
    """Locate and control LM Studio via its `lms` command-line tool."""

    def __init__(self, base_url: str = "http://localhost:1234/v1", closing=None, *, dedicated=False,
                 idle_seconds=None):
        self.base_url = base_url.rstrip("/")
        self._closing = closing if closing is not None else threading.Event()
        self._lms_path: str | None = None
        self._lms_searched = False
        self.dedicated = dedicated
        self.idle_seconds = idle_seconds
        self.owned = {}  # Only identifiers returned by a successful load in this process.
        self.load_error = ""
        self._load_lock = threading.Lock()

    # --- CLI discovery -------------------------------------------------

    def lms_path(self) -> str | None:
        """Path to the `lms` executable, cached after the first lookup."""
        if not self._lms_searched:
            self._lms_path = self._find_lms()
            self._lms_searched = True
            logger.info("lms_cli_available=%s", bool(self._lms_path))
        return self._lms_path

    @staticmethod
    def _find_lms() -> str | None:
        on_path = shutil.which("lms")
        if on_path:
            return on_path
        home = Path.home()
        candidates = [
            home / ".lmstudio" / "bin" / "lms.exe",
            home / ".lmstudio" / "bin" / "lms",
            home / ".cache" / "lm-studio" / "bin" / "lms.exe",
        ]
        for path in candidates:
            if path.exists():
                return str(path)
        return None

    @property
    def available(self) -> bool:
        """True if the `lms` CLI is present (the server can be controlled)."""
        try:
            return local_base(self.base_url) == "http://127.0.0.1:1234/v1" and self.lms_path() is not None
        except LocalEndpointError:
            return False

    # --- low-level CLI runner -----------------------------------------

    def _run(self, args: list[str], timeout: float) -> subprocess.CompletedProcess[str] | None:
        if self._closing.is_set():
            return None
        # The CLI manages the default local service, not an arbitrary configured port.
        try:
            if local_base(self.base_url) != "http://127.0.0.1:1234/v1":
                return None
        except LocalEndpointError:
            return None
        lms = self.lms_path()
        if lms is None:
            return None
        try:
            result = subprocess.run(
                [lms, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_NO_WINDOW,
            )
        except (subprocess.TimeoutExpired, OSError, UnicodeError):
            logger.warning("lms_command_failed")
            return None
        if result.returncode != 0:
            logger.warning("lms_exit code=%d", result.returncode)
        return result

    def _run_json(self, args: list[str], timeout: float):
        result = self._run(args, timeout)
        if result is None or result.returncode != 0:
            return None
        try:
            return json.loads(result.stdout)
        except ValueError:
            logger.warning("lms_invalid_json")
            return None

    # --- status --------------------------------------------------------

    def is_server_up(self) -> bool:
        """Quick HTTP probe of the OpenAI-compatible endpoint."""
        if self._closing.is_set():
            return False
        try:
            request("GET", self.base_url, "/v1/models", timeout=2)
            return True
        except (requests.RequestException, LocalEndpointError):
            return False

    def wait_for_server(self, attempts: int = 20, interval: float = 0.5) -> bool:
        """Poll until the server answers or the attempts run out."""
        for _ in range(attempts):
            if self.is_server_up():
                return True
            if self._closing.wait(interval):
                return False
        return self.is_server_up()

    def list_llms(self) -> list[tuple[str, str]]:
        """Downloaded LLMs as [(model_key, display_name)] (embeddings excluded)."""
        data = self._run_json(["ls", "--json"], timeout=15)
        if not isinstance(data, list):
            return []
        return [
            (m["modelKey"], m["displayName"] if isinstance(m.get("displayName"), str) else m["modelKey"])
            for m in data
            if isinstance(m, dict) and m.get("type") == "llm" and isinstance(m.get("modelKey"), str)
            and m["modelKey"] and not m.get("deviceIdentifier")
        ]

    def native_models(self, timeout=2):
        """Installed files with their resident instances, including non-default endpoints."""
        try:
            models = request("GET", self.base_url, "/api/v1/models", timeout=timeout).json()["models"]
            return [m for m in models if isinstance(m, dict) and m.get("type") == "llm"
                    and isinstance(m.get("key"), str) and isinstance(m.get("loaded_instances"), list)]
        except (requests.RequestException, ValueError, KeyError, TypeError):
            return []

    def instance_rows(self):
        rows = self._run_json(["ps", "--json"], timeout=5)
        if isinstance(rows, list):
            return [m for m in rows if isinstance(m, dict) and m.get("type") == "llm"]
        return self._http_rows()

    def _http_rows(self, timeout=2):
        models = self.native_models(timeout)
        if models:
            return [{"modelKey": m["key"], "identifier": i.get("id")} for m in models
                    for i in m["loaded_instances"] if isinstance(i, dict)]
        # Older LM Studio versions expose an explicit residency flag in v0.
        try:
            data = request("GET", self.base_url, "/api/v0/models", timeout=timeout).json()["data"]
            return [{"modelKey": m["id"], "identifier": m["id"]} for m in data if isinstance(m, dict)
                    and m.get("type") == "llm" and m.get("state") == "loaded" and isinstance(m.get("id"), str)]
        except (requests.RequestException, ValueError, KeyError, TypeError):
            return []

    def ready_instances(self, rows):
        keys = Counter(r.get("modelKey") for r in rows if isinstance(r.get("modelKey"), str))
        ids = Counter(r.get("identifier") for r in rows if isinstance(r.get("identifier"), str))
        ready = {}
        for r in rows:
            key, identifier = r.get("modelKey"), r.get("identifier")
            if not isinstance(key, str) or not isinstance(identifier, str) or not identifier:
                continue
            if r.get("deviceIdentifier"):
                continue
            if keys[key] != 1 or ids[identifier] != 1 or r.get("status", "idle") != "idle" or r.get("queued"):
                continue
            if not self.dedicated or self.owned.get(key) == identifier:
                ready[key] = identifier
        return ready

    def loaded_llms(self) -> dict[str, str]:
        return self.ready_instances(self.instance_rows())

    def still_ready(self, key, identifier, timeout):
        if self.available:
            rows = self._run_json(["ps", "--json"], timeout=min(3, timeout))
            if not isinstance(rows, list):
                return False
            rows = [r for r in rows if isinstance(r, dict) and r.get("type") == "llm"]
        else:
            rows = self._http_rows(min(1, timeout / 2))
        return self.ready_instances(rows).get(key) == identifier

    # --- actions -------------------------------------------------------

    def start_server(self) -> bool:
        """Start only the default loopback listener after an explicit request."""
        result = self._run(["server", "start", "--bind", "127.0.0.1", "--port", "1234"], timeout=30)
        return result is not None and result.returncode == 0

    def load_model(self, model_key: str, timeout: float = 300.0) -> bool:
        """Load a model into memory. Blocks until loaded or the timeout."""
        with self._load_lock:
            self.load_error = "model load failed"
            return self._load_model(model_key, timeout)

    def _load_model(self, model_key, timeout):
        if not model_key or model_key.startswith("-") or model_key not in dict(self.list_llms()):
            return False
        running = self._run_json(["ps", "--json"], timeout=15)
        if not isinstance(running, list):
            return False
        matches = [m for m in running if isinstance(m, dict) and m.get("modelKey") == model_key]
        if matches:
            self.load_error = "model already resident, busy or ambiguous"
            return model_key in self.ready_instances([r for r in running if isinstance(r, dict)])
        if self.dedicated and running:
            self.load_error = "dedicated load requires an empty service"
            return False
        identifier = "dictation-" + uuid4().hex
        args = ["load", model_key, "--identifier", identifier, "--parallel", "1"]
        if self.dedicated:
            args += ["-c", "4096", "--gpu", "max"]
            if self.idle_seconds:
                args += ["--ttl", str(self.idle_seconds)]
        result = self._run([*args, "-y"], timeout=timeout)
        if result is None or result.returncode:
            if result and memory_error((result.stderr or "") + (result.stdout or "")):
                self.load_error = "insufficient memory to load model"
            elif result and result.returncode == 137:
                self.load_error = "model load stopped; check available memory"
            return False
        self.owned[model_key] = identifier
        return True
