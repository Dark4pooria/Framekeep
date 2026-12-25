"""The whole queue with the real tools, against a local stand-in for YouTube."""
import functools
import http.server
import json
import re
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from engine import downloader, editing, encoder, jobs, paths, proc, system

CUES = {"events": [{"tStartMs": 0, "dDurationMs": 2900, "segs": [{"utf8": "Hello"}]}]}


class NameTests(unittest.TestCase):
    def test_awkward_titles(self):
        for title, expected in (('a/b: "c"? <d>|*\\e', "a b c d e"), ("...", "Video"), ("CON", "_CON"),
                                ("../../evil", ".. .. evil"), ("سلام دنیا", "سلام دنیا"), ("x" * 300, "x" * 120)):
            self.assertEqual(jobs.file_name(title, None), expected.strip(" ."), title)
        self.assertEqual(jobs.file_name("T", "English (US)"), "T [English (US)]")

    def test_the_longest_names_can_be_saved(self):
        with tempfile.TemporaryDirectory() as d:
            for letter in ("x", "س", "世", "😀"):
                part = Path(d) / f"{jobs.file_name(letter * 300, letter * 60)} - unfinished 100.mp4"
                part.touch()
                self.assertTrue(jobs.move_into_place(part, Path(d), jobs.file_name(letter * 300, letter * 60)).is_file())

    def test_a_file_that_is_already_there_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "A.mp4").write_text("old")
            (Path(d) / "part").write_text("new")
            made = jobs.move_into_place(Path(d) / "part", Path(d), "A")
            self.assertEqual((made.name, made.read_text(), (Path(d) / "A.mp4").read_text()), ("A (2).mp4", "new", "old"))
            self.assertFalse((Path(d) / "part").exists())


