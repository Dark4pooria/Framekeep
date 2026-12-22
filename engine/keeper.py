"""Keeps YouTube signed in on Windows, the way a browser does.

Google can tie a sign-in to the browser it was made in. A copy of its cookies then stops working within hours, so
keeping a copy meant signing in again every day. Instead Framekeep keeps that browser, in a folder only it uses (see
kept_window.py). It opens YouTube there, out of sight, before a sign-in is needed, which renews the sign-in just like
visiting YouTube does. yt-dlp then gets a copy of YouTube's own cookies for a single run. That copy is never saved, and the
rest of the Google sign-in never leaves the browser.

A Mac keeps a copy (see session.py): Safari's engine doesn't tie sign-ins to itself, and wouldn't encrypt them.
"""
import contextlib
import datetime
import json
import os
import re
import shutil
import threading
import time
import uuid
from collections import namedtuple
from pathlib import Path

import webview

from . import paths, session, system
from .sites import YOUTUBE, Site

HOME = "https://www.youtube.com/"
GOOD_FOR = 600  # seconds a copy is used for. YouTube replaces a key at each visit, and the one before it goes on working.
PATIENCE = 20  # seconds for a page to open
LINGER = 10  # seconds a page stays open, to finish renewing the sign-in

Copy = namedtuple("Copy", "folder when text")
_copy = None  # the last one, only ever in memory
_visiting = threading.Lock()  # one visit at a time
_noting = threading.Lock()  # so that nothing can write a sign-in back just after it was signed out
_lingering = None  # the thread that closes the page of the last visit
_open_windows = set()
_signing_in = set()  # the folders of sign-in windows that are open now
_hurry = threading.Event()  # set to close a lingering page early
_closing = threading.Event()  # set once, when the app closes
_threads = []


def handles(site: Site) -> bool:
    return site is YOUTUBE and not system.MAC


# Which folder is the one that is signed in

def _root() -> Path:
    return paths.DATA_DIR / "youtube"


_note = None  # what sign-in.json says, once it has been read. Only this app writes it.


def _patiently(work):
    """Windows refuses to open or replace a file that something else has open, such as a virus scanner, for a moment."""
    for tries in range(40):
        try:
            return work()
        except PermissionError:
            if tries == 39:
                raise
            time.sleep(0.05)


def _read() -> dict:
    global _note
    if _note is None:
        try:
            _note = json.loads(_patiently(lambda: (_root() / "sign-in.json").read_text(encoding="utf-8")))
        except (FileNotFoundError, ValueError):
            _note = {}
        except OSError:  # it's there, but can't be read. That isn't the same as being signed out.
            return {}
        if not isinstance(_note, dict):
            _note = {}
    return _note


def _write(**note) -> None:
    """When it was signed in, last seen working, last renewed and ended, to tell what went wrong. Nothing secret."""
    global _note
    _note = note
    tmp = _root() / "sign-in.new"
    with contextlib.suppress(OSError):  # then it's only remembered until the app closes
        _root().mkdir(parents=True, exist_ok=True)
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(note, f, indent=2)
            f.flush()
            os.fsync(f.fileno())  # or a power cut could leave an empty file
        _patiently(lambda: os.replace(tmp, _root() / "sign-in.json"))


def _update(folder: Path, **changes) -> bool:
    """Add to the note, unless this browser was signed out in the meantime."""
    with _noting:
        if current() != folder:
            return False
        _write(**{**_read(), **changes})
        return True


def _now() -> str:
    return datetime.datetime.now().isoformat(" ", "minutes")


def current() -> Path | None:
    name = _read().get("folder")
    if not isinstance(name, str) or not re.fullmatch(r"[0-9a-f]{32}", name) or not (_root() / name).is_dir():
        return None
    return _root() / name


def signed_in() -> bool:
    return current() is not None


def new_folder() -> Path:
    """For a sign-in window. It is deleted again unless adopt() keeps it."""
    folder = _root() / uuid.uuid4().hex
    _signing_in.add(folder)
    return folder


def abandon(folder: Path) -> None:
    """The sign-in window has closed."""
    _signing_in.discard(folder)
    _later(_tidy)


def _tidy(tries=30) -> None:
    """Delete every browser but the one that is signed in. Their files stay in use for a moment after a window closes."""
    for _ in range(tries):
        kept = current()
        if _note is None:  # it couldn't be read, so which one is signed in isn't known
            return
        left = [f for f in _root().glob("*") if f.is_dir() and f != kept and f not in _signing_in]
        for folder in left:
            shutil.rmtree(folder, ignore_errors=True)
        if not any(folder.exists() for folder in left):
            return
        time.sleep(0.5)


def _later(work, *args) -> threading.Thread:
    thread = threading.Thread(target=work, args=args, daemon=True)
    _threads[:] = [t for t in _threads if t.is_alive()] + [thread]
    thread.start()
    return thread


def settle() -> None:
    """Wait for whatever is still going on in the background."""
    for thread in list(_threads):
        thread.join()


# Windows

def _can_open() -> bool:
    return bool(webview.windows) and not _closing.is_set()


def _open(page: str, folder: Path):
    from . import kept_window
    return kept_window.create("YouTube", page, folder, keep=True, hidden=True)


