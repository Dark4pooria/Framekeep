"""Framekeep's window."""
import os
import sys
import threading
import time
from types import SimpleNamespace

import webview
from webview import dom

from engine import APP_NAME, keeper, paths, signin, system
from engine.api import Api

BACK, TEXT = 0x161517, 0xF1F2F6  # the title bar is the same dark as the window around the sheet

if system.MAC:
    from engine import mac_window
else:
    import ctypes

    ALREADY_EXISTS = 183


def already_running() -> bool:
    if system.MAC:
        return mac_window.already_running()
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
    webview.settings["SHOW_DEFAULT_MENUS"] = system.MAC  # where the menu bar is what makes ⌘C and ⌘V work

    api = Api()
    window = webview.create_window(APP_NAME, (paths.UI_DIR / "index.html").as_uri(), js_api=api,
                                   width=1360, height=860, min_size=(1080, 700), background_color=f"#{BACK:06X}")
    api._window, api._signin = window, signin

    def colour_title_bar():
        if system.MAC:
            mac_window.fit_to_screen(window)
            return mac_window.colour_title_bar(window, BACK)
        bgr = lambda rgb: (rgb & 0xFF) << 16 | rgb & 0xFF00 | rgb >> 16
        handle = window.native.Handle.ToInt64()
        for attribute, value in ((20, 1), (35, bgr(BACK)), (36, bgr(TEXT))):  # 20: light buttons, for a dark bar
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(handle), attribute, ctypes.byref(ctypes.c_int(value)), 4)
        # Name and icon are in the sidebar already, so the bar shows neither. The taskbar still does.
        ctypes.windll.uxtheme.SetWindowThemeAttribute(ctypes.c_void_p(handle), 1, (ctypes.c_uint32 * 2)(0x3, 0x3), 8)

    def take_files():
        """Hear about files dropped into the window. pywebview's own way to ask for that runs eval in the page, which
        the page's rules forbid, so ui/editor.js sends the event and this is only where it arrives."""
        window.dom._elements["document"] = SimpleNamespace(_event_handlers={"drop": [api._dropped]})
        dom._dnd_state["num_listeners"] = 1

    def stop_anyway() -> bool:
        if system.MAC:
            return mac_window.confirm("Framekeep is still working. Quit it and stop what it’s doing?", "Stop and quit", "Keep working")
        return window.create_confirmation_dialog("Framekeep is still working", "Close it and stop what it’s doing?")

    def closing():
        if api._queue.busy() and not stop_anyway():
            return False
        api._queue.stop_all()
        api._library.stop()
        signin.close()
        if system.MAC:  # Quit ends the app right after this, so the tidying up can't wait until later
            api._lookup.set()
            deadline = time.time() + 3
            while api._queue.busy() and time.time() < deadline:
                time.sleep(0.05)
            api._queue.wipe()

    def renew_sign_in():
        keeper.start()
        window.run_js("refresh()")  # it may turn out to have ended

    window.events.before_show += colour_title_bar
    window.events.closing += closing
    window.events.loaded += take_files
    window.events.loaded += lambda: threading.Thread(target=renew_sign_in, daemon=True).start()
    webview.start(private_mode=True)
    api._lookup.set()
    api._queue.wipe()
    keeper.stop()
    if system.MAC:  # pywebview may still be handing the page an answer, and without a page that would never end
        os._exit(0)


if __name__ == "__main__":
    main()
