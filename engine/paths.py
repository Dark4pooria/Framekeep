"""Where things live, both when run from source and when packaged."""
import contextlib
import sys
from pathlib import Path

from . import system

FROZEN = getattr(sys, "frozen", False)
# Packaged: the folder holding the program itself. From source: the project folder.
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent.parent
UI_DIR = (Path(getattr(sys, "_MEIPASS", APP_DIR)) / "ui").resolve()
BIN_DIR = APP_DIR.parent / "Helpers" if FROZEN and system.MAC else APP_DIR / "bin"
_END = "" if system.MAC else ".exe"
YTDLP = BIN_DIR / f"yt-dlp{_END}"
FFMPEG = BIN_DIR / f"ffmpeg{_END}"
DENO = BIN_DIR / f"deno{_END}"

DATA_DIR = system.data_folder()
JOBS_DIR = DATA_DIR / "jobs"
SETTINGS_FILE = DATA_DIR / "settings.json"
EDIT_FILE = DATA_DIR / "edit.json"  # the editor's timeline, so it's still there next time
# A Mac app has to stay exactly as it was signed, so there an updated yt-dlp lives with the settings.
UPDATED_YTDLP = DATA_DIR / "bin" / YTDLP.name


def ytdlp() -> Path:
    """The yt-dlp to use: the updated one, unless the app came with a newer one since."""
    if system.MAC:
        with contextlib.suppress(OSError):
            if UPDATED_YTDLP.stat().st_mtime > YTDLP.stat().st_mtime:
                return UPDATED_YTDLP
    return YTDLP