def _login(window) -> tuple[str | None, bool]:
    """YouTube's cookies: none of them when it's signed out, None when the browser doesn't answer. Then whether Google has
    tied this sign-in to the browser, which shows in the names of its cookies."""
    from . import kept_window
    found = kept_window.cookies(window, YOUTUBE.domain)
    if found is None:
        return None, False
    text = session.to_netscape([c for c in found if "value" in c], YOUTUBE)
    return text if session.has_login(text, YOUTUBE) else "", any("PSIDRTS" in c["name"] for c in found)


def _reached(window) -> bool:
    from . import kept_window
    return kept_window.reached(window)


def _wait(window) -> None:
    deadline = time.monotonic() + PATIENCE
    while window in _open_windows and not window.events.loaded.wait(0.1) and time.monotonic() < deadline:
        pass


def _close(window) -> None:
    _open_windows.discard(window)
    try:
        window.destroy()
    except Exception:  # it's gone already
        pass


def close() -> None:
    """The app only ends with its last window, so close the hidden ones too."""
    _closing.set()
    _hurry.set()
    for window in list(_open_windows):
        _close(window)


# The sign-in

def adopt(window, folder: Path) -> bool:
    """Keep the browser of a sign-in window that has just been signed in to. False if it isn't after all."""
    global _copy, _lingering
    with _visiting:
        text, tied = _login(window)
        if not text:
            return False
        with _noting:
            _write(folder=folder.name, since=_now(), checked=_now(), tied=tied)
        _signing_in.discard(folder)
        _copy = Copy(folder, time.monotonic(), text)
        _open_windows.add(window)
        window.hide()
        window.load_url(HOME)
        _lingering = _later(_linger, window, folder)
    _later(_tidy)  # a browser from before
    return True


def cookies(again=False) -> str | None:
    """A copy of YouTube's cookies for one run, or None when signed out. `again` when the last copy was refused."""
    global _copy, _lingering
    asked = time.monotonic()
    with _visiting:
        folder = current()
        if not folder:
            return None
        copy = _copy if _copy and _copy.folder == folder else None
        if copy and (copy.when > asked if again else time.monotonic() - copy.when < GOOD_FOR):
            return copy.text
        last = copy.text if copy else None
        if not _can_open():
            return last
        if _lingering:  # a page may still be open from the visit before, and one at a time is enough
            _hurry.set()
            _lingering.join()
            if not _closing.is_set():
                _hurry.clear()
        try:
            window = _open(HOME, folder)
        except Exception:
            return last
        _open_windows.add(window)
        text, tied = _visit(window)
        if current() != folder:  # signed out meanwhile
            _close(window)
            _later(_tidy)
            return None
        if not text:
            _close(window)
            if text is None:  # the browser failed, which says nothing about the sign-in
                return last
            _ended()
            return None
        if _reached(window) and not _update(folder, checked=_now(), tied=tied):
            text = None
        _copy = Copy(folder, time.monotonic(), text) if text else None
        _lingering = _later(_linger, window, folder)
    return text


def _visit(window) -> tuple[str | None, bool]:
    _wait(window)
    text, tied = _login(window)
    if text != "":
        return text, tied
    # YouTube has dropped the sign-in. While Google still has it, its page passes straight through and signs in again.
    window.load_url(YOUTUBE.signin_page)
    _wait(window)
    deadline = time.monotonic() + PATIENCE / 2
    while text == "" and time.monotonic() < deadline and not _closing.is_set():
        text, tied = _login(window)
        time.sleep(0.2 if text == "" else 0)
    # Only when Google's own page has opened, and wants a password, has the sign-in ended. No internet says nothing.
    return (text, tied) if text or _reached(window) and not _closing.is_set() else (None, False)


def _linger(window, folder: Path) -> None:
    """Let the page finish renewing the sign-in, take the newest copy, and close."""
    global _copy
    _wait(window)
    _hurry.wait(LINGER)
    text = "" if _closing.is_set() else _login(window)[0]
    before = _copy
    if text and before and before.folder == folder:
        if _update(folder, **({"renewed": _now()} if _keys(text) != _keys(before.text) else {})):
            _copy = Copy(folder, time.monotonic(), text)
    elif text == "" and not _closing.is_set():  # dropped at once, so look again before the next run
        _copy = None
    _close(window)


def _keys(text: str) -> list[str]:
    """The ones that YouTube replaces at each visit."""
    return sorted(line for line in text.splitlines() if "PSIDTS\t" in line)


def _ended() -> None:
    note = _read()
    forget()
    with _noting:
        if not current():  # nobody has signed in again since
            _write(**{**note, "folder": "", "ended": _now()})


def forget() -> None:
    """Sign out: delete the browser, and everything in it."""
    global _copy
    with _noting:
        _write()
        _copy = None
    for window in list(_open_windows):
        _close(window)
    _later(_tidy)


def start() -> None:
    """When the app opens: clear away what was left behind, and renew the sign-in. That makes the first link quicker, and
    shows early on when the sign-in has ended."""
    if not handles(YOUTUBE):
        return
    system.forget_secret(paths.DATA_DIR / "session-youtube.bin")  # the copy that versions before 2.2 kept
    _tidy()
    if folder := current():  # what its pages left behind would only grow
        for name in ("Cache", "Code Cache"):
            shutil.rmtree(folder / "EBWebView" / "Default" / name, ignore_errors=True)
    cookies()


def stop() -> None:
    """After the last window: one more try at deleting a browser that was signed out just before."""
    if handles(YOUTUBE):
        _tidy(tries=6)
