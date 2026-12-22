"""Staying signed in to YouTube on Windows, in a browser that is kept."""
import contextlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from engine import downloader, keeper, paths, proc, session, system
from engine.sites import BILIBILI, YOUTUBE

ROOT = Path(__file__).resolve().parent.parent


class Google:
    """What YouTube does with a sign-in: every visit replaces a key, and only the newest key and the one before it work."""
    def __init__(self):
        self.key, self.youtube, self.google, self.visits = 1, True, True, 0

    def accepts(self, text):
        return self.youtube and any(f"key{k}\n" in text for k in (self.key, self.key - 1))


class Window:
    """A hidden window of the kept browser."""
    def __init__(self, google, reachable=True):
        self.google, self.reachable, self.url = google, reachable, ""
        self.events, self.shown, self.open, self.running = mock.MagicMock(), True, True, False
        self.events.loaded = threading.Event()

    def load_url(self, url):
        self.url = url
        if not self.reachable:
            return
        self.google.visits += 1
        self.running = url == keeper.HOME
        if url == YOUTUBE.signin_page and self.google.google:
            self.google.youtube = True  # Google still knows the person, and passes them straight on
        self.events.loaded.set()

    def login(self):
        if not self.google.youtube:
            return "", False
        text = session.to_netscape([{"name": "LOGIN_INFO", "value": f"key{self.google.key}", "domain": ".youtube.com",
                                     "path": "/", "httponly": True, "expires": 2000000000}], YOUTUBE)
        self.google.key, self.running = self.google.key + self.running, False  # a moment later, the page replaces the key
        return text, True

    def hide(self):
        self.shown = False

    def destroy(self):
        self.open = False


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.google, self.windows, self.reachable = Path(tmp.name), Google(), [], True
        for patch in (mock.patch.object(paths, "DATA_DIR", self.dir), mock.patch.object(keeper, "handles", lambda site: site is YOUTUBE),
                      mock.patch.object(keeper, "_open", self.open), mock.patch.object(keeper, "_login", Window.login),
                      mock.patch.object(keeper, "LINGER", 0), mock.patch.object(keeper, "PATIENCE", 0.3),
                      mock.patch.object(keeper, "_copy", None), mock.patch.object(keeper, "_lingering", None),
                      mock.patch.object(keeper, "_note", None),
                      mock.patch.object(keeper, "_can_open", lambda: True),
                      mock.patch.object(keeper, "_reached", lambda window: window.reachable),
                      mock.patch.object(keeper, "_closing", threading.Event()), mock.patch.object(keeper, "_hurry", threading.Event())):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(keeper.settle)

    def open(self, url, folder):
        self.assertTrue(folder.is_dir())
        window = Window(self.google, self.reachable)
        window.load_url(url)
        self.windows.append(window)
        return window

    def sign_in(self):
        folder = keeper.new_folder()
        folder.mkdir(parents=True)
        window = Window(self.google)
        window.url = YOUTUBE.quiet_page
        self.assertTrue(keeper.adopt(window, folder))
        keeper.settle()
        return folder, window

    def later(self):
        """Long enough for the last copy not to be used again."""
        keeper.settle()
        if keeper._copy:
            keeper._copy = keeper._copy._replace(when=keeper._copy.when - keeper.GOOD_FOR - 1)