class EncoderTests(unittest.TestCase):
    def test_progress(self):
        self.assertEqual(encoder.parse_progress("out_time_us=5000000", 10), 0.5)
        for line in ("out_time_us=N/A", "frame=3", ""):
            self.assertIsNone(encoder.parse_progress(line, 10))

    def test_cpu_fallback_is_capped(self):
        args = encoder.build_args(["v", "a"], "o.mp4", subtitles="subs.ass", gpu=False)
        self.assertIn("libx264", args)
        self.assertEqual(args[args.index("-crf") + 3], encoder.CPU_THREADS)

    def test_reading_what_is_in_a_file(self):
        media = encoder.parse_media("""  Duration: 00:01:02.50, start: 0.000000, bitrate: 1 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(tv, bt709, progressive), 1920x1080 [SAR 1:1], 30 fps
      displaymatrix: rotation of -90.00 degrees
  Stream #0:1[0x2](und): Audio: aac (LC), 44100 Hz, stereo""")
        self.assertEqual((media.video, media.audio, media.width, media.height, media.duration, media.simple),
                         ("h264", "aac", 1080, 1920, 62.5, True))
        self.assertFalse(encoder.parse_media("  Stream #0:0: Video: h264 (High 10), yuv420p10le(tv), 64x64").simple)
        self.assertEqual((media.fps, media.matrix, media.hdr, media.mono, media.shown), (30, "bt709", False, False, (1080, 1920)))
        odd = encoder.parse_media("""  Stream #0:0: Video: h264 (High), yuv420p(progressive), 720x576 [SAR 16:15 DAR 4:3], 1916 kb/s, 29.84 fps, 29.97 tbr, 11988 tbn
  Stream #0:1: Audio: aac (LC), 44100 Hz, mono, fltp""")
        self.assertEqual((odd.fps, odd.shown, odd.matrix, odd.mono), (29.97, (768, 576), "", True))
        phone = encoder.parse_media("  Stream #0:0: Video: hevc (Main 10), yuv420p10le(tv, bt2020nc/bt2020/arib-std-b67), 1920x1080, 30.01 fps, 600 tbr, 600 tbn")
        self.assertEqual((phone.fps, phone.matrix, phone.hdr, phone.simple), (30.01, "bt2020nc", True, False))
        self.assertEqual(encoder.parse_media("  Stream #0:1: Video: mjpeg, yuvj420p, 500x500 (attached pic)").video, "")


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        web = cls.root / "web"
        web.mkdir()
        make = [paths.FFMPEG, "-loglevel", "error", "-f", "lavfi"]
        subprocess.run([*make, "-i", "color=gray:s=640x360:r=30:d=3", "-c:v", "libx264", web / "v.mp4"], check=True)
        subprocess.run([*make, "-i", "sine=d=3", "-c:a", "aac", web / "a.m4a"], check=True)
        subprocess.run([*make, "-i", "color=gray:s=321x181:r=30:d=1", "-c:v", "libvpx-vp9", "-pix_fmt", "yuv444p", web / "odd.webm"], check=True)
        (web / "trick.mp4").write_text(f"ffconcat version 1.0\nfile '{(web / 'v.mp4').as_posix()}'\n")
        (web / "subs.srt").write_text("1\n00:00:00,000 --> 00:00:02,900\n<i>Hello</i>\n", encoding="utf-8")
        (web / "subs").write_text(json.dumps(CUES))
        cls.requested = []

        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                cls.requested.append(self.path)

            def do_GET(self):
                """Like YouTube, send a piece of a file when the address asks for one, and refuse when told to."""
                asked = re.search(r"/(\w+\.\w+)\?.*range=(\d+)-(\d+)", self.path)
                if "refuse" in self.path and cls.refusals:
                    cls.refusals.pop()
                    return self.send_error(403)
                if not asked:
                    return super().do_GET()
                data = (web / asked[1]).read_bytes()[int(asked[2]):int(asked[3]) + 1]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        cls.refusals, quiet = [], Quiet
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(quiet, directory=web))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        base = f"http://127.0.0.1:{cls.server.server_port}"
        fmt = {"protocol": "http", "http_headers": {}}
        cls.info = {"id": "dQw4w9WgXcQ", "title": "t", "duration": 3, "extractor": "youtube", "extractor_key": "Youtube",
                    "webpage_url": base, "subtitles": {"en": [{"ext": "json3", "url": base + "/subs", "name": "English"}]},
                    "automatic_captions": {"xx": [{"ext": "json3", "url": base + "/gone", "name": "Gone"}]},
                    "formats": [
                        {"format_id": "140", "url": base + "/a.m4a", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", **fmt},
                        {"format_id": "134", "url": base + "/v.mp4", "ext": "mp4", "vcodec": "avc1.4d", "acodec": "none",
                         "width": 640, "height": 360, "fps": 30, **fmt}]}

    def setUp(self):
        self.out = Path(tempfile.mkdtemp(dir=self.root))
        for target, name, value in ((paths, "JOBS_DIR", self.out / "jobs"), (paths, "DATA_DIR", self.out / "data")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.queue = jobs.Queue()

    def job(self, track="en", **extra):
        kind = {"en": "uploaded", "xx": "auto"}.get(track)
        return self.queue.add(**{
            "video_id": "0|https://www.youtube.com/watch?v=dQw4w9WgXcQ", "item": 0, "sound_only": False,
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "title": "A: test?", "quality": 1080, "size": "large", "position": "bottom",
            "track": {"key": track, "kind": kind, "name": "English"} if track else None, "folder": self.out / "videos",
            "info": self.info, "info_time": time.time(), **extra})

    def finish(self, job):
        deadline = time.time() + 60
        while job.state in jobs.ACTIVE and time.time() < deadline:
            time.sleep(0.05)
        return job.state

    def brightest(self, path):
        raw = subprocess.run([paths.FFMPEG, "-loglevel", "error", "-ss", "1", "-i", path, "-frames:v", "1", "-f",
                              "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
        return max(raw[:len(raw) // 2]), max(raw[len(raw) // 2:])

    def test_subtitles_are_burned_into_the_bottom(self):
        job = self.job()
        self.assertEqual(self.finish(job), "done", job.error)
        self.assertEqual(job.output.name, "A test [English].mp4")
        top, bottom = self.brightest(job.output)
        self.assertLess(top, 150)
        self.assertGreater(bottom, 220)
        self.assertEqual([p.name for p in (self.out / "videos").iterdir()], ["A test [English].mp4"])
        self.assertFalse(job.work.exists())

    def test_the_list_is_told_every_step(self):
        job, seen = self.job(), []
        while job.state in jobs.ACTIVE:
            seen.append(job.view())
            time.sleep(0.005)
        done = job.view()
        self.assertEqual(done["state"], "done", job.error)
        self.assertEqual((done["length"], done["size"], done["left"]), (3, job.output.stat().st_size, None))
        self.assertEqual((done["folder"], done["link"]), (str(job.folder), job.url))
        self.assertEqual([(p["kind"], p["part"], p["got"]) for p in done["parts"]],
                         [(kind, 1, (self.root / "web" / name).stat().st_size) for kind, name in (("video", "v.mp4"), ("sound", "a.m4a"))])
        self.assertEqual({v["parts"][0]["kind"] for v in seen if v["parts"]}, {"video"})
        json.dumps(seen)  # all of it has to reach the page

    def test_the_time_left_follows_from_the_speed_or_from_the_time_so_far(self):
        with mock.patch.object(self.queue._download, "put"):  # it only stands in line
            job = self.job()
        self.assertIsNone(job.view()["left"])
        job.state, job.progress, job.speed = "downloading", 0.25, 1000
        job.parts = [{"kind": "video", "part": 0.25, "got": 3000, "size": 12000}]
        self.assertEqual(job.view()["left"], 9)
        job.speed = None
        self.assertIsNone(job.view()["left"])
        job.state, job.progress, job.began = "burning", 0.5, time.monotonic() - 10
        self.assertAlmostEqual(job.view()["left"], 10, delta=0.5)
        job.began = time.monotonic()  # too early to tell
        self.assertIsNone(job.view()["left"])

    def test_the_time_left_copes_with_a_speed_that_is_cleared_meanwhile(self):
        speeds = iter([1000, None, None])

        class Downloading:
            state, progress, parts = "downloading", 0.5, [{"got": 3000}]
            speed = property(lambda self: next(speeds))
        self.assertEqual(jobs.time_left(Downloading()), 3)

    def test_the_processor_starts_counting_afresh_when_the_card_gives_up_halfway(self):
        film = SimpleNamespace(video="vp9", audio="aac", simple=False, width=640, height=360, duration=3)
        with mock.patch.object(self.queue._download, "put"):  # it only stands in line
            video = self.job(track=None)
        video.files, video.formats = [self.root / "web" / "v.mp4"], [{"vbr": 500}]
        edit = jobs.EditJob(id=99, title="Any", clips=[], quality=0, folder=self.out / "videos")
        for job, tool, name, make in ((video, encoder, "encode", lambda: self.queue._make_video(video, film, film, self.out / "part.mp4")),
                                      (edit, editing, "make", lambda: self.queue._make_edit(edit))):
            tries = []

            def fail_halfway(*a, **kw):
                tries.append((job.progress, time.monotonic() - job.began < 5))
                job.progress, job.began = 0.6, time.monotonic() - 60
                return proc.Result(1, "", "")
            with self.subTest(name), mock.patch.object(tool, name, fail_halfway), mock.patch.object(encoder, "gpu_available", lambda: True), \
                    mock.patch.object(editing, "picture_untouched", lambda *a: False):
                self.assertRaises(downloader.DownloadError, make)
                self.assertEqual(tries, [(0, True), (0, True)])

    def test_same_video_twice_keeps_both(self):
        first, second = self.job(), self.job()
        self.finish(first), self.finish(second)
        self.assertEqual(second.output.name, "A test [English] (2).mp4")

    def test_without_subtitles_the_video_is_copied_not_encoded(self):
        job = self.job(track=None)
        self.assertEqual(self.finish(job), "done", job.error)
        self.assertIsNone(job.used_gpu)

    def test_falls_back_to_the_cpu_when_the_card_fails(self):
        real = encoder.build_args

        def broken_card(*a, gpu, **kw):
            args = real(*a, gpu=gpu, **kw)
            return [x if x != system.GPU_ENCODER else "no_such_encoder" for x in args]

        with mock.patch.object(encoder, "build_args", broken_card):
            job = self.job()
            self.assertEqual(self.finish(job), "done", job.error)
        self.assertIs(job.used_gpu, False)

    def other_site(self, name, **fmt):
        base = self.info["webpage_url"]
        return {"url": "https://example.com/v", "info": {
            **self.info, "extractor_key": "Generic", "subtitles": {"en": [{"ext": "srt", "url": base + "/subs.srt"}]},
            "formats": [{"format_id": "a|b.c", "url": f"{base}/{name}", "ext": name.split(".")[-1], "protocol": "http", **fmt}]}, "title": "Any"}

    def test_another_site_with_srt_subtitles_and_no_details(self):
        job = self.job(**self.other_site("v.mp4"))
        self.assertEqual(self.finish(job), "done", job.error)
        self.assertEqual([part["kind"] for part in job.view()["parts"]], ["both"])
        self.assertGreater(self.brightest(job.output)[1], 220)

    def test_a_format_that_needs_converting_with_an_odd_size(self):
        job = self.job(track=None, **self.other_site("odd.webm"))
        self.assertEqual(self.finish(job), "done", job.error)
        made = encoder.inspect(job.output)
        self.assertEqual((made.video, made.width, made.height, made.simple), ("h264", 320, 180, True))

    def test_a_file_that_points_at_other_files_is_refused(self):
        job = self.job(track=None, **self.other_site("trick.mp4"))
        self.assertEqual(self.finish(job), "failed")
        self.assertIn("isn’t a video file", job.error)

    def test_sound_only_becomes_a_tagged_mp3(self):
        job = self.job(sound_only=True, track=None, info={**self.info, "uploader": "Someone"})
        self.assertEqual(self.finish(job), "done", job.error)
        self.assertEqual(job.output.name, "A test.mp3")
        made = encoder.inspect(job.output)
        self.assertEqual((made.video, made.audio), ("", "mp3"))
        self.assertEqual([part["kind"] for part in job.view()["parts"]], ["sound"])
        self.assertIn(b"Someone", job.output.read_bytes()[:500].replace(b"\0", b""))

    def in_pieces(self, query="x=1", wrong_by=0):
        """The same video as YouTube's own server would offer it: in pieces, with its size."""
        web = self.root / "web"
        formats = [{**f, "protocol": "https", "url": f"{f['url']}?{query}", "filesize": (web / f["url"].split("/")[-1]).stat().st_size + wrong_by}
                   for f in self.info["formats"]]
        for name, value in (("PIECE", 2000), ("_YOUTUBE_FILES", "127.0.0.1")):
            p = mock.patch.object(downloader, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.requested.clear()
        return {**self.info, "formats": formats}

    def test_a_video_in_pieces_is_put_back_together(self):
        seen, real = [], downloader.Meter

        def watched(formats, show):
            return real(formats, lambda part, *rest: (seen.append(part), show(part, *rest)))

        with mock.patch.object(downloader, "Meter", watched):
            job = self.job(track=None, info=self.in_pieces())
            self.assertEqual(self.finish(job), "done", job.error)
        self.assertGreater(sum("range=" in path for path in self.requested), 4)
        self.assertEqual(encoder.inspect(job.output).duration, 3)
        self.assertEqual((seen, seen[-1]), (sorted(seen), 1))

    def test_a_refusal_is_answered_with_new_links(self):
        info = self.in_pieces("refuse=1")
        self.refusals.extend([1] * 5000)
        with mock.patch.object(downloader, "probe", side_effect=lambda *a: (self.refusals.clear(), info)[1]) as probe:
            job = self.job(track=None, info=info)
            self.assertEqual(self.finish(job), "done", job.error)
        self.assertEqual(probe.call_count, 1)

    def test_a_refusal_that_stays_is_told(self):
        info = self.in_pieces("refuse=1")
        self.refusals.extend([1] * 5000)
        self.addCleanup(self.refusals.clear)
        with mock.patch.object(downloader, "probe", return_value=info) as probe:
            job = self.job(track=None, info=info)
            self.assertEqual(self.finish(job), "failed")
        self.assertIn("refused", job.error)
        self.assertEqual(probe.call_count, jobs.YOUTUBE_TRIES - 1)
        self.assertFalse(any("v.mp4" in path for path in self.requested), "the small file goes first, so little is wasted")

    def test_a_file_of_the_wrong_size_is_fetched_again_whole(self):
        info = self.in_pieces(wrong_by=50)
        with mock.patch.object(downloader, "probe", return_value=info):
            job = self.job(track=None, info=info)
            self.assertEqual(self.finish(job), "done", job.error)
        self.assertIn("/v.mp4?x=1", self.requested)

    def test_missing_subtitles_fail_before_the_video_is_downloaded(self):
        self.requested.clear()
        job = self.job(track="xx")
        self.assertEqual(self.finish(job), "failed")
        self.assertIn("/gone", self.requested)
        self.assertNotIn("/v.mp4", self.requested)
        self.assertFalse(job.work.exists())

    def test_starting_wipes_files_left_by_a_crash(self):
        left = paths.JOBS_DIR / "lookup-x" / "c1.txt"
        left.parent.mkdir(parents=True)
        left.write_text("session")
        jobs.Queue()
        self.assertFalse(left.exists())

    def test_cancel_leaves_nothing_behind(self):
        job = self.job()
        self.queue.stop(job.id)
        self.assertEqual(self.finish(job), "cancelled")
        time.sleep(0.5)
        self.assertEqual([p for p in self.out.rglob("*") if p.is_file()], [])
        elsewhere = self.out / "elsewhere"  # the folder chosen by then
        job.used_gpu = True  # as if it had been stopped later on
        with mock.patch.object(self.queue._download, "put"):
            self.queue.retry(job.id, elsewhere)
        self.assertEqual((job.state, job.view()["gpu"]), ("waiting", None))
        self.queue._download.put(job)
        self.assertEqual(self.finish(job), "done", job.error)
        self.assertEqual(job.output.parent, elsewhere)


if __name__ == "__main__":
    unittest.main()
