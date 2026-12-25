"""The editor's engine, with real (made up) videos: what is cut, joined and turned up is measured in the result."""
import array
import json
import math
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from fractions import Fraction
from pathlib import Path
from unittest import mock

from engine import api, editing, encoder, jobs, library, media_server, paths, sites

Media, Clip = encoder.Media, editing.Clip


def media(**about):
    return Media(**{"video": "h264", "audio": "aac", "width": 640, "height": 360, "duration": 10, "simple": True, "fps": 30, **about})


class ShapeTests(unittest.TestCase):
    def test_frame_rates(self):
        for given, expected in ((29.97, Fraction(30000, 1001)), (23.98, Fraction(24000, 1001)), (59.94, Fraction(60000, 1001)), (25, 25), (30, 30),
                                (60.01, 60), (30.01, 30), (119.88, Fraction(60000, 1001)), (240, 60), (144, 60), (15, 15), (0, 30), (29.84, Fraction(2984, 100))):
            self.assertEqual(editing.steady_rate(given), expected, given)

    def test_the_video_shown_longest_decides(self):
        big, small = Path("big"), Path("small")
        clips = [Clip(small, media(width=320, height=240), 0, 4), Clip(big, media(width=1920, height=1080, fps=60), 0, 3), Clip(big, media(width=1920, height=1080, fps=60), 5, 8)]
        self.assertEqual(editing.shape_of(clips), editing.Shape(1920, 1080, Fraction(60), "bt709"))
        self.assertEqual(editing.shape_of(clips, 720), editing.Shape(1280, 720, Fraction(60)))
        self.assertEqual(editing.shape_of(clips[:1], 720), editing.Shape(320, 240, Fraction(30), "smpte170m"), "never made bigger")
        mostly_small = [clips[0], Clip(big, media(width=1920, height=1080, fps=60), 0, 1)]
        self.assertEqual(editing.shape_of(mostly_small), editing.Shape(320, 240, Fraction(30), "smpte170m"))
        self.assertEqual(editing.shape_of(mostly_small, 2160), editing.Shape(1440, 1080, Fraction(30), "bt709"), "unless another video is sharper")
        self.assertEqual(editing.shape_of([Clip(big, media(width=1080, height=1920), 0, 1)], 720), editing.Shape(720, 1280, Fraction(30)))
        nearly_wide = [Clip(small, media(width=854, height=480), 0, 4), Clip(big, media(width=3840, height=2160), 0, 1)]
        self.assertEqual([(shape.width, shape.height) for shape in (editing.shape_of(nearly_wide, q) for q in (0, 2160, 1080, 360))], [(854, 480), (3840, 2160), (1920, 1080), (640, 360)])

    def test_the_picture_is_only_kept_when_nothing_was_cut(self):
        a, about = Path("a"), media()
        whole = [Clip(a, about, 0, 4, volume=2), Clip(a, about, 4, 10)]
        self.assertTrue(editing.picture_untouched(whole, 0))
        self.assertTrue(editing.picture_untouched(whole, 360))
        for clips, quality in (([Clip(a, about, 0, 4), Clip(a, about, 5, 10)], 0), ([Clip(a, about, 1, 10)], 0), ([Clip(a, about, 0, 9)], 0), (whole[::-1], 0),
                               ([Clip(a, about, 0, 4), Clip(Path("b"), about, 4, 10)], 0), (whole, 240), ([Clip(a, media(video="vp9"), 0, 10)], 0)):
            self.assertFalse(editing.picture_untouched(clips, quality))


    def test_the_result_is_not_needlessly_big(self):
        shape = editing.Shape(640, 360, Fraction(30))
        self.assertEqual(editing.rate_limit(media(kbps=3000), shape)[1], "6000k")
        self.assertEqual(editing.rate_limit(media(kbps=3000, video="av1"), shape)[1], "9000k")
        self.assertEqual(editing.rate_limit(media(kbps=8000, width=1280, height=720), shape)[1], "4000k", "less to show, so less to keep")
        self.assertEqual(editing.rate_limit(media(kbps=100), shape)[1], "2000k")
        self.assertEqual(editing.rate_limit(media(), shape), [])


