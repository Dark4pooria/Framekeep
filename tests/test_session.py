import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from engine import keeper, paths, session, signin, system
from engine.sites import BILIBILI, YOUTUBE, Site

LOGIN = {"name": "LOGIN_INFO", "value": "s3cret", "domain": ".youtube.com", "path": "/", "secure": True,
         "httponly": True, "expires": 2000000000}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        # A copy is how a Mac keeps every sign-in, and Windows all but YouTube's, which test_keeper.py is about.
        for p in (mock.patch.object(paths, "DATA_DIR", self.dir), mock.patch.object(keeper, "handles", lambda site: False)):
            p.start()
            self.addCleanup(p.stop)
        if system.MAC:  # never touch the real app's sign-ins
            from engine import mac
            p = mock.patch.object(mac, "KEYCHAIN", "Framekeep tests")
            p.start()
            self.addCleanup(p.stop)
            for site in (YOUTUBE, BILIBILI, Site("example.com", "example.com")):
                self.addCleanup(session.clear, site)


class SessionTests(Case):
    def test_only_youtube_cookies_are_kept(self):
        text = session.to_netscape([LOGIN, {**LOGIN, "domain": ".google.com"}, {**LOGIN, "domain": "notyoutube.com"},
                                    {**LOGIN, "value": "a\nb"}], YOUTUBE)
        self.assertEqual(text.splitlines()[1:],
                         ["#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t2000000000\tLOGIN_INFO\ts3cret"])

    def test_no_cookie_is_ever_sent_over_plain_http(self):
        text = session.to_netscape([{**LOGIN, "name": "SID", "secure": False}], YOUTUBE)
        self.assertEqual(text.splitlines()[1].split("\t")[3], "TRUE")

    @unittest.skipIf(system.MAC, "a Mac keeps them in the Keychain")
    def test_signing_out_leaves_no_half_saved_copy(self):
        session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
        with (self.dir / "session-youtube.bin").open("rb"), self.assertRaises(OSError):  # another program is reading it
            session.save(session.to_netscape([{**LOGIN, "value": "newer"}], YOUTUBE), YOUTUBE)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["session-youtube.bin"])
        (self.dir / "session-youtube.new").write_bytes(b"left by a power cut")
        session.clear(YOUTUBE)
        self.assertEqual(list(self.dir.iterdir()), [])

    @unittest.skipIf(system.MAC, "a Mac keeps them in the Keychain")
    def test_a_damaged_sign_in_is_forgotten(self):
        session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
        (self.dir / "session-youtube.bin").write_bytes(b"")
        with session.cookie_args(self.dir, YOUTUBE) as args:
            self.assertEqual(args, [])
        self.assertFalse(session.signed_in(YOUTUBE))

    def test_the_sign_in_is_never_kept_in_a_readable_file(self):
        session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
        self.assertEqual([p.name for p in self.dir.iterdir()], [] if system.MAC else ["session-youtube.bin"])
        for file in self.dir.iterdir():
            self.assertNotIn(b"s3cret", file.read_bytes())
        self.assertIn("s3cret", session.load(YOUTUBE))

    def test_signing_out_forgets_it(self):
        session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
        self.assertTrue(session.signed_in(YOUTUBE))
        session.clear(YOUTUBE)
        session.clear(YOUTUBE)  # nothing left to forget
        self.assertFalse(session.signed_in(YOUTUBE))
        self.assertIsNone(session.load(YOUTUBE))

    def test_plain_file_is_deleted_even_after_an_error(self):
        session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
        with self.assertRaises(RuntimeError), session.cookie_args(self.dir, YOUTUBE) as args:
            self.assertTrue(Path(args[1]).exists())
            raise RuntimeError
        self.assertEqual(list(self.dir.glob("*.txt")), [])

    def use(self, leaves, meanwhile=lambda: None):
        """One run of yt-dlp, which `leaves` this in its file. An empty one was cut short."""
        with session.cookie_args(self.dir, YOUTUBE) as args:
            meanwhile()
            Path(args[1]).write_text(session.to_netscape(leaves, YOUTUBE) if leaves is not None else "", encoding="utf-8")

    def test_renewed_cookies_are_kept(self):
        session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
        self.use([{**LOGIN, "value": "newer"}])
        self.assertIn("newer", session.load(YOUTUBE))
        self.use(None)
        self.assertIn("newer", session.load(YOUTUBE))

    def test_a_sign_in_the_site_has_dropped_is_forgotten(self):
        session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
        self.use([{**LOGIN, "name": "PREF"}])  # the site took the login cookie away
        self.assertFalse(session.signed_in(YOUTUBE))

    def test_an_older_run_leaves_a_newer_sign_in_alone(self):
        again = session.to_netscape([{**LOGIN, "value": "again"}], YOUTUBE)
        for leaves in ([{**LOGIN, "value": "renewed"}], [{**LOGIN, "name": "PREF"}]):
            session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
            self.use(leaves, meanwhile=lambda: session.save(again, YOUTUBE))
            self.assertEqual(session.load(YOUTUBE), again)
        self.use([{**LOGIN, "value": "renewed"}], meanwhile=lambda: session.clear(YOUTUBE))
        self.assertFalse(session.signed_in(YOUTUBE), "signed out while it ran")

    def test_each_site_has_its_own_sign_in(self):
        account = {**LOGIN, "name": "SESSDATA", "value": "bili", "domain": ".bilibili.tv"}
        session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
        self.assertFalse(session.signed_in(BILIBILI))
        session.save(session.to_netscape([LOGIN, account, {**account, "domain": ".bilibili.com"}], BILIBILI), BILIBILI)
        self.assertEqual(session.load(BILIBILI).count("\n"), 2)  # the heading and the one cookie that belongs
        with session.cookie_args(self.dir, BILIBILI) as args:
            self.assertNotIn("s3cret", Path(args[1]).read_text())
        session.clear(BILIBILI)
        self.assertTrue(session.signed_in(YOUTUBE))

    def test_other_sites_never_get_a_session(self):
        session.save("secret", other := Site("example.com", "example.com"))
        self.assertFalse(session.signed_in(other))
        with session.cookie_args(self.dir, other) as args:
            self.assertEqual(args, [])

    def test_signed_out_gives_no_arguments(self):
        with session.cookie_args(self.dir, YOUTUBE) as args:
            self.assertEqual(args, [])


