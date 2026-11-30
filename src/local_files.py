"""Local-only file selection and atomic creation of user-requested exports."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from presets import InvalidPreset


def local_file(filename):
    path = Path(filename)
    if os.name == "nt":
        from ctypes import windll

        # Reject UNC, device namespaces and mapped network drives before opening
        # the file. Check the resolved volume too for local junctions.
        for resolve in (False, True):
            if resolve:
                path = path.resolve()
            if (
                not path.is_absolute()
                or len(path.drive) != 2
                or path.is_reserved()
                or any(":" in part for part in path.parts[1:])
                or windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6)
            ):
                raise InvalidPreset("local_file_required")
    return path


def write_new_file(path, data):
    tmp = NamedTemporaryFile(dir=path.parent, prefix=".dictation-export-", suffix=".tmp", delete=False)
    staging = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
        # On Windows rename fails when the target exists. link has the same
        # create-only guarantee on POSIX, where rename would overwrite it.
        if os.name == "nt":
            staging.rename(path)
        else:
            os.link(staging, path)
    finally:
        staging.unlink(missing_ok=True)