def make_videos(folder: Path):
    """Every second of a video has a brightness of its own, and the sound is a steady tone."""
    run = lambda *args: subprocess.run([paths.FFMPEG, "-loglevel", "error", "-y", *map(str, args)], check=True)
    grey = "geq=lum='16+20*floor(T)':cb=128:cr=128"
    run("-f", "lavfi", "-i", "color=black:s=320x180:r=30:d=8", "-f", "lavfi", "-i", "sine=440:r=44100:d=8", "-vf", grey, "-af", "volume=0.8,pan=stereo|c0=c0|c1=c0",
        "-c:v", "libx264", "-g", 250, "-pix_fmt", "yuv420p", "-c:a", "aac", folder / "a.mp4")
    run("-f", "lavfi", "-i", "color=white:s=180x320:r=25:d=3", "-f", "lavfi", "-i", "sine=880:r=48000:d=3", "-af", "volume=7", "-ac", 1, "-c:v", "libvpx-vp9", "-c:a", "libopus", folder / "tall ünï.webm")
    run("-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", folder / "silent.mp4")
    (folder / "fake.mp4").write_text("ffconcat version 1.0\nfile a.mp4\n")


def brightness(file, at) -> list[float]:
    """Of the left edge and of the middle."""
    raw = subprocess.run([paths.FFMPEG, "-loglevel", "error", "-ss", str(at), "-i", file, "-frames:v", "1", "-vf", "scale=16:9:flags=neighbor,format=yuv420p,extractplanes=y", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return [raw[16 * 4], raw[16 * 4 + 8]]


def sound(file) -> array.array:
    raw = subprocess.run([paths.FFMPEG, "-loglevel", "error", "-i", file, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True, check=True).stdout
    return array.array("h", raw)


def loudness(samples, start, end) -> float:
    part = samples[int(start * 8000):int(end * 8000)]
    return math.sqrt(sum(s * s for s in part) / len(part)) / 32768


def length(file) -> tuple[float, int]:
    """The picture's length in seconds, and its number of frames."""
    said = subprocess.run([paths.FFMPEG, "-hide_banner", "-i", file, "-map", "0:v", "-c", "copy", "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8").stderr
    return encoder.parse_media(said).duration, int(said.rsplit("frame=", 1)[1].split()[0])


class EditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.videos = cls.root / "videos"
        cls.videos.mkdir()
        make_videos(cls.videos)
        for name, value in (("JOBS_DIR", cls.root / "jobs"), ("DATA_DIR", cls.root / "data"), ("EDIT_FILE", cls.root / "data" / "edit.json"),
                            ("SETTINGS_FILE", cls.root / "data" / "settings.json")):
            patch = mock.patch.object(paths, name, value)
            patch.start()
            cls.addClassCleanup(patch.stop)
        cls.api = api.Api()
        api.settings.save(folder=str(cls.videos))
        opened = cls.api._open([cls.videos / name for name in ("a.mp4", "tall ünï.webm", "silent.mp4", "fake.mp4", "gone.mp4")])
        cls.problems = opened["problems"]
        cls.a, cls.tall, cls.silent = opened["opened"]

    @staticmethod
    def ok(answer):
        assert answer["ok"], answer
        return answer["data"]

    def clip(self, source, start, end, volume=1, fade_in=0, fade_out=0):
        return {"source": source["id"], "start": start, "end": end, "volume": volume, "fade_in": fade_in, "fade_out": fade_out}

    def save(self, *clips, quality=0, name="My edit"):
        job = self.ok(self.api.save_edit(list(clips), quality, name))
        deadline = time.time() + 120
        while (view := self.api._queue.jobs[job["id"]].view())["state"] in jobs.ACTIVE and time.time() < deadline:
            time.sleep(.05)
        self.assertEqual((view["state"], view["error"]), ("done", ""))
        self.view = view
        output = self.api._queue.jobs[job["id"]].output
        self.addCleanup(output.unlink)
        self.assertFalse(list(self.videos.glob("*unfinished*")))
        self.assertFalse((paths.JOBS_DIR / str(job["id"])).exists())
        return output

    def test_only_real_videos_open(self):
        self.assertEqual(len(self.problems), 2, self.problems)
        self.assertIn("fake.mp4", self.problems[0])
        self.assertIn("gone.mp4", self.problems[1])
        self.assertEqual((self.a["playable"], self.tall["playable"], self.silent["sound"]), (True, False, False))
        self.assertEqual(self.api._library.open(self.videos / "a.mp4").id, self.a["id"], "opened once")

    def test_cutting_a_piece_out(self):
        out = self.save(self.clip(self.a, 0, 2), self.clip(self.a, 5, 8))
        seconds, frames = length(out)
        self.assertEqual(frames, 150)
        self.assertAlmostEqual(seconds, 5, delta=.07)
        for at, second in ((0, 0), (1.95, 1), (2.0, 5), (2.95, 5), (3.02, 6), (4.95, 7)):
            self.assertAlmostEqual(brightness(out, at)[1], 16 + 20 * second, delta=2, msg=f"at {at}")
        self.assertFalse(self.view["gpu"] is None)

    def test_the_first_frame_of_a_cut_is_the_one_that_was_chosen(self):
        for frame in (31, 47, 59, 60, 61):
            out = self.save(self.clip(self.a, frame / 30, frame / 30 + .2))
            self.assertAlmostEqual(brightness(out, 0)[1], 16 + 20 * (frame // 30), delta=2, msg=f"frame {frame}")

    def test_joining_different_videos(self):
        out = self.save(self.clip(self.a, 0, 4), self.clip(self.tall, 1, 2), self.clip(self.silent, 0, 1), quality=0, name="a/b: joined?")
        self.assertEqual(out.name, "a b joined.mp4")
        about = encoder.inspect(out)
        self.assertEqual((about.width, about.height, about.fps, about.video, about.audio), (320, 180, 30, "h264", "aac"))
        self.assertEqual(length(out)[1], 180)
        edge, middle = brightness(out, 4.5)
        self.assertLess(edge, 20, "black beside a tall video")
        self.assertGreater(middle, 230)
        samples = sound(out)
        self.assertGreater(loudness(samples, 4.1, 4.9), .05)
        self.assertLess(loudness(samples, 5.1, 5.9), .001)

    def test_colours_survive_a_change_in_how_they_are_written_down(self):
        """The same red, once in the old way and once in the new one, has to come out as the same red."""
        rgb = lambda file, at: list(subprocess.run([paths.FFMPEG, "-loglevel", "error", "-ss", str(at), "-i", file, "-frames:v", "1", "-vf", "scale=1:1:flags=area,format=rgb24",
                                                    "-f", "rawvideo", "-"], capture_output=True, check=True).stdout)
        files = []
        for matrix, size in (("bt709", "1280x720"), ("smpte170m", "640x360")):
            files.append(self.videos / f"red {matrix}.mp4")
            subprocess.run([paths.FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=0xc03020:s={size}:r=30:d=2", "-vf",
                            f"scale=out_color_matrix={matrix}:out_range=tv,format=yuv420p,setparams=range=tv:color_primaries={matrix}:color_trc={matrix}:colorspace={matrix}",
                            "-c:v", "libx264", files[-1]], check=True)
            self.addCleanup(files[-1].unlink)
        hd, sd = self.api._open(files)["opened"]
        self.settled()  # so that nothing holds the files when they're deleted
        for clips in ((self.clip(hd, 0, 1.5), self.clip(sd, 0, 1)), (self.clip(sd, 0, 1.5), self.clip(hd, 0, 1))):
            out = self.save(*clips)
            for at in (.5, 2):
                for got, wanted in zip(rgb(out, at), (0xc0, 0x30, 0x20)):
                    self.assertAlmostEqual(got, wanted, delta=5, msg=f"{clips[0]['source'] == hd['id']} {at}")

    def test_sound_alone_leaves_the_picture_as_it_is(self):
        before = sound(self.videos / "a.mp4")
        out = self.save(self.clip(self.a, 0, 3, volume=2), self.clip(self.a, 3, 6, volume=0), self.clip(self.a, 6, 8, fade_out=2))
        self.assertIsNone(self.view["gpu"])
        stream = lambda file: subprocess.run([paths.FFMPEG, "-loglevel", "error", "-i", file, "-map", "0:v", "-c", "copy", "-f", "md5", "-"], capture_output=True).stdout
        self.assertEqual(stream(out), stream(self.videos / "a.mp4"))
        after = sound(out)
        self.assertAlmostEqual(len(after) / 8000, 8, delta=.1)
        self.assertAlmostEqual(loudness(after, .5, 2.5) / loudness(before, .5, 2.5), 2, delta=.06)
        self.assertLess(loudness(after, 3.1, 5.9), .001)
        self.assertLess(loudness(after, 7.8, 7.95), loudness(after, 6.1, 6.3) / 4)

    def test_boosting_never_crackles(self):
        out = self.save(self.clip(self.a, 1, 3, volume=4), self.clip(self.tall, 0, 2, volume=4), self.clip(self.a, 5, 6, volume=4))
        samples = sound(out)
        self.assertLess(max(samples), 32767)
        self.assertAlmostEqual(loudness(samples, .5, 1.5), .4 / math.sqrt(2), delta=.01)
        self.assertGreater(loudness(samples, 2.5, 3.5), .6)

    def test_a_tone_stays_whole_where_a_clip_was_only_split(self):
        samples = sound(self.save(self.clip(self.a, 1, 2), self.clip(self.a, 2, 3), self.clip(self.a, 3, 4.5)))
        steps = [abs(b - a) for a, b in zip(samples[2000:26000], samples[2001:26001])]
        self.assertLess(max(steps), 1.6 * max(steps[:4000]))
        for at in (1, 2):
            self.assertAlmostEqual(loudness(samples, at - .02, at + .02), loudness(samples, .4, .6), delta=.004)

    def test_smaller(self):
        about = encoder.inspect(self.save(self.clip(self.a, 1, 2), quality=90))
        self.assertEqual((about.width, about.height), (160, 90))

    def test_what_cannot_be_saved(self):
        for clips, words in (([], "nothing on the timeline"), ([self.clip(self.a, 3, 3)], "too short"), ([self.clip(self.a, 9, 12)], "too short"),
                             ([{**self.clip(self.a, 0, 1), "source": "nope"}], "isn’t open")):
            answer = self.api.save_edit(clips, 0, "x")
            self.assertFalse(answer["ok"])
            self.assertIn(words, answer["error"]["message"])

    def test_a_video_that_changed_is_not_saved(self):
        copy = self.videos / "copy.mp4"
        copy.write_bytes((self.videos / "silent.mp4").read_bytes())
        source = self.api._open([copy])["opened"][0]
        copy.unlink()
        answer = self.api.save_edit([self.clip(source, 0, 1)], 0, "x")
        self.assertIn("copy.mp4", answer["error"]["message"])

    def test_the_timeline_is_remembered(self):
        clips = [self.clip(self.a, 1, 2, volume=1.5), self.clip(self.tall, 0, 2, fade_in=1)]
        self.ok(self.api.keep_edit(clips, "Holiday"))
        again = self.ok(self.api.last_edit())
        self.assertEqual((again["clips"], again["name"], again["problems"]), (clips, "Holiday", []))
        kept = json.loads(paths.EDIT_FILE.read_text(encoding="utf-8"))
        kept["clips"][0]["path"] = str(self.videos / "moved.mp4")
        paths.EDIT_FILE.write_text(json.dumps(kept), encoding="utf-8")
        again = self.ok(self.api.last_edit())
        self.assertEqual((again["clips"], len(again["problems"])), (clips[1:], 1))
        for broken in ("", "[]", "{}", '{"name": "x", "clips": [{"path": 1}]}', "null"):
            paths.EDIT_FILE.write_text(broken)
            self.assertIsNone(self.ok(self.api.last_edit()))

    def test_recent_videos(self):
        found = self.ok(self.api.recent_videos())
        self.assertLessEqual({"a", "silent", "tall ünï"}, {item["name"] for item in found})
        about = self.ok(self.api.recent_picture(next(item["key"] for item in found if item["name"] == "a")))
        self.assertTrue(about["picture"].startswith("data:image/jpeg;base64,/9j/"))
        self.assertAlmostEqual(about["duration"], 8, delta=.1)

    def test_folder_facts(self):
        facts = self.ok(self.api.folder_facts())
        self.assertGreater(facts["free"], 0)
        self.assertGreaterEqual(facts["videos"], len(self.ok(self.api.recent_videos())))
        with mock.patch("shutil.disk_usage", side_effect=OSError):  # a network folder that's away
            self.assertIsNone(self.ok(self.api.folder_facts())["free"])

    def settled(self):
        deadline = time.time() + 60
        while not all(view["settled"] for view in self.ok(self.api.open_videos())) and time.time() < deadline:
            time.sleep(.05)
        return {view["id"]: view for view in self.ok(self.api.open_videos())}

    def get(self, address, **headers):
        return urllib.request.urlopen(urllib.request.Request(address, headers=headers), timeout=10)

    def test_what_the_timeline_shows(self):
        views = self.settled()
        a, tall, silent = (views[v["id"]] for v in (self.a, self.tall, self.silent))
        self.assertEqual((a["stills"]["count"], a["stills"]["step"], tall["playable"], tall["problem"]), (32, .25, True, ""))
        with self.get(a["address"] + "/stills") as answer:
            self.assertEqual(answer.headers["Content-Type"], "image/jpeg")
            sheet = self.root / "sheet.jpg"
            sheet.write_bytes(answer.read())
        shape = encoder.parse_media(subprocess.run([paths.FFMPEG, "-hide_banner", "-i", sheet], capture_output=True, text=True).stderr)
        self.assertEqual((shape.width, shape.height), (a["stills"]["width"] * 10, 96 * 4))
        peaks = self.get(a["address"] + "/peaks").read()
        self.assertAlmostEqual(len(peaks), 8 * library.PEAKS, delta=5)
        self.assertAlmostEqual((peaks[200] / 255) ** 2, .8 / 8, delta=.01)  # FFmpeg's sine has an eighth of full loudness
        self.assertEqual(self.get(silent["address"] + "/peaks").read(), b"")
        copy = self.root / "copy.mp4"
        copy.write_bytes(self.get(tall["address"] + "/video").read())
        self.assertEqual((encoder.inspect(copy).video, encoder.inspect(copy).width), ("h264", 180))

    def test_videos_are_only_given_to_the_window(self):
        data, address = (self.videos / "a.mp4").read_bytes(), self.a["address"] + "/video"
        self.assertTrue(address.startswith("http://127.0.0.1:"))
        self.assertEqual(self.get(address).read(), data)
        for asked, start, end in (("bytes=0-9", 0, 10), ("bytes=100-", 100, None), ("bytes=-7", len(data) - 7, None), ("bytes=5-99999999", 5, None)):
            with self.get(address, Range=asked) as answer:
                self.assertEqual((answer.status, answer.read()), (206, data[start:end]), asked)
        origin, _, rest = address.partition("/" + self.api._library._server.address.rsplit("/", 1)[1])
        for wrong, headers, code in ((f"{origin}/wrong{rest}", {}, 404), (f"{origin}{rest}", {}, 404), (f"{origin}/", {}, 404), (address + "/more", {}, 404),
                                     (address.replace("/video", "/../../a.mp4"), {}, 404), (address, {"Host": "evil.example"}, 404), (address, {"Range": f"bytes={len(data)}-"}, 416)):
            with self.assertRaises(urllib.error.HTTPError, msg=wrong) as refused:
                self.get(wrong, **headers)
            self.assertEqual(refused.exception.code, code)
            refused.exception.close()

    def test_stopping(self):
        job = self.ok(self.api.save_edit([self.clip(self.a, 0, 7)] * 30, 0, "stopped"))
        while self.api._queue.jobs[job["id"]].state == "ready":
            time.sleep(.01)
        time.sleep(.3)
        self.ok(self.api.cancel(job["id"]))
        deadline = time.time() + 10
        while self.api._queue.busy() and time.time() < deadline:
            time.sleep(.02)
        self.assertEqual(self.api._queue.jobs[job["id"]].state, "cancelled")
        self.assertFalse(list(self.videos.glob("stopped*")))


class ServerTests(unittest.TestCase):
    def test_it_never_asks_the_network_for_this_computers_name(self):
        """On a Mac that takes half a minute, and macOS asks whether the app may look for devices nearby."""
        with mock.patch("socket.gethostbyaddr", side_effect=AssertionError("looked up a name")), mock.patch("socket.getfqdn", side_effect=AssertionError("looked up a name")):
            server = media_server.MediaServer(lambda *asked: None)
        self.addCleanup(server._server.server_close)
        self.addCleanup(server._server.shutdown)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(server.address + "/anything/video", timeout=10)
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()


class ErrorTests(unittest.TestCase):
    def test_words(self):
        with self.assertRaises(sites.DownloadError):
            editing.read_clips([{}] * 1001, None)


if __name__ == "__main__":
    unittest.main()