class Window:
    """A sign-in window whose site replaces the key while its pages run, like YouTube: only the newest one goes on working."""
    def __init__(self, url="https://www.youtube.com/"):
        self.url, self.title, self.titled = url, "", threading.Event()
        self.key, self.closed, self.events = 1, threading.Event(), mock.MagicMock()

    def set_title(self, title):
        self.title = title
        self.titled.set()

    def get_current_url(self):
        return self.url

    def load_url(self, url):
        self.url = url

    def cookies(self):
        self.clear_cookies()
        return [{**LOGIN, "value": f"key{self.key}"}]

    def clear_cookies(self):
        self.key += self.url != YOUTUBE.quiet_page  # some time has passed

    def destroy(self):
        self.clear_cookies()
        self.closed.set()


class SignInTests(Case):
    def test_a_quiet_page_is_on_the_site_that_was_signed_in_to(self):
        self.assertEqual([urllib.parse.urlsplit(site.quiet_page).hostname for site in (YOUTUBE, BILIBILI)], [YOUTUBE.home, None])
        self.assertTrue(BILIBILI.open_login)

    def sign_in(self, site, window, until):
        with mock.patch.object(signin, "_create", return_value=window), mock.patch.object(signin, "_window", None), \
                mock.patch.object(signin, "_read_cookies", Window.cookies), mock.patch.object(signin.time, "sleep"):
            signin.open_window(site, lambda: None)
            self.assertTrue(until.wait(5))

    def test_the_key_that_is_kept_goes_on_working(self):
        window = Window()
        self.sign_in(YOUTUBE, window, window.closed)
        self.assertIn(f"key{window.key}\n", session.load(YOUTUBE))

    def test_the_window_says_which_site_is_showing(self):
        """It has no address bar, and an advert could open another site's page in it."""
        window = Window("https://www.bilibili.tv.sign-in.a-very-long-name-to-hide-behind.example/login")
        self.sign_in(BILIBILI, window, window.titled)
        self.assertRegex(window.title, r"^….*hide-behind\.example - Sign in to BiliBili$")
        self.assertFalse(session.signed_in(BILIBILI))


if __name__ == "__main__":
    unittest.main()