class KeeperTests(Case):
    def test_it_stays_signed_in_day_after_day(self):
        self.sign_in()
        said, stop = set(), threading.Event()

        def interface():  # asks all the time
            while not stop.is_set():
                said.add(session.signed_in(YOUTUBE))
        asking = threading.Thread(target=interface)
        asking.start()
        for _ in range(30):
            self.later()
            with session.cookie_args(self.dir, YOUTUBE) as args:
                self.assertTrue(self.google.accepts(Path(args[1]).read_text()))
        stop.set()
        asking.join()
        self.assertEqual(said, {True})

    def test_another_program_reading_the_note_never_signs_out(self):
        """A virus scanner, say. Windows then refuses to replace the file, or to open it."""
        folder, _ = self.sign_in()
        self.later()
        with (self.dir / "youtube" / "sign-in.json").open(), mock.patch.object(keeper.time, "sleep"):
            self.assertTrue(self.google.accepts(keeper.cookies()))
            keeper.settle()
        keeper._note = None  # the app opens again, and can't read it
        with mock.patch.object(Path, "read_text", side_effect=PermissionError), mock.patch.object(keeper.time, "sleep"):
            keeper._tidy(tries=1)
        self.assertEqual(keeper.current(), folder)

    def test_it_is_still_signed_in_after_a_restart(self):
        folder, _ = self.sign_in()
        keeper._note = keeper._copy = None
        self.assertEqual(keeper.current(), folder)
        self.assertTrue(self.google.accepts(keeper.cookies()))

    def test_a_copy_outlives_the_visit_it_came_from(self):
        """The page replaces the key a moment after the copy is handed over."""
        self.sign_in()
        self.later()
        text = keeper.cookies()
        keeper.settle()
        self.assertTrue(self.google.accepts(text))
        self.assertTrue(self.google.accepts(keeper.cookies()))

    def test_links_in_a_row_need_one_visit(self):
        self.sign_in()
        self.later()
        before = self.google.visits
        for _ in range(5):
            keeper.cookies()
        self.assertEqual(self.google.visits, before + 1)

    def test_no_window_stays_open_or_shows(self):
        _, window = self.sign_in()
        self.assertFalse(window.shown)
        self.later()
        keeper.cookies()
        keeper.settle()
        self.assertEqual([w.open for w in (window, *self.windows)], [False, False])

    def test_google_can_sign_in_again_by_itself(self):
        self.sign_in()
        self.later()
        self.google.youtube = False
        self.assertTrue(self.google.accepts(keeper.cookies()))
        self.assertTrue(session.signed_in(YOUTUBE))

    def test_a_sign_in_google_has_ended_is_forgotten(self):
        folder, _ = self.sign_in()
        self.later()
        self.google.youtube = self.google.google = False
        with session.cookie_args(self.dir, YOUTUBE) as args:
            self.assertEqual(args, [])
        self.assertFalse(session.signed_in(YOUTUBE))
        keeper.settle()
        self.assertFalse(folder.exists())
        self.assertIn("ended", json.loads((self.dir / "youtube" / "sign-in.json").read_text()))

    def test_being_offline_never_signs_out(self):
        folder, _ = self.sign_in()
        self.later()
        self.reachable = False
        self.assertIn("LOGIN_INFO", keeper.cookies())
        self.assertTrue(session.signed_in(YOUTUBE))
        self.assertEqual(self.google.visits, 1, "nothing was reached")
        self.later()
        self.google.youtube = False  # and the internet goes just as YouTube drops the sign-in
        keeper.cookies()
        self.assertTrue(session.signed_in(YOUTUBE))
        self.assertTrue(folder.is_dir())

    def test_a_browser_that_fails_never_signs_out(self):
        folder, _ = self.sign_in()
        self.later()
        with mock.patch.object(keeper, "_login", return_value=(None, False)):
            keeper.cookies()
        with mock.patch.object(keeper, "_open", side_effect=RuntimeError):
            keeper.cookies()
        self.assertTrue(session.signed_in(YOUTUBE))
        self.assertTrue(folder.is_dir())

    def test_signing_out_deletes_the_browser(self):
        folder, _ = self.sign_in()
        session.clear(YOUTUBE)
        self.assertFalse(session.signed_in(YOUTUBE))
        self.assertIsNone(keeper.cookies())
        keeper.settle()
        self.assertFalse(folder.exists())

    def test_signing_out_during_a_visit(self):
        folder, _ = self.sign_in()
        self.later()

        def meanwhile(window):
            session.clear(YOUTUBE)
            return Window.login(window)
        with mock.patch.object(keeper, "_login", meanwhile):
            self.assertIsNone(keeper.cookies())
        keeper.settle()
        self.assertFalse(session.signed_in(YOUTUBE))
        self.assertFalse(folder.exists())

    def test_signing_out_while_youtube_is_slow(self):
        """The visit is over at once, so signing in again doesn't have to wait for it."""
        self.sign_in()
        self.later()
        self.reachable = False
        with mock.patch.object(keeper, "PATIENCE", 20):
            visit = threading.Thread(target=keeper.cookies, daemon=True)
            visit.start()
            while len(self.windows) < 1:
                time.sleep(0.01)
            session.clear(YOUTUBE)
            visit.join(2)
            self.assertFalse(visit.is_alive())

    def test_signing_out_just_as_a_visit_ends(self):
        """What the visit learnt must not bring the sign-in back."""
        self.sign_in()
        self.later()
        real = keeper._read

        def meanwhile():
            note = real()
            if note.get("folder") and not signed_out:
                signed_out.append(threading.Thread(target=session.clear, args=(YOUTUBE,)))
                signed_out[0].start()
                signed_out[0].join(0.2)
            return note
        for moment in range(1, 8):  # at every look at the note
            signed_out = []
            skip = iter(range(moment))

            def look():
                return real() if next(skip, None) is not None else meanwhile()
            with mock.patch.object(keeper, "_read", look):
                keeper.cookies()
                keeper.settle()
                if signed_out:
                    signed_out[0].join()
            keeper.settle()
            self.assertEqual(session.signed_in(YOUTUBE), not signed_out, moment)
            self.assertEqual(bool(keeper._read().get("folder")), not signed_out, moment)
            self.assertEqual(any(f.is_dir() for f in (self.dir / "youtube").iterdir()), not signed_out, moment)
            self.sign_in()
            self.later()

    def test_a_sign_in_window_that_is_closed_leaves_nothing(self):
        folder = keeper.new_folder()
        folder.mkdir(parents=True)
        keeper._tidy(tries=1)
        self.assertTrue(folder.exists(), "it's still open")
        keeper.abandon(folder)
        keeper.settle()
        self.assertFalse(folder.exists())

    def test_signing_in_again_replaces_the_old_browser(self):
        old, _ = self.sign_in()
        new, _ = self.sign_in()
        self.assertEqual((old.exists(), new.exists(), keeper.current()), (False, True, new))

    @unittest.skipIf(system.MAC, "a Mac keeps copies in the Keychain, and goes on doing so")
    def test_starting_clears_what_was_left_behind(self):
        folder, _ = self.sign_in()
        left = self.dir / "youtube" / ("b" * 32)
        left.mkdir()  # the app was closed during a sign-in
        copy = self.dir / "session-youtube.bin"
        copy.write_bytes(b"how versions before 2.2 kept it")
        keeper.start()
        self.assertEqual((folder.exists(), left.exists(), copy.exists()), (True, False, False))

    def test_only_a_folder_of_its_own_is_ever_used(self):
        self.sign_in()
        for name in ("..", "../..", "C:/", "", None, 7, "a" * 32):
            (self.dir / "youtube" / "sign-in.json").write_text(json.dumps({"folder": name}))
            keeper._note = None
            self.assertIsNone(keeper.current(), name)

    def test_nothing_saved_holds_the_sign_in(self):
        """The browser encrypts its own files. Nothing beside it may hold a readable copy."""
        self.sign_in()
        self.later()
        with session.cookie_args(self.dir, YOUTUBE) as args:
            Path(args[1]).write_text(Path(args[1]).read_text().replace("key", "changed by the downloader"))
        keeper.settle()
        for file in self.dir.rglob("*"):
            if file.is_file():
                self.assertNotRegex(file.read_text(), "key|LOGIN_INFO|downloader")
        self.assertNotIn("downloader", keeper.cookies())

    def test_other_sites_are_kept_as_before(self):
        self.assertFalse(session.signed_in(BILIBILI))
        self.assertFalse(self.windows)


