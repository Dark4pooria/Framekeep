import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import paths, settings, system


class SettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for name, value in (("DATA_DIR", self.dir), ("SETTINGS_FILE", self.dir / "settings.json")):
            p = mock.patch.object(paths, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_starts_at_1080p_in_the_videos_folder(self):
        s = settings.load()
        self.assertEqual((s["quality"], s["folder"]), (1080, str(system.videos_folder())))

    def test_saves_and_ignores_bad_values(self):
        settings.save(quality=1440, size="huge", unknown=1)
        self.assertEqual((settings.load()["quality"], settings.load()["size"]), (1440, "medium"))
        self.assertNotIn("unknown", settings.load())

    def test_damaged_file_or_missing_folder(self):
        for text in ("not json", "[]", '{"quality": "big", "folder": "Z:/gone"}'):
            paths.SETTINGS_FILE.write_text(text)
            s = settings.load()
            self.assertEqual((s["quality"], s["folder"]), (1080, str(system.videos_folder())))


if __name__ == "__main__":
    unittest.main()
