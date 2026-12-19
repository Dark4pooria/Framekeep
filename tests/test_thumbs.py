import unittest
from unittest import mock

from engine import thumbs


class ThumbTests(unittest.TestCase):
    def test_only_real_pictures(self):
        for data, kind in ((b"\xff\xd8\xff\xe0", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"RIFF\0\0\0\0WEBP", "webp"),
                           (b"\0\0\0\x20ftypavif", "avif"), (b"<svg onload=x>", ""), (b"<html>", ""), (b"", "")):
            self.assertEqual(thumbs.kind_of(data), kind, data)

    def test_never_asks_this_pc_or_network(self):
        with mock.patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("asked")):
            for address in ("http://127.0.0.1/a.jpg", "http://192.168.1.1/a.jpg", "file:///C:/a.jpg", "http://nas.local/a.jpg", ""):
                self.assertEqual(thumbs.fetch(address), "")
        self.assertIsNone(thumbs._PublicOnly().redirect_request(None, None, 302, "", {}, "http://127.0.0.1/a.jpg"))


if __name__ == "__main__":
    unittest.main()
