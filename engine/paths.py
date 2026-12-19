"""Where things live, both when run from source and when packaged."""
import ctypes
import os
import sys
import uuid
from ctypes import wintypes
from pathlib import Path

from . import APP_NAME

FROZEN = getattr(sys, "frozen", False)
# Packaged: the folder holding Framekeep.exe. From source: the project folder.
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent.parent
UI_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR)) / "ui"
BIN_DIR = APP_DIR / "bin"
YTDLP = BIN_DIR / "yt-dlp.exe"
FFMPEG = BIN_DIR / "ffmpeg.exe"
DENO = BIN_DIR / "deno.exe"

DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_NAME
JOBS_DIR = DATA_DIR / "jobs"
SETTINGS_FILE = DATA_DIR / "settings.json"


def can_change(folder: Path) -> bool:
    """Whether Windows lets us write here. os.access doesn't know: it only looks at the read-only mark."""
    probe = folder / f".framekeep-{uuid.uuid4().hex}"
    try:
        os.close(os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_TEMPORARY))
    except PermissionError:
        return False
    return True


def videos_folder() -> Path:
    """The user's Videos folder, even if they moved it to another drive."""
    folder_id = uuid.UUID("18989B1D-99B5-455B-841C-AB7C74E4DDFC").bytes_le
    out = ctypes.c_wchar_p()
    get = ctypes.windll.shell32.SHGetKnownFolderPath
    get.argtypes = [ctypes.c_char_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
    try:
        if get(folder_id, 0, None, ctypes.byref(out)) == 0 and out.value:
            return Path(out.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)
    return Path.home() / "Videos"
