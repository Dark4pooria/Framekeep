"""Browser windows with files of their own, on Windows.

pywebview gives all of its windows the same folder and the same private mode. Here a window gets its own folder, which
also means an engine of its own, and one that is kept stays signed in the way a normal browser does: Edge's engine
encrypts its cookies for this Windows user, and holds on to whatever Google ties the sign-in to.
"""
import contextlib
import functools
import threading

import webview
from webview.platforms import edgechromium, winforms  # these make Windows' own libraries available

from System import Action
from System.Collections.Generic import List
from System.Threading.Tasks import Task

from . import signin

_creating = threading.Lock()


class _Browser(edgechromium.EdgeChrome):
    """Shows a website, so nothing in it is trusted: unlike the app's own page, it can't call the app."""
    def __init__(self, form, window, folder, kept):
        self._kept, self.reached = kept, False
        with self._mode():
            super().__init__(form, window, folder)

    @contextlib.contextmanager
    def _mode(self):
        """Not private while pywebview sets up a window that is kept. That happens on the one thread all windows share."""
        shared = edgechromium._state["private_mode"]
        edgechromium._state["private_mode"] = shared and not self._kept
        try:
            yield
        finally:
            edgechromium._state["private_mode"] = shared

    def on_webview_ready(self, sender, args):
        if self._kept and args.IsSuccess:  # nothing that is typed is remembered
            settings = sender.CoreWebView2.Settings
            settings.IsPasswordAutosaveEnabled = settings.IsGeneralAutofillEnabled = False
        with self._mode():
            super().on_webview_ready(sender, args)

    def on_navigation_start(self, sender, args):
        self.reached = False
        sender.CoreWebView2.IsMuted = not self.form.Visible  # nothing is heard from a page that's out of sight
        super().on_navigation_start(sender, args)

    def on_navigation_completed(self, sender, args):
        self.reached = args.IsSuccess
        super().on_navigation_completed(sender, args)

    def on_new_window_request(self, sender, args):
        """pywebview opens these in place of the page. An advert in a frame of its own mustn't be able to do that by itself."""
        if args.IsUserInitiated:
            super().on_new_window_request(sender, args)
        else:
            args.Handled = True

    def _ignore(self, *_):
        pass

    on_script_notify = _ignore  # pywebview would let the page move and show the window
    on_web_resource_request = on_web_resource_response = _ignore  # it would copy every cookie that's sent, Google's too

    def clear_user_data(self):
        """pywebview deletes the folder of the last window to close."""
        if self._kept:
            self.webview.Dispose()
        else:
            super().clear_user_data()


class _HiddenForm(winforms.BrowserView.BrowserForm):
    """pywebview shows a hidden window for a moment, and that takes the keyboard from the program that's in use."""
    TopMost = None  # setting it does the same, and so does a smallest size

    def Show(self):
        self.pywebview_window.events.shown.set()


def create(title: str, page: str, folder, keep=False, hidden=False):
    """pywebview only looks for these three while it makes the window, so they are changed for one window at a time."""
    with _creating:
        before = winforms.cache_dir, edgechromium.EdgeChrome, winforms.BrowserView.BrowserForm
        winforms.cache_dir, edgechromium.EdgeChrome = str(folder), functools.partial(_Browser, kept=keep)
        if hidden:
            winforms.BrowserView.BrowserForm = _HiddenForm
        try:
            return webview.create_window(title, page, width=560, height=820, hidden=hidden, min_size=(0, 0) if hidden else (200, 100))
        finally:
            winforms.cache_dir, edgechromium.EdgeChrome, winforms.BrowserView.BrowserForm = before


def reached(window) -> bool:
    """Whether the page opened, rather than the engine's own page about there being no internet."""
    return window.native.browser.reached


def cookies(window, domain="", timeout=10):
    """Every cookie in the window's browser, or None if it doesn't answer. Of cookies outside `domain`, only the name."""
    answer, done = [], threading.Event()

    def keep(task):
        with contextlib.suppress(Exception):  # the window was closed just now
            found = []
            for c in task.Result:
                own = not domain or ("." + c.Domain.lstrip(".")).endswith("." + domain)
                found.append(signin.cookie(c.Name, c.Value, c.Domain, c.Path, c.Expires.ToString("r"), c.IsSecure, c.IsHttpOnly)
                             if own else {"name": c.Name, "domain": c.Domain})
            answer.append(found)
        done.set()

    def ask():
        try:
            browser.webview.CoreWebView2.CookieManager.GetCookiesAsync("").ContinueWith(
                Action[Task[List[edgechromium.CoreWebView2Cookie]]](keep), browser.syncContextTaskScheduler)
        except Exception:  # the engine didn't start
            done.set()

    try:
        browser = window.native.browser
        browser.webview.BeginInvoke(Action(ask))
    except Exception:  # there is no browser any more
        return None
    done.wait(timeout)
    return answer[0] if answer else None