class MacTests(unittest.TestCase):
    def test_a_mac_keeps_no_browser(self):
        with mock.patch.object(system, "MAC", True), mock.patch.object(keeper, "_tidy") as tidied, mock.patch.object(keeper, "cookies") as visited:
            self.assertFalse(keeper.handles(YOUTUBE))
            keeper.start()
            keeper.stop()
        tidied.assert_not_called()
        visited.assert_not_called()


class RefusedTests(Case):
    """When YouTube refuses a copy, one new one is tried."""
    def look_up(self, accepted):
        runs = []

        def run(args, **_):
            file = Path(args[args.index("--cookies") + 1])
            runs.append(file.read_text())
            if len(runs) not in accepted:
                file.write_text("# Netscape HTTP Cookie File\n")  # YouTube took the login cookie away
            return proc.Result(0, "{}", "")
        with mock.patch.object(proc, "run_steady", run):
            downloader._run(["-J"], self.dir, YOUTUBE, signed=True)
        return runs

    def test_a_good_copy_is_used_once(self):
        self.sign_in()
        self.assertEqual(len(self.look_up({1})), 1)

    def test_a_refused_copy_is_replaced(self):
        self.sign_in()
        first, second = self.look_up({2})
        self.assertNotEqual(first, second)
        self.assertTrue(session.signed_in(YOUTUBE))

    def test_it_never_goes_on_for_ever(self):
        self.sign_in()
        self.assertEqual(len(self.look_up(())), 2)
        self.assertTrue(session.signed_in(YOUTUBE), "only YouTube's own page can say that it has ended")


