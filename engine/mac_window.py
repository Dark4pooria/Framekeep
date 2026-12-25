"""What Framekeep's windows need on a Mac, where pywebview shows them with Safari's engine."""
import fcntl
import threading
import types

import AppKit
import webview
import WebKit
from webview import util
from webview.platforms import cocoa

from . import paths, system


class _Configuration:
    """Gives every window a store of its own, in memory only. Left to itself, pywebview shares one
    between the windows and keeps it on the disk, sign-in cookies included."""

    @classmethod
    def alloc(cls):
        return cls()

    def init(self):
        made = WebKit.WKWebViewConfiguration.alloc().init()
        made.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
        return made


_webkit = types.ModuleType("WebKit")  # the same as the real one, but for that
_webkit.__getattr__ = lambda name: getattr(WebKit, name)
_webkit.WKWebViewConfiguration = _Configuration
cocoa.WebKit = _webkit

# The page's own rules forbid making code out of text, and Safari's engine applies them to pywebview's scripts too.
# pywebview does it twice: for the functions the page calls Python with, and for every answer that it sends back.
# So the page gets functions made the usual way, and the answers run as they are, without eval().
_FUNCTIONS = """
window.pywebview._createApi = function (list) {
  for (const { func } of list) {
    window.pywebview._returnValuesCallbacks[func] = {};
    window.pywebview.api[func] = (...given) => new Promise((resolve, reject) => {
      const id = String(Math.random()).slice(2);
      window.pywebview._checkValue(func, resolve, reject, id);
      window.pywebview._jsApiCallback(func, given, id);
    });
  }
};
"""
_load_js_files = util.load_js_files


def _with_functions(window, platform: str) -> tuple[str, str]:
    code, finish = _load_js_files(window, platform)
    return code + _FUNCTIONS, finish


util.load_js_files = _with_functions
webview.Window.evaluate_js = webview.Window.run_js


def already_running() -> bool:
    """macOS shows the open app rather than starting another, except when told to start a second one."""
    paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
    already_running.lock = open(paths.DATA_DIR / "running", "w")
    try:
        fcntl.flock(already_running.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    return False


def fit_to_screen(window) -> None:
    """Between the menu bar and the Dock, which leave less room on a MacBook than the window would like."""
    native = window.native
    room, frame = native.screen().visibleFrame(), native.frame()
    frame.size.width, frame.size.height = min(frame.size.width, room.size.width), min(frame.size.height, room.size.height)
    frame.origin.x = room.origin.x + (room.size.width - frame.size.width) / 2
    frame.origin.y = room.origin.y + (room.size.height - frame.size.height) / 2
    native.setFrame_display_(frame, False)


def colour_title_bar(window, back: int) -> None:
    colour = cocoa.BrowserView.nscolor_from_hex(f"#{back:06X}")
    native = window.native
    native.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
    native.setTitlebarAppearsTransparent_(True)
    native.setTitleVisibility_(AppKit.NSWindowTitleHidden)  # the sidebar says it already
    native.contentView().superview().subviews().lastObject().setBackgroundColor_(colour)


def confirm(message: str, yes: str, no: str) -> bool:
    """pywebview's own question would wait for the main thread, which is the one asking."""
    return cocoa.BrowserView.display_confirmation_dialog(yes, no, message)


def cookies(window) -> list[dict]:
    """Every cookie in a window's own store."""
    found, done = [], threading.Event()

    def keep(jar):
        found.extend({"name": str(c.name()), "value": str(c.value()), "domain": str(c.domain()), "path": str(c.path() or "/"),
                      "secure": bool(c.isSecure()), "httponly": bool(c.isHTTPOnly()),
                      "expires": c.expiresDate().timeIntervalSince1970() if c.expiresDate() else 0} for c in jar)
        done.set()

    def ask():
        if view := cocoa.BrowserView.instances.get(window.uid):  # it may have been closed just now
            view.webview.configuration().websiteDataStore().httpCookieStore().getAllCookies_(keep)
        else:
            done.set()
        return True

    system.on_main_thread(ask)
    done.wait(10)
    return found
