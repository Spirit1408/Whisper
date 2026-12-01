"""Entry point for the standalone Windows distribution."""
import ctypes
import os
from pathlib import Path
import sys
import sqlite3
from contextlib import closing

ROOT = Path(__file__).resolve().parent
sys.executable = str(ROOT / "python.exe")  # Private workers use redirected pipes.
sys.workspace_executable = str(ROOT / "LocalAIInput.exe")
os.environ.update(QT_PLUGIN_PATH=str(ROOT / "packages/PySide6/plugins"),
                  HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")


def check_runtime():
    from PySide6.QtWidgets import QApplication
    from sounddevice import get_portaudio_version
    import transcriber  # Registers the bundled GPU DLL directories.
    from faster_whisper.vad import get_vad_model
    import ctranslate2
    import main

    app = QApplication([])
    if app.platformName() != "windows" or get_portaudio_version()[0] <= 0:
        raise RuntimeError("platform_runtime")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE runtime_check USING fts5(body)")
    get_vad_model()
    for dll in ("cublas64_12.dll", "cudnn64_9.dll"):
        # Use the process search policy, as CTranslate2 does on its first inference.
        library = ctypes.WinDLL(dll, winmode=0)
        path = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetModuleFileNameW(ctypes.c_void_p(library._handle), path, len(path))
        if not 0 < length < len(path) or not Path(path.value).is_relative_to(ROOT / "packages"):
            raise RuntimeError("bundled_cuda_library")
    print("Qt Windows, PortAudio, SQLite, VAD and CUDA libraries OK", flush=True)
    devices = ctranslate2.get_cuda_device_count()
    print("CUDA devices:", devices, flush=True)
    if devices:
        print("CUDA compute types:", ", ".join(sorted(ctranslate2.get_supported_compute_types("cuda"))), flush=True)
    return 0


def launch():
    version = (ROOT / "VERSION").read_text(encoding="ascii").strip()
    if sys.argv[1:] == ["--version"]:
        print(version)
        return 0
    # Qt terminates the process if the Windows platform plugin cannot load.
    from PySide6 import QtWidgets
    plugin = ROOT / "packages/PySide6/plugins/platforms/qwindows.dll"
    ctypes.WinDLL(str(plugin))
    if sys.argv[1:] == ["--check-runtime"]:
        return check_runtime()
    from main import main
    return main(version=version)


if __name__ == "__main__":
    try:
        sys.exit(launch())
    except Exception as exc:
        if isinstance(exc, (OSError, ImportError)):
            message = "Workspace runtime could not load. Restore the complete release folder and run Verify.ps1."
        else:
            message = ("Workspace could not start (" + type(exc).__name__ + "). "
                       "Check config.yaml, the release manifest and access to the local profile.")
        if "--check-runtime" in sys.argv:
            print(message, file=sys.stderr)
        else:
            ctypes.windll.user32.MessageBoxW(None, message, "Local AI Input Workspace", 0x10)
        sys.exit(2)
