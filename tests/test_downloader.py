import ctypes
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import downloader, paths, session, system
from engine.downloader import explain, list_qualities, list_tracks, pick_formats, probe
from engine.sites import BILIBILI, YOUTUBE, DownloadError, Site, parse_link, site_of

ID = "dQw4w9WgXcQ"


def cap(name, lang, tlang=None, asr=False):
    url = f"https://www.youtube.com/api/timedtext?v=x&lang={lang}" + ("&kind=asr" if asr else "")
    return [{"ext": "json3", "name": name, "url": url + (f"&tlang={tlang}" if tlang else "")}]


def video(fid, w, h, codec="vp9", fps=30, **extra):
    return {"format_id": fid, "width": w, "height": h, "vcodec": codec, "acodec": "none", "fps": fps, **extra}


class LinkTests(unittest.TestCase):
    def test_every_youtube_shape(self):
        for link in (f"https://www.youtube.com/watch?v={ID}", f"https://youtu.be/{ID}?si=abc&t=30", f"youtu.be/{ID}",
                     f"https://www.youtube.com/watch?v={ID}&list=PL123&index=4", f"https://youtube.com/shorts/{ID}?x=1",
                     f"https://m.youtube.com/watch?app=desktop&v={ID}", f"https://www.youtube.com/live/{ID}",
                     f"https://music.youtube.com/watch?v={ID}", f"  https://www.youtube.com/embed/{ID}  ",
                     f"Look at this: https://youtu.be/{ID} so good"):
            self.assertEqual(parse_link(link), f"https://www.youtube.com/watch?v={ID}", link)
            self.assertIs(site_of(parse_link(link)), YOUTUBE)

    def test_no_youtube_address_is_opened_as_it_was_pasted(self):
        """They are looked up with the sign-in, which must never travel over plain http."""
        for link, expected in ((f"http://gaming.youtube.com/watch?v={ID}", f"watch?v={ID}"), (f"http://www.youtu.be/{ID}", f"watch?v={ID}"),
                               ("http://uk.youtube.com/user/example", "user/example/videos")):
            self.assertEqual(parse_link(link), "https://www.youtube.com/" + expected)
        for link in ("http://studio.youtube.com/x", "http://a.youtu.be/x", "http://x.youtube-nocookie.com/x"):
            with self.assertRaises(DownloadError, msg=link):
                parse_link(link)
        self.assertFalse(site_of(parse_link(f"https://evil-youtu.be/{ID}")).signin_page)

    def test_youtube_lists(self):
        for link, expected in (("https://www.youtube.com/playlist?list=PL1&si=x", "playlist?list=PL1"),
                               ("https://www.youtube.com/@TED", "@TED/videos"), ("youtube.com/@TED/shorts", "@TED/shorts"),
                               ("https://www.youtube.com/channel/UC123/about", "channel/UC123/videos")):
            self.assertEqual(parse_link(link), "https://www.youtube.com/" + expected)

    def test_bilibili_links(self):
        for link, expected in (("https://www.bilibili.tv/en/video/4787511167292928?bstar_from=x", "video/4787511167292928"),
                               ("bilibili.tv/video/204", "video/204"), ("https://m.bilibili.tv/th/video/204/", "video/204"),
                               ("https://www.bilibili.tv/en/play/2117053/13436346?a=b", "play/2117053/13436346"),
                               ("https://www.bilibili.tv/id/play/2117053", "play/2117053"),
                               ("https://www.bilibili.tv/en/media/2117053", "play/2117053")):
            self.assertEqual(parse_link(link), "https://www.bilibili.tv/en/" + expected, link)
            self.assertIs(site_of(parse_link(link)), BILIBILI)

    def test_other_sites(self):
        for link, expected, name in (
                ("vimeo.com/76979871", "https://vimeo.com/76979871", "Vimeo"),
                ("https://www.ted.com/talks/a?language=en#x", "https://www.ted.com/talks/a?language=en#x", "TED"),
                ("https://someone.bandcamp.com/track/b", "https://someone.bandcamp.com/track/b", "Bandcamp"),
                ("https://videos.example.org/watch/é", "https://videos.example.org/watch/%C3%A9", "videos.example.org"),
                ("https://www.bilibili.com/video/BV1xx411c7mD", "https://www.bilibili.com/video/BV1xx411c7mD", "BiliBili (China)")):
            self.assertEqual(parse_link(link), expected)
            self.assertEqual(site_of(expected).name, name)
            self.assertFalse(site_of(expected).signin_page)

    def test_a_lookalike_is_never_treated_as_a_site_with_an_account(self):
        for link in (f"https://youtube.com.evil.com/watch?v={ID}", "https://evil.com/bilibili.tv/en/video/1",
                     "https://bilibili.tv.evil.com/en/video/1", "https://notyoutube.com/x"):
            self.assertFalse(site_of(parse_link(link)).signin_page, link)

    def test_nothing_on_this_pc_or_network_can_be_reached(self):
        for link in ("http://127.0.0.1/a.mp4", "http://localhost:8080/", "http://192.168.1.1/", "http://[::1]/", "http://10.1/",
                     "http://0x7f.0x1/", "http://2130706433/", "http://nas.local/v.mp4", "http://router/", "file:///C:/Windows/win.ini",
                     "javascript:alert(1)", "https://user@127.0.0.1/", "ftp://example.com/a.mp4", "\\\\server\\share"):
            with self.assertRaises(DownloadError, msg=link):
                parse_link(link)

    def test_links_are_stripped_to_plain_addresses(self):
        self.assertEqual(parse_link("https://me:pw@example.com:8443/v"), "https://example.com:8443/v")
        self.assertEqual(parse_link("https://example.com/v#__youtubedl_smuggle=%7B%22x%22%3A1%7D"), "https://example.com/v")
        self.assertTrue(parse_link("https://example.com/--exec=calc").startswith("https://"))

    def test_rejected_links(self):
        for link in ("", "hello", "hello there", "--exec=calc", "https://www.youtube.com/watch?v=short", "https://www.youtube.com/",
                     f"https://www.youtube.com/watch?v={ID}--exec", "http://[bad", "https://www.bilibili.tv/en/space/123",
                     "https://www.bilibili.tv/en/video/12a", "https://www.bilibili.tv/en/play/1/--exec",
                     "https://open.spotify.com/track/1"):
            with self.assertRaises(DownloadError, msg=link) as caught:
                parse_link(link)
            self.assertEqual(caught.exception.code, "link")