REAL = """
import http.server, json, sys, threading, time
from pathlib import Path
import webview
from engine import kept_window
folder, seen = Path(sys.argv[1]), []
class Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        seen.append((self.path, self.headers.get("Cookie") or ""))
        self.send_response(200)
        if self.path == "/sign-in":
            self.send_header("Set-Cookie", "LOGIN=made-up-7391; Max-Age=90000000; Path=/; HttpOnly")
        self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(b"<title>made up</title>")
server = http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[3])), Site)
threading.Thread(target=server.serve_forever, daemon=True).start()
site = f"http://127.0.0.1:{server.server_port}"
main = webview.create_window("main", site + "/main", hidden=True)
def work():
    main.events.loaded.wait(30)
    kept = kept_window.create("kept", site + sys.argv[2], folder, keep=True, hidden=True)
    kept.events.loaded.wait(30)
    read = kept_window.cookies(kept)
    main.load_url(site + "/main-again"); time.sleep(1); main.events.loaded.wait(30)
    main.destroy()   # the kept one is the last to close
    kept.destroy()
    print(json.dumps({"read": [[c["name"], c["value"]] for c in read], "seen": seen}), flush=True)
threading.Thread(target=work, daemon=True).start()
webview.start(private_mode=True)
"""


# A page with a stranger's advert in it, which tries to take over the hidden window. Then a page that never answers.
UNKIND = """
import http.server, json, sys, threading, time
from pathlib import Path
import webview
from webview.platforms import edgechromium
from engine import kept_window
from types import SimpleNamespace
from System import Func, Object
asked, headers, advertised = [], [], threading.Event()
edgechromium.js_bridge_call = lambda window, name, *a: asked.append(name)
webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False  # as in app.py
class Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        page = {"/home": f"<script>chrome.webview.postMessage(['pywebviewMoveWindow', '[1, 1]', 'x'])</script><iframe src='{advert}/frame'></iframe>",
                "/frame": f"<script>setTimeout(() => window.open('{advert}/evil'), 100)</script>",
                "/evil": "<script>chrome.webview.postMessage(['pywebviewMoveWindow', '[1, 1]', 'x'])</script>"}.get(self.path, "")
        if self.path == "/silent":
            time.sleep(5)
        if self.path == "/frame":
            advertised.set()
        self.send_response(200); self.send_header("Set-Cookie", "GOOGLE=made-up-7391"); self.send_header("Content-Type", "text/html")
        self.end_headers(); self.wfile.write(b"<title>made up</title>" + page.encode())
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=server.serve_forever, daemon=True).start()
site, advert = f"http://127.0.0.1:{server.server_port}", f"http://localhost:{server.server_port}"
main = webview.create_window("main", html="main", hidden=True)
def work():
    main.events.loaded.wait(30)
    kept = kept_window.create("kept", site + "/home", Path(sys.argv[1]), keep=True, hidden=True)
    kept.events.request_sent += lambda request: headers.append(str(request.headers))
    kept.events.response_received += lambda response: headers.append(str(response.headers))
    kept.events.loaded.wait(30); advertised.wait(30); time.sleep(2)
    out = {"page": kept.get_current_url().replace(site, ""), "asked": asked, "visible": bool(kept.native.Visible), "reached": [kept_window.reached(kept)]}
    muted = lambda: main.native.Invoke(Func[Object](lambda: kept.native.browser.webview.CoreWebView2.IsMuted))
    out["muted"] = [muted()]
    kept.native.browser.form = SimpleNamespace(Visible=True)  # as in a sign-in window, where Google may read a captcha aloud
    kept.load_url(site + "/silent"); time.sleep(1)
    out["muted"].append(muted())
    out["reached"].append(kept_window.reached(kept))
    out["headers"] = sum("made-up-7391" in h for h in headers)
    kept.destroy(); main.destroy()
    print(json.dumps(out), flush=True)
threading.Thread(target=work, daemon=True).start()
webview.start(private_mode=True)
"""


