import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import paths, session, system
from engine.sites import BILIBILI, YOUTUBE, Site

LOGIN = {"name": "LOGIN_INFO", "value": "s3cret", "domain": ".youtube.com", "path": "/", "secure": True,
         "httponly": True, "expires": 2000000000}


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        p = mock.patch.object(paths, "DATA_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)
        if system.MAC:  # never touch the real app's sign-ins
            from engine import mac
            p = mock.patch.object(mac, "KEYCHAIN", "Framekeep tests")
            p.start()
            self.addCleanup(p.stop)
            for site in (YOUTUBE, BILIBILI, Site("example.com", "example.com")):
                self.addCleanup(session.clear, site)

    def test_only_youtube_cookies_are_kept(self):
        text = session.to_netscape([LOGIN, {**LOGIN, "domain": ".google.com"}, {**LOGIN, "domain": "notyoutube.com"},
                                    {**LOGIN, "value": "a\nb"}], YOUTUBE)
        self.assertEqual(text.splitlines()[1:],
                         ["#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t2000000000\tLOGIN_INFO\ts3cret"])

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

    def test_renewed_cookies_are_kept_and_signed_out_ones_are_not(self):
        session.save(session.to_netscape([LOGIN], YOUTUBE), YOUTUBE)
        for content, expected in ((session.to_netscape([{**LOGIN, "value": "newer"}], YOUTUBE), "newer"),
                                  ("# Netscape HTTP Cookie File\n", "newer")):
            with session.cookie_args(self.dir, YOUTUBE) as args:
                Path(args[1]).write_text(content, encoding="utf-8")
            self.assertIn(expected, session.load(YOUTUBE))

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


if __name__ == "__main__":
    unittest.main()