class TrackTests(unittest.TestCase):
    def test_grouping_and_best_translation(self):
        tracks = list_tracks({
            "extractor_key": "Youtube", "language": "en",
            "subtitles": {"en": cap("English", "en"), "de": cap("German", "de"), "live_chat": [{"ext": "json"}]},
            "automatic_captions": {
                "en-orig": cap("English (Original)", "en", asr=True), "en": cap("English", "en", asr=True),
                "fa": cap("Persian", "en", "fa", asr=True), "fa-de": cap("Persian from German", "de", "fa"),
                "fa-en": cap("Persian from English", "en", "fa"), "de-en": cap("German from English", "en", "de"),
            }})
        self.assertEqual([(t["key"], t["kind"], t["name"]) for t in tracks], [
            ("en", "uploaded", "English"), ("de", "uploaded", "German"), ("en-orig", "auto", "English"),
            ("fa-en", "translated", "Persian")])

    def test_video_without_subtitles(self):
        self.assertEqual(list_tracks({"subtitles": {}, "automatic_captions": {}}), [])

    def test_other_sites_give_bare_codes(self):
        tracks = list_tracks({"extractor_key": "Vimeo", "subtitles": {
            "fr": [{"ext": "vtt"}], "eng": [{"ext": "srt"}], "en-x-autogen": [{"ext": "vtt"}], "live_chat": [{"ext": "json"}],
            "comments": [{"ext": "json"}], "odd": [{"ext": "json"}]}, "automatic_captions": {"de": [{"ext": "vtt"}]}})
        self.assertEqual([(t["key"], t["kind"], t["name"]) for t in tracks], [
            ("eng", "uploaded", "English"), ("en-x-autogen", "auto", "English"), ("fr", "uploaded", "French"), ("de", "auto", "German")])


