"""Sign in on the site's own page (Google's, for YouTube), in a separate private window.

The window has no access to the app, and the app never reads what is typed in it. Once
the site reports a signed-in account, that site's cookies are saved (see session.py),
the window's other cookies are wiped, and it closes.

On Windows it runs in a browser engine of its own. Edge's engine sometimes crashes as Google's
page closes (seen in 2 of 13 tries), and sharing one engine turned the app's own window blank.
"""
import email.utils
import shutil
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

import webview

from . import paths, session, system
from .sites import Site

_window = None


def _read_cookies(window) -> list[dict]:
    if system.MAC:
        from . import mac_window
        return mac_window.cookies(window)
    out = []
    for jar in window.get_cookies() or []:
        for name, m in jar.items():
            try:
                expires = email.utils.parsedate_to_datetime(m["expires"]).timestamp()
            except (TypeError, ValueError, OSError, OverflowError):
                expires = 0
            out.append({"name": name, "value": m.value, "domain": m["domain"], "path": m["path"] or "/",
                        "secure": bool(m["secure"]), "httponly": bool(m["httponly"]),
                        "expires": expires if expires > time.time() else 0})
    return out


def _create(title: str, page: str, folder: Path):
    """A window whose engine keeps its files in this folder. A folder of its own means an engine of its own.
    A Mac needs no folder: mac_window.py keeps each window's files in memory."""
    if system.MAC:
        return webview.create_window(title, page, width=560, height=820)
    from webview.platforms import winforms
    shared, winforms.cache_dir = winforms.cache_dir, str(folder)
    try:
        return webview.create_window(title, page, width=560, height=820)
    finally:
        winforms.cache_dir = shared


def _remove(folder: Path) -> None:
    """Delete the engine's files, which stay in use for a moment after the window closes."""
    for _ in range(30):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.5)


def open_window(site: Site, on_signed_in) -> None:
    global _window
    if _window is not None:
        _window.restore()
        if system.MAC:  # where that only brings a minimised window back, not one behind others
            _window.show()
        return
    folder = paths.JOBS_DIR / f"sign-in-{uuid.uuid4().hex}"  # this whole place is also emptied at every start
    window = _window = _create(f"Sign in to {site.name}", site.signin_page, folder)

    def watch():
        """Look once a second, because a site can sign someone in without loading a new page."""
        looks = showing = waits = 0
        shown = ""
        while _window is window:
            time.sleep(1)
            url = urllib.parse.urlsplit(window.get_current_url() or "")
            if _window is window and url.hostname and url.hostname != shown:  # there is no address bar to see it in
                shown = url.hostname
                window.set_title(f"{shown if len(shown) <= 40 else '…' + shown[-40:]} - Sign in to {site.name}")
            if _window is not window or url.scheme != "https" or url.hostname != site.home:
                continue
            if site.open_login and looks < 20 and showing < 4:  # then leave the page to the person
                looks += 1
                showing += bool(window.evaluate_js(site.open_login))
            if not any(c["name"] in site.login_cookies for c in _read_cookies(window)):
                continue
            # While YouTube's own pages are open they replace the keys of the sign-in, and the older ones stop working
            # some time later. So copy them from a page that runs nothing, and never open another with them.
            if site.quiet_page and url.geturl() != site.quiet_page and waits < 15:
                if not waits:
                    window.load_url(site.quiet_page)
                waits += 1
                continue
            time.sleep(1)  # let the site finish setting the rest
            session.save(session.to_netscape(_read_cookies(window), site), site)
            on_signed_in()
            window.clear_cookies()
            window.destroy()
            return

    def closed():
        global _window
        _window = None
        threading.Thread(target=_remove, args=(folder,), daemon=True).start()

    window.events.closed += closed
    threading.Thread(target=watch, daemon=True).start()


def close() -> None:
    if _window is not None:
        _window.destroy()


def is_open() -> bool:
    return _window is not None
