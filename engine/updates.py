"""Getting a newer Framekeep from its releases on GitHub."""
import hashlib
import http.client
import json
import re
import shutil
import tempfile
import time
import urllib.error
from dataclasses import dataclass
from pathlib import Path

from . import VERSION, paths, system, web
from .sites import DownloadError

RELEASES = "https://github.com/Dark4pooria/Framekeep/releases/"
# A small file in every release, made by build.yml. GitHub's API says the same, but only answers an address 60 times an hour.
LATEST = RELEASES + "latest/download/update.json"
FILE = "Framekeep.dmg" if system.MAC else "FramekeepSetup.exe"
LIMIT = 1_000_000_000  # bytes
NOT_READY = "The newest version isn’t ready to download yet. Try again in a few minutes."
DAMAGED = "The new version didn’t arrive in one piece, so nothing was changed. Try again."


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    sha256: str

    @property
    def address(self) -> str:
        return f"{RELEASES}download/v{self.version}/{FILE}"


def folder() -> Path:
    return paths.DATA_DIR / "update"


def wipe(tries=60) -> None:
    """Delete what earlier updates left. The installer that opened this app may take a moment to close."""
    left = [p for p in folder().glob("*") if p.is_dir()]
    while left and tries:
        for old in left:
            shutil.rmtree(old, ignore_errors=True)
        left, tries = [p for p in left if p.exists()], tries - 1
        if left:
            time.sleep(0.5)


def secure(address: str) -> bool:
    return address.lower().startswith("https://")


def _open(address: str):
    try:
        return web.fetch(address, secure, **{"User-Agent": "Framekeep"})
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            raise DownloadError("GitHub is limiting requests right now. Wait a few minutes, then try again.", "limit") from None
        raise DownloadError(NOT_READY if e.code == 404 else f"GitHub answered with an error ({e.code}). Try again later.", "network") from None
    except (OSError, http.client.HTTPException):
        raise DownloadError("Couldn’t reach GitHub. Check your internet connection, then try again.", "network") from None


def latest() -> Release | None:
    """The newest version, or None if this is it."""
    with _open(LATEST) as answer:
        try:
            about = json.loads(answer.read(100_000))
            version = re.fullmatch(r"\d+\.\d+\.\d+", about["version"])[0]
            if _number(version) <= _number(VERSION):
                return None
            file = about["files"][FILE]
            found = Release(version, int(file["size"]), re.fullmatch(r"[0-9a-f]{64}", file["sha256"])[0])
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
            raise DownloadError(NOT_READY, "network") from None
    if not 0 < found.size <= LIMIT:
        raise DownloadError(NOT_READY, "network")
    return found


def _number(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.split(".")))


def download(release: Release, show) -> Path:
    """The new version's file, only if it's exactly the one GitHub has. show(fraction)."""
    folder().mkdir(parents=True, exist_ok=True)
    to = Path(tempfile.mkdtemp(dir=folder()))
    file, got, checksum = to / FILE, 0, hashlib.sha256()
    try:
        with _open(release.address) as answer, open(file, "wb") as out:
            while got <= release.size and (data := _read(answer)):
                got += len(data)
                checksum.update(data)
                out.write(data)
                show(min(got / release.size, 1.0))
        if got != release.size or checksum.hexdigest() != release.sha256:
            raise DownloadError(DAMAGED, "network")
        return file
    except BaseException:
        shutil.rmtree(to, ignore_errors=True)
        raise


def _read(answer) -> bytes:
    try:
        return answer.read(1 << 18)
    except (OSError, http.client.HTTPException):
        raise DownloadError("The connection to GitHub broke. Try again.", "network") from None