class FormatTests(unittest.TestCase):
    info = {"formats": [
        {"format_id": "sb", "vcodec": "none", "acodec": "none"},
        {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2"},
        {"format_id": "251", "vcodec": "none", "acodec": "opus"},
        video("136", 1280, 536, "avc1.4d"), video("137", 1920, 804, "avc1.64"), video("248", 1920, 804),
        video("313", 3840, 1608), video("337", 3840, 1608, dynamic_range="HDR10"), video("571", 7680, 3216)]}

    def ids(self, *args, **kw):
        return [f["format_id"] for f in pick_formats(self.info, *args, **kw)]

    def test_qualities_use_youtube_names_and_stop_at_4k(self):
        self.assertEqual(list_qualities(self.info), [2160, 1080, 720])

    def test_vertical_video(self):
        self.assertEqual(list_qualities({"formats": [video("x", 1080, 1920)]}), [1080])

    def test_burning_takes_the_best_picture_and_skips_hdr(self):
        self.assertEqual(self.ids(1080, burning=True), ["248", "140"])
        self.assertEqual(self.ids(2160, burning=True), ["313", "140"])

    def test_without_subtitles_prefers_h264_so_nothing_is_encoded(self):
        self.assertEqual(self.ids(1080, burning=False), ["137", "140"])

    def test_quality_below_the_lowest_available(self):
        self.assertEqual(self.ids(144, burning=True), ["136", "140"])

    def test_sites_that_say_little(self):
        bare = {"formats": [{"format_id": "0", "ext": "mp4", "url": "u"}]}
        self.assertEqual((list_qualities(bare), pick_formats(bare, 1080, False)), ([0], bare["formats"]))
        self.assertTrue(downloader.has_sound(bare))
        named = {"formats": [{"format_id": "sd", "ext": "mp4"}, {"format_id": "hls-540p", "ext": "mp4"}, {"format_id": "b", "height": 1080}]}
        self.assertEqual(list_qualities(named), [1080, 540])

    def test_odd_sizes_keep_their_own_name(self):
        self.assertEqual(list_qualities({"formats": [video("a", 640, 640), video("b", 576, 1024), video("c", 480, 368)]}), [640, 576, 360])

    def test_sound_only(self):
        song = {"formats": [{"format_id": "mp3", "ext": "mp3", "acodec": "mp3"}, {"format_id": "pic", "ext": "jpg", "vcodec": "none", "acodec": "none"}]}
        self.assertEqual((list_qualities(song), downloader.pick_sound(song)[0]["format_id"]), ([], "mp3"))
        self.assertEqual(downloader.pick_sound(self.info)[0]["format_id"], "251")
        joined = {"formats": [{"format_id": str(h), "height": h, "ext": "mp4"} for h in (240, 480, 1080)]}
        self.assertEqual(downloader.pick_sound(joined)[0]["format_id"], "480")

    def test_copy_protected_versions_are_left_out(self):
        self.assertEqual(list_qualities({"formats": [video("a", 1920, 1080, has_drm=True), video("b", 640, 360)]}), [360])


class ListTests(unittest.TestCase):
    def look_up(self, *answers, item=0):
        replies, self.asked = iter(answers), []

        def run(args, folder, site, **kw):
            self.asked.append(args)
            return downloader.proc.Result(0, json.dumps(next(replies)), "")

        with mock.patch.object(downloader, "_run", run):
            return probe("https://example.com/post", item, Path("."))

    movie = {"title": "One", "formats": [{"format_id": "0", "ext": "mp4", "url": "u"}]}

    def test_several_videos_are_listed_not_guessed(self):
        found = self.look_up({"_type": "playlist", "title": "Post", "entries": [
            {"_type": "url", "url": "https://example.com/a#__youtubedl_smuggle=1", "title": "A", "duration": "61"},
            {"_type": "url", "url": "http://127.0.0.1/b"}, None, {**self.movie, "_type": "video"},
            {"_type": "playlist", "entries": [{"_type": "url_transparent", "url": "https://example.com/c"}]}]})
        self.assertEqual([(e["link"], e["item"], e["title"], e["duration"]) for e in found["entries"]], [
            ("https://example.com/a", 0, "A", 61), ("https://example.com/post", 2, "", 0), ("https://example.com/post", 4, "One", 0),
            ("https://example.com/c", 0, "", 0)])

    def test_a_list_of_one_is_just_that_video(self):
        self.assertEqual(self.look_up({"_type": "playlist", "entries": [self.movie]})["title"], "One")
        address = {"_type": "playlist", "entries": [{"_type": "url", "url": "https://example.com/a"}]}
        self.assertEqual(self.look_up(address, self.movie)["title"], "One")
        self.assertEqual(self.asked[1][-1], "https://example.com/a")

    def test_picking_one_from_a_list(self):
        self.assertEqual(self.look_up({"_type": "playlist", "entries": [self.movie]}, item=3)["title"], "One")
        self.assertEqual(self.asked[0][self.asked[0].index("--playlist-items") + 1], "3")

    def test_a_single_version_at_the_top(self):
        found = self.look_up({"title": "Pod", "url": "u", "ext": "mp3", "vcodec": "none", "duration": 2.5})
        self.assertEqual((found["formats"][0]["ext"], found["duration"]), ("mp3", 3))

    def test_nothing_there(self):
        for answer in (None, {"_type": "playlist", "entries": []}):
            with self.assertRaisesRegex(DownloadError, "no video at that link"):
                self.look_up(answer)


class BiliBiliTests(unittest.TestCase):
    """Answers shaped like the real ones: no duration, and bitrates a thousand times too big."""
    series = {"title": "Tales", "entries": [{"id": "7"}]}

    def look_up(self, video_id, answers):
        def run(args, folder, site, **kw):
            self.assertIs(site, BILIBILI)
            self.pages.append(args[-1].rsplit("/en/", 1)[1])
            answer = answers[self.pages[-1]]
            if isinstance(answer, Exception):
                raise answer
            return downloader.proc.Result(0, json.dumps(answer), "")

        self.pages = []
        with mock.patch.object(downloader, "_run", run):
            return probe("https://www.bilibili.tv/en/" + video_id, 0, Path("."))

    def episode(self):
        return {"title": "E1", "duration": None, "subtitles": {"en": [{"ext": "srt"}]}, "formats": [
            {"format_id": "2", "vcodec": "none", "acodec": "mp4a.40.2", "tbr": 189425, "filesize": 1143615},
            video("11", 1280, 720, "avc1.640028", None, tbr=1197372, filesize=7221353),
            video("12", 1280, 720, "hev1.1.6", None, tbr=478529, filesize=2885952)]}

    def test_episode_gets_the_series_name_and_a_duration(self):
        info = self.look_up("play/5/9", {"play/5": self.series, "play/5/9": self.episode()})
        self.assertEqual((info["title"], info["duration"], list_tracks(info)), ("Tales E1", 49, []))
        self.assertAlmostEqual(info["formats"][1]["tbr"], 1197.372)

    def test_a_series_link_means_its_first_episode(self):
        self.look_up("play/5", {"play/5": self.series, "play/5/7": self.episode()})
        self.assertEqual(self.pages, ["play/5", "play/5/7"])

    def test_episode_still_works_without_the_series_name(self):
        info = self.look_up("play/5/9", {"play/5": DownloadError("x"), "play/5/9": self.episode()})
        self.assertEqual(info["title"], "E1")

    def test_missing_series(self):
        with self.assertRaisesRegex(DownloadError, "find that series"):
            self.look_up("play/5", {"play/5": {"title": None, "entries": []}})

    def test_picks_the_format_that_needs_no_encoding(self):
        info = self.look_up("video/1", {"video/1": self.episode()})
        self.assertEqual([f["format_id"] for f in pick_formats(info, 1080, burning=False)], ["11", "2"])

    def test_errors_name_the_site(self):
        gone = "WARNING: [BiliIntl] Unable to download video formats\nERROR: 'NoneType' object is not subscriptable"
        self.assertIn("couldn’t find that video", str(explain(gone, BILIBILI)))
        offline = "WARNING: [BiliIntl] Unable: <urlopen error [Errno 11001] getaddrinfo failed>\nERROR: 'NoneType' object"
        self.assertEqual(str(explain(offline, BILIBILI)), "Couldn’t reach BiliBili. Check the link and your internet connection, then try again.")
        region = "ERROR: [BiliIntl] This video is not available from your location due to geo restriction"
        self.assertIn("your country", str(explain(region, BILIBILI)))
        account = "ERROR: [BiliIntl] 9: This video is only available for registered users. Use --cookies"
        for signed_in, text in ((False, "BiliBili wants you to sign in"), (True, "may need Premium")):
            with mock.patch.object(session, "signed_in", lambda site: signed_in):
                error = explain(account, BILIBILI)
            self.assertIn(text, str(error))
            self.assertEqual(error.code, "signin")


class PieceTests(unittest.TestCase):
    """YouTube holds each connection back, so its files are fetched over several."""
    link = "https://rr1---sn-x.googlevideo.com/videoplayback?id=1&sig=2"

    def pieces(self, **extra):
        return downloader.in_pieces({"format_id": "1", "url": self.link, "protocol": "https", "filesize": 12_000_000,
                                     "downloader_options": {"http_chunk_size": 1}, "available_at": 5, **extra})

    def test_the_pieces_make_up_the_whole_file_exactly(self):
        for size in (12_000_000, downloader.PIECE * 2, downloader.PIECE * 2 + 1):
            made = self.pieces(filesize=size)
            self.assertEqual(made["protocol"], "http_dash_segments")
            ranges = [p["url"].removeprefix(self.link + "&range=").split("-") for p in made["fragments"]]
            self.assertEqual([int(start) for start, _ in ranges], [0, *(int(end) + 1 for _, end in ranges[:-1])])
            self.assertEqual(int(ranges[-1][1]), size - 1)

    def test_a_wait_the_site_asks_for_is_kept(self):
        self.assertEqual(self.pieces()["available_at"], 5)

    def test_other_files_are_left_whole(self):
        for extra in ({"filesize": None}, {"filesize": 900}, {"protocol": "m3u8_native"}, {"url": "https://example.com/v?x=1"},
                      {"url": "https://googlevideo.com.example.com/v?x=1"}, {"url": self.link + "&range=0-5"}):
            self.assertNotIn("fragments", self.pieces(**extra), extra)


class ErrorTests(unittest.TestCase):
    def test_known_errors(self):
        for text, code in (("ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot.", "signin"),
                           ("ERROR: Unable to download video subtitles for 'fa': HTTP Error 429: Too Many Requests", "limit"),
                           ("ERROR: <urlopen error [Errno 11001] getaddrinfo failed>", "network"),
                           ("ERROR: unable to download video data: HTTP Error 403: Forbidden", "refused"),
                           ("[download] Got error: HTTP Error 403: Forbidden\nERROR: fragment 1 not found, unable to continue", "refused"),
                           ("[download] Got error: HTTP Error 403: Forbidden\nERROR: fragment 123 not found, unable to continue", "refused"),
                           ("ERROR: The requested video was not found", "error"),
                           ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", "error")):
            self.assertEqual(explain(text, YOUTUBE).code, code, text)

    def test_sites_without_a_sign_in_never_offer_one(self):
        error = explain("ERROR: [Reddit] 6rrwyj: Account authentication is required. Use --cookies", Site("reddit.com", "Reddit"))
        self.assertEqual(error.code, "error")
        self.assertIn("Reddit only shares this with people who are signed in", str(error))

    def test_unknown_error_keeps_the_detail(self):
        self.assertIn("Odd thing", str(explain(f"ERROR: [youtube] {ID}: Odd thing; please report this", YOUTUBE)))


@unittest.skipIf(system.MAC, "a Mac updates a copy instead")
class WindowsUpdateTests(unittest.TestCase):
    def update(self, protected, code):
        with mock.patch.object(system, "can_change", return_value=not protected, create=True), \
             mock.patch.object(downloader.proc, "run", return_value=mock.Mock(code=code, stdout="2026.12.12")) as run, \
             mock.patch.object(system, "run_as_administrator", return_value=code, create=True) as asked:
            try:
                return downloader.update_downloader(), asked.called
            except DownloadError as e:
                return e.code, asked.called

    def test_asks_for_permission_only_in_a_protected_folder(self):
        self.assertEqual(self.update(protected=False, code=0), ("2026.12.12", False))
        self.assertEqual(self.update(protected=True, code=0), ("2026.12.12", True))

    def test_tells_a_refusal_from_a_failure(self):
        self.assertEqual(self.update(protected=True, code=None), ("permission", True))
        self.assertEqual(self.update(protected=True, code=1), ("network", True))

    def test_an_ordinary_folder_can_be_changed(self):
        self.assertTrue(system.can_change(Path(__file__).parent))

    @unittest.skipIf(system.MAC or ctypes.windll.shell32.IsUserAnAdmin(), "an administrator can change it")
    def test_program_files_is_protected(self):
        self.assertFalse(system.can_change(Path(os.environ["ProgramFiles"])))


@unittest.skipUnless(system.MAC, "Windows updates it in place")
class MacUpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.own, self.updated = Path(tmp.name) / "yt-dlp", Path(tmp.name) / "data" / "yt-dlp"
        self.own.write_text("own")
        os.utime(self.own, (1000, 1000))
        for name, value in (("YTDLP", self.own), ("UPDATED_YTDLP", self.updated)):
            p = mock.patch.object(paths, name, value)
            p.start()
            self.addCleanup(p.stop)

    def update(self, code, writes):
        def run(args, **kw):
            if "--update-to" in args and writes:
                Path(args[0]).write_text("newer")
            return mock.Mock(code=code, stdout="2026.12.12")

        with mock.patch.object(downloader.proc, "run", run):
            return downloader.update_downloader()

    def test_the_app_itself_is_never_changed(self):
        self.update(0, writes=True)
        self.assertEqual((self.own.read_text(), paths.ytdlp().read_text()), ("own", "newer"))
        os.utime(self.own, (4e9, 4e9))  # a later Framekeep brings a newer one
        self.assertEqual(paths.ytdlp(), self.own)

    def test_a_failed_update_changes_nothing(self):
        with self.assertRaises(DownloadError):
            self.update(1, writes=True)
        self.assertEqual(paths.ytdlp(), self.own)
        self.assertEqual(list(self.updated.parent.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
