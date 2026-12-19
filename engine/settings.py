"""What the app remembers between runs."""
import json
import os
from pathlib import Path

from . import downloader, paths, subtitles, system

DEFAULTS = {"folder": "", "size": "medium", "position": "bottom", "quality": 1080, "language": "", "kind": ""}


def _valid(key, value) -> bool:
    if key == "quality":
        return value in downloader.LADDER
    if key == "size":
        return value in subtitles.SIZES
    if key == "position":
        return value in subtitles.POSITIONS
    return type(value) is type(DEFAULTS[key])


def load() -> dict:
    try:
        saved = json.loads(paths.SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    out = {k: saved[k] if k in saved and _valid(k, saved[k]) else v for k, v in DEFAULTS.items()}
    if not out["folder"] or not Path(out["folder"]).is_dir():
        out["folder"] = str(system.videos_folder())
    return out


def save(**changes) -> dict:
    current = load()
    current.update({k: v for k, v in changes.items() if k in DEFAULTS and _valid(k, v)})
    paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = paths.SETTINGS_FILE.with_suffix(".new")
    tmp.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, paths.SETTINGS_FILE)
    return current
