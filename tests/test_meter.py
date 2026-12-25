import unittest
from unittest import mock

from engine import meter

VIDEO, SOUND = {"filesize": 9_000_000}, {"filesize": 1_000_000}


class MeterTests(unittest.TestCase):
    def setUp(self):
        self.now, self.shown = 100.0, []
        p = mock.patch.object(meter, "clock", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def follow(self, formats, *lines):
        self.meter = meter.Meter(formats, lambda *shown: self.shown.append(shown))
        for line in lines:
            self.now += 0.5
            self.meter.read(line)
        return [None if part is None else round(part, 3) for part, *_ in self.shown]

    def test_the_first_estimate_is_not_believed(self):
        # What YouTube's piece-by-piece form really sent: an opening piece of 712 bytes, then hundreds of real ones.
        self.assertEqual(self.follow([{"tbr": 9000}, {"tbr": 1000}], "FKP|part0|712|NA|712.0|0|100", "FKP|part0|2600000|NA|1300712.0|2|100",
                                     "FKP|part0|130000000|NA|260000000.0|50|100", "FKP|part0|261000000|261000000|NA|NA|NA",
                                     "FKP|part1|1|NA|1.0|0|10", "FKP|part1|9|9|NA|NA|NA"), [0, 0.018, 0.45, 0.9, 0.9, 1])

    def test_whole_files_go_by_their_size(self):
        self.assertEqual(self.follow([VIDEO, SOUND], "FKP|part0|4500000|9000000|NA|NA|NA", "FKP|part0|9000000|9000000|NA|NA|NA",
                                     "FKP|part1|500000|1000000|NA|NA|NA"), [0.45, 0.9, 0.95])

    def test_a_file_fetched_in_pieces_goes_by_its_size_too(self):
        self.assertEqual(self.follow([VIDEO], "FKP|part0|4500000|NA|999.0|1|2"), [0.5])

    def test_it_never_goes_back(self):
        self.assertEqual(self.follow([VIDEO], "FKP|part0|4500000|9000000|NA|NA|NA", "FKP|part0|900000|9000000|NA|NA|NA"), [0.5, 0.5])

    def test_nothing_is_shown_while_nothing_is_known(self):
        self.assertEqual(self.follow([{}], "FKP|part0|4500000|NA|NA|NA|NA", "FKP|part0|5000000|5000000|NA|NA|NA"), [None, 1])

    def test_sizes_that_are_not_given_are_mostly_video(self):
        self.assertEqual(self.follow([{"filesize": 5}, {}], "FKP|part0|5|5|NA|NA|NA"), [0.9])

    def test_other_lines_are_left_alone(self):
        self.follow([VIDEO])
        self.assertFalse(self.meter.read("[download] Destination: part0.mp4"))
        self.assertTrue(self.meter.read("FKP|part0|1|2|NA|NA|NA"))

    def test_the_speed_is_steady_and_covers_the_last_few_seconds(self):
        self.follow([VIDEO], *(f"FKP|part0|{n}000000|9000000|NA|NA|NA" for n in range(1, 9)))
        self.assertEqual({round(speed) for _, speed, *_ in self.shown[2:]}, {2_000_000})
        self.now += 60  # a long pause, then more: not averaged over the pause
        self.meter.read("FKP|part0|8100000|9000000|NA|NA|NA")
        self.assertLess(self.shown[-1][1], 100_000)

    def test_a_wait_the_site_asks_for_is_told(self):
        self.follow([VIDEO], "[download] Sleeping 4.00 seconds as required by the site...", "FKP|part0|900000|9000000|NA|NA|NA")
        self.assertEqual([waiting for _, _, waiting, _ in self.shown], [True, False])

    def test_every_file_has_an_amount_of_its_own(self):
        self.follow([VIDEO, {}], "FKP|part1|300|400|NA|NA|NA", "FKP|part1|400|400|NA|NA|NA", "FKP|part0|4500000|NA|NA|NA|NA")
        self.assertEqual([files for *_, files in self.shown], [
            [{"part": 0, "got": 0, "size": 9_000_000}, {"part": 0.75, "got": 300, "size": 400}],
            [{"part": 0, "got": 0, "size": 9_000_000}, {"part": 1, "got": 400, "size": 400}],
            [{"part": 0.5, "got": 4_500_000, "size": 9_000_000}, {"part": 1, "got": 400, "size": 400}]])


if __name__ == "__main__":
    unittest.main()
