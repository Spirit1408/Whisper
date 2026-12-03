"""Assemble a new offline Windows x64 folder using the installed, pinned M0-D4 inputs."""
import argparse
from dataclasses import asdict
from hashlib import file_digest
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "experiments/m0"))
from build_probe import PACKAGES, QT_FILES

APP = """artifact_library audio_recorder autostart clipboard_input command_palette config cursor_delivery delivery
delivery_worker design dictation gui history hotkey i18n input_commands input_policy input_ui
json_store lmstudio local_files local_http main overlay postprocessor preset_ui presets resources
rich_edit selection_input settings transcriber tray uia_guard win_target workspace""".split()

SKIP = shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc", "*.pdb", "*.lib", "test",
                              "tests", "testing", "idlelib", "tkinter", "ensurepip", "turtledemo",
                              "datasets", "testdata", "conftest.py", "*.sqlite*", "*.ipynb")


def copy(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, dest, ignore=SKIP)
    else:
        shutil.copyfile(source, dest)


def copy_text(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(source.read_text(encoding="utf-8").encode("utf-8"))


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def build(dest):
    if sys.version_info[:3] != (3, 11, 9) or sys.platform != "win32" or sys.maxsize < 2**32:
        raise SystemExit("Use the pinned Windows x64 CPython 3.11.9 project environment")
    pins = dict(line.split("==") for line in (ROOT / "requirements-baseline.txt").read_text().splitlines()
                if line and not line.startswith("#"))
    for package, version in pins.items():
        if metadata.version(package) != version:
            raise SystemExit("Installed wheel differs from lock: " + package)
    home = Path(sys.base_prefix)
    site = Path(sys.prefix) / "Lib/site-packages"
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    dotnet = Path(os.environ["ProgramFiles"]) / "dotnet"
    compiler = dotnet / "sdk/8.0.428/Roslyn/bincore/csc.dll"
    if not compiler.is_file():
        raise SystemExit("Building the deterministic launcher requires the .NET SDK 8.0.428")
    dest.mkdir(parents=True, exist_ok=False)
    for name in ("Lib", "DLLs", "LICENSE.txt", "python.exe", "python311.dll", "python3.dll",
                 "vcruntime140.dll", "vcruntime140_1.dll"):
        copy(home / name, dest / name)
    (dest / "python311._pth").write_bytes(b"Lib\nDLLs\npackages\nsrc\n")
    extensions = [str(f) for f in metadata.files("charset-normalizer")
                  if len(f.parts) == 1 and f.suffix == ".pyd"]
    for name in [*PACKAGES, *extensions, "nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_nvrtc/bin"]:
        copy(site / name, dest / "packages" / name)
    qt = site / "PySide6"
    for name in (*QT_FILES, "plugins/styles/qmodernwindowsstyle.dll", "plugins/imageformats/qico.dll"):
        copy(qt / name, dest / "packages/PySide6" / name)
    for dll in sorted(qt.glob("*140*.dll")):
        if not (dest / dll.name).exists():
            copy(dll, dest / dll.name)
    for package in pins:
        dist = metadata.distribution(package)
        for item in dist.files or ():
            if "__pycache__" in item.parts or item.suffix == ".pyc":
                continue
            if ".dist-info" in item.parts[0] and (item.name == "METADATA" or
                    "license" in str(item).lower() or "notice" in str(item).lower()):
                copy(dist.locate_file(item), dest / "packages" / item)
    for name in [*(n + ".py" for n in APP), "workspace.tsv", "selection_uia.ps1"]:
        copy_text(ROOT / "src" / name, dest / "src" / name)
    copy(ROOT / "src/local-ai-input.ico", dest / "src/local-ai-input.ico")
    # Only the two public aggregate rows consumed by the Models page.
    aggregates = []
    for line in (ROOT / "experiments/m3/results.jsonl").read_text().splitlines():
        row = json.loads(line)
        if row.get("kind") == "conditions" and row["run"] in ("main-14b", "main-9b"):
            aggregates.append(json.dumps({key: row[key] for key in ("kind", "run", "model", "summary")}))
    data = dest / "experiments/m3/results.jsonl"
    data.parent.mkdir(parents=True)
    data.write_bytes(("\n".join(aggregates) + "\n").encode())
    sys.path.insert(0, str(ROOT / "src"))
    from config import AppConfig
    import yaml
    (dest / "config.yaml").write_bytes(yaml.safe_dump(asdict(AppConfig())).encode())
    for name in ("workspace.py", "VERSION", "Verify.ps1"):
        copy_text(HERE / name, dest / name)
    copy_text(ROOT / "requirements-baseline.txt", dest / "build-inputs.txt")
    copy_text(ROOT / "docs/RELEASE.md", dest / "README.md")
    subprocess.run([dotnet / "dotnet.exe", compiler, "/nologo", "/deterministic+", "/optimize+",
                    "/target:winexe", "/platform:x64", "/nostdlib", "/reference:" + str(framework / "mscorlib.dll"),
                    "/pathmap:" + str(HERE) + "=/release", "/win32icon:src/local-ai-input.ico",
                    "/out:LocalAIInput.exe", str(HERE / "Launcher.cs")],
                   cwd=dest, check=True)
    manifest = "".join(f"{digest(p)}  {p.relative_to(dest).as_posix()}\n"
                       for p in sorted(dest.rglob("*")) if p.is_file())
    (dest / "SHA256SUMS").write_bytes(manifest.encode("utf-8"))
    print(f"{len(manifest.splitlines())} files, SHA256SUMS {digest(dest / 'SHA256SUMS')}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("destination", type=Path, help="New folder")
    build(cli.parse_args().destination.resolve())
