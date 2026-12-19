"""Framekeep's window."""
import ctypes
import os
import sys

import webview

from engine import APP_NAME, paths, signin
from engine.api import Api

ALREADY_EXISTS = 183
BACK, TEXT = 0x1F1F1F, 0xF3F3F3  # --room and --ink in ui/style.css


def already_running() -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    already_running.handle = kernel32.CreateMutexW(None, False, f"Local\\{APP_NAME}-running")
    if ctypes.get_last_error() != ALREADY_EXISTS:
        return False
    user32 = ctypes.windll.user32
    window = user32.FindWindowW(None, APP_NAME)
    if window:
        user32.ShowWindow(window, 9)
        user32.SetForegroundWindow(window)
    return True


def main():
    if already_running():
        return
    if sys.stdout is None:  # no console when packaged
        sys.stdout = sys.stderr = open(os.devnull, "w")
    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    webview.settings["SHOW_DEFAULT_MENUS"] = False

    api = Api()
    window = webview.create_window(APP_NAME, (paths.UI_DIR / "index.html").as_uri(), js_api=api,
                                   width=1360, height=860, min_size=(1080, 700), background_color=f"#{BACK:06X}")
    api._window, api._signin = window, signin

    def colour_title_bar():
        bgr = lambda rgb: (rgb & 0xFF) << 16 | rgb & 0xFF00 | rgb >> 16
        handle = window.native.Handle.ToInt64()
        for attribute, value in ((20, 1), (35, bgr(BACK)), (36, bgr(TEXT))):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(handle), attribute, ctypes.byref(ctypes.c_int(value)), 4)

    def closing():
        if api._queue.busy() and not window.create_confirmation_dialog(
                "Downloads are still running", "Close Framekeep and stop them?"):
            return False
        api._queue.stop_all()
        signin.close()

    window.events.before_show += colour_title_bar
    window.events.closing += closing
    webview.start(private_mode=True)
    api._lookup.set()
    api._queue.wipe()


if __name__ == "__main__":
    main()
