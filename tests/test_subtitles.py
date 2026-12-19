import unittest

from engine import system
from engine.subtitles import Cue, parse_json3, parse_srt, to_ass


def event(start, length, text, **extra):
    return {"tStartMs": start, "dDurationMs": length, "segs": [{"utf8": t} for t in text], **extra}


class ParseTests(unittest.TestCase):
    def test_scrolling_captions_show_one_line_at_a_time(self):
        cues = parse_json3({"events": [
            {"tStartMs": 0, "dDurationMs": 9000, "id": 1, "wpWinPosId": 1},
            event(0, 4000, ["hello", " there"], wWinId=1),
            event(2000, 2000, ["\n"], wWinId=1, aAppend=1),
            event(2000, 4000, ["second", " line"], wWinId=1),
        ]})
        self.assertEqual(cues, [Cue(0, 2000, "hello there"), Cue(2000, 6000, "second line")])

    def test_uploaded_captions_may_overlap(self):
        cues = parse_json3({"events": [event(0, 4000, ["A"]), event(2000, 1000, ["B"])]})
        self.assertEqual(cues, [Cue(0, 4000, "A"), Cue(2000, 3000, "B")])

    def test_blank_cues_are_dropped_and_lines_tidied(self):
        cues = parse_json3({"events": [event(0, 10, ["\n"]), event(5, 10, ["  a  b \n\n c"])]})
        self.assertEqual(cues, [Cue(5, 15, "a b\nc")])

    def test_empty_data(self):
        self.assertEqual(parse_json3({}), [])


class SrtTests(unittest.TestCase):
    def test_tags_numbers_and_line_breaks(self):
        self.assertEqual(parse_srt("\ufeff1\r\n00:00:01,500 --> 00:00:02,000 X1:0\r\n<i>It&#39;s</i>  me\r\n{\\an8}up\r\n\r\n"
                                   "2\r\n01:00:00.5 --> 01:00:01.25\r\n1984\r\n\r\n3\r\n00:00:03,000 --> 00:00:04,000\r\n\r\n"),
                         [Cue(1500, 2000, "It's me\nup"), Cue(3600500, 3601250, "1984")])

    def test_not_subtitles(self):
        self.assertEqual(parse_srt("<html>nope</html>"), [])


class AssTests(unittest.TestCase):
    def line(self, text):
        return to_ass([Cue(3723450, 3725000, text)], 1920, 1080).strip().splitlines()[-1]

    def test_times_and_line_breaks(self):
        self.assertEqual(self.line("a\nb"), "Dialogue: 0,1:02:03.45,1:02:05.00,Default,,0,0,0,,a\\Nb")

    def test_caption_text_cannot_inject_styling(self):
        self.assertTrue(self.line("{\\b1}x").endswith(",,\\{\\\u2060b1\\}x"))

    @unittest.skipUnless(system.MAC, "Windows finds these fonts by itself")
    def test_chinese_japanese_and_emoji_on_a_mac(self):
        self.assertTrue(self.line("Hi 😀 你好，世界").endswith(",,Hi {\\fnHiraginoSansGB-W6}你好，世界{\\fn}"))
        self.assertTrue(self.line("漢字です").endswith(",,{\\fnHiraginoSans-W6}漢字です{\\fn}"))
        self.assertTrue(self.line("سلام ♪ é ❤\ufe0f ⭐").endswith(",,سلام ♪ é ❤"))

    def test_vertical_video_sizes_text_from_the_short_side(self):
        wide, tall = to_ass([], 1920, 1080), to_ass([], 1080, 1920)
        self.assertIn(f"{system.SUBTITLE_FONT},58,", wide)
        self.assertIn(f"{system.SUBTITLE_FONT},58,", tall)

    def test_position(self):
        self.assertIn(",8,134,134,59,-1", to_ass([], 1920, 1080, position="top"))


if __name__ == "__main__":
    unittest.main()