@unittest.skipIf(system.MAC, "only Windows keeps a browser")
class RealBrowserTests(unittest.TestCase):
    def run_app(self, script, tmp, *args):
        """In a process of its own, which leaves its temporary files in this folder too."""
        out = subprocess.run([sys.executable, "-c", script, *args], cwd=ROOT, env={**os.environ, "TEMP": tmp, "TMP": tmp},
                             capture_output=True, text=True, timeout=100)
        self.assertTrue(out.stdout, out.stderr)
        return json.loads(out.stdout.splitlines()[-1])

    def test_a_stranger_in_the_page_gets_nowhere(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            got = self.run_app(UNKIND, tmp, str(Path(tmp) / "kept"))
        self.assertEqual((got["page"], got["asked"], got["visible"]), ("/home", [], False), "it stayed what and where it was")
        self.assertEqual(got["muted"], [True, False], "only a page that's out of sight is silent")
        self.assertEqual(got["headers"], 0, "Google's cookies stay inside the browser")
        self.assertEqual(got["reached"], [True, False], "a page that doesn't answer hasn't been reached")

    def test_windows_made_at_the_same_moment_keep_apart(self):
        """One of them could otherwise open in the browser that is signed in to Google."""
        from webview.platforms import winforms
        from engine import kept_window
        used, before, together = {}, winforms.cache_dir, threading.Barrier(2)

        def make(title, page, **how):  # pywebview looks for the folder a moment later, on another thread
            with contextlib.suppress(threading.BrokenBarrierError):
                together.wait(0.5)
            time.sleep(0.05)
            used[title] = winforms.cache_dir
        with mock.patch.object(kept_window.webview, "create_window", make):
            both = [threading.Thread(target=kept_window.create, args=(name, "about:blank", name, name == "youtube")) for name in ("youtube", "bilibili")]
            for thread in both:
                thread.start()
            for thread in both:
                thread.join()
        self.assertEqual((used, winforms.cache_dir), ({"youtube": "youtube", "bilibili": "bilibili"}, before))

    def test_a_kept_browser_remembers_and_the_apps_own_window_does_not(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            folder, ran = Path(tmp) / "kept", []
            with socket.socket() as free:
                free.bind(("127.0.0.1", 0))
                port = str(free.getsockname()[1])
            for page in ("/sign-in", "/later"):
                ran.append(self.run_app(REAL, tmp, str(folder), page, port))
            self.assertEqual(ran[1]["read"], [["LOGIN", "made-up-7391"]])
            seen = dict(map(tuple, ran[1]["seen"]))
            self.assertEqual((seen["/later"], seen["/main"], seen["/main-again"]), ("LOGIN=made-up-7391", "", ""))
            self.assertTrue(any(folder.rglob("Cookies")))
            for file in folder.rglob("*"):
                if file.is_file():
                    data = file.read_bytes()
                    self.assertFalse(b"made-up-7391" in data or "made-up-7391".encode("utf-16-le") in data, file)


if __name__ == "__main__":
    unittest.main()
