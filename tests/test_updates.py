import contextlib
import hashlib
import importlib
import io
import os
import plistlib
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from engine import VERSION, api, paths, system, updates, web
from engine.sites import DownloadError

DATA = b"a new Framekeep" * 1000
SHA = hashlib.sha256(DATA).hexdigest()


def release(version="99.0.0", **changes):
    return {"version": version, "files": {"other.zip": {}, updates.FILE: {"size": len(DATA), "sha256": SHA, **changes}}}


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        p = mock.patch.object(updates, "folder", lambda: self.folder)
        p.start()
        self.addCleanup(p.stop)

    @contextlib.contextmanager
    def github(self, answer):
        def opened(address, allowed, **kw):
            self.assertTrue(address.startswith("https://"))
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(answer)

        with mock.patch.object(web, "fetch", opened):
            yield

    def latest(self, about):
        with self.github(updates.json.dumps(about).encode()):
            return updates.latest()

    def test_only_a_higher_number_is_newer(self):
        for number, newer in (("1.10.0", True), ("1.9.1", True), ("2.0.0", True), ("1.9.0", False), ("1.8.9", False), ("0.10.10", False)):
            with mock.patch.object(updates, "VERSION", "1.9.0"):
                self.assertEqual(bool(self.latest(release(number))), newer, number)
        self.assertIsNone(self.latest(release(VERSION)))

    def test_only_a_file_with_a_checksum_will_do(self):
        good = self.latest(release())
        self.assertEqual((good.version, good.size, good.sha256), ("99.0.0", len(DATA), SHA))
        self.assertEqual(good.address, "https://github.com/Dark4pooria/Framekeep/releases/download/v99.0.0/" + updates.FILE)
        for wrong in ({"sha256": None}, {"sha256": "abc"}, {"sha256": SHA + "0"}, {"size": 0}, {"size": 10**12}, {"size": "x"}):
            with self.assertRaises(DownloadError, msg=wrong):
                self.latest(release(**wrong))

    def test_an_answer_that_makes_no_sense(self):
        for about in ([], {}, "x", {"version": "newest"}, {"version": "99.0.0/../../x"}, {"version": "99.0.0"}, {"version": "99.0.0", "files": {}}):
            with self.assertRaises(DownloadError, msg=about):
                self.latest(about)

    def test_no_connection(self):
        for problem, code in ((urllib.error.URLError("no"), "network"), (TimeoutError(), "network"),
                              (urllib.error.HTTPError("", 429, "too many", {}, None), "limit")):
            with self.github(problem), self.assertRaises(DownloadError) as caught:
                updates.latest()
            self.assertEqual(caught.exception.code, code)

    def test_the_file_is_checked_before_it_is_used(self):
        seen, wanted = [], self.latest(release())
        with self.github(DATA):
            file = updates.download(wanted, seen.append)
        self.assertEqual((file.name, file.read_bytes(), seen[-1]), (updates.FILE, DATA, 1))
        for wrong in (DATA[:-1], DATA + b"x", b"y" + DATA[1:], b""):
            with self.github(wrong), self.assertRaises(DownloadError):
                updates.download(wanted, seen.append)
            self.assertEqual(list(self.folder.iterdir()), [file.parent])

    def test_the_old_installer_goes_once_it_has_closed(self):
        old, new = self.folder / "old", self.folder / "new"
        old.mkdir()
        (old / updates.FILE).touch()
        real, tried = updates.shutil.rmtree, []

        def busy(path, **kw):
            tried.append(path)
            new.mkdir(exist_ok=True)  # another update starts meanwhile
            if len(tried) > 2:
                real(path)

        with mock.patch.object(updates.shutil, "rmtree", busy), mock.patch.object(updates.time, "sleep"):
            updates.wipe()
        self.assertEqual((tried, list(self.folder.iterdir())), ([old] * 3, [new]))

    def test_only_secure_addresses_are_followed(self):
        self.assertTrue(updates.secure("https://release-assets.githubusercontent.com/x"))
        for address in ("http://github.com/x", "file:///c:/x", "ftp://github.com/x"):
            self.assertFalse(updates.secure(address))


class UpdateButtonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for target, name, value in ((paths, "DATA_DIR", Path(tmp.name)), (paths, "JOBS_DIR", Path(tmp.name) / "jobs"), (paths, "FROZEN", True)):
            self.patch(target, name, value)
        self.api = api.Api()
        self.api._window, self.api._signin = mock.Mock(), mock.Mock()
        self.installed = self.patch(system, "install_update", mock.Mock())
        self.newest = updates.Release("99.0.0", 5, "0")
        self.patch(updates, "latest", lambda: self.newest)
        self.patch(updates, "download", lambda release, show: (show(0.5), Path("new"))[1])

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value, create=True)
        self.addCleanup(p.stop)
        return p.start()

    def test_nothing_newer(self):
        self.newest = None
        self.assertEqual(self.api.update_app(), {"ok": True, "data": None})
        self.installed.assert_not_called()
        self.api._window.destroy.assert_not_called()

    def test_a_newer_version_takes_over(self):
        self.assertEqual(self.api.update_app(), {"ok": True, "data": "99.0.0"})
        self.installed.assert_called_once_with(Path("new"), paths.APP_DIR)
        self.api._window.destroy.assert_called_once_with()

    def test_a_sign_in_window_never_keeps_the_app_open(self):
        """On Windows, closing the app's own window asks first, and only then closes the others. A Mac doesn't ask."""
        for mac, closed_here in ((False, 0), (True, 1)):
            self.patch(system, "MAC", mac)
            self.api._signin.close.reset_mock()
            self.api.update_app()
            self.assertEqual(self.api._signin.close.call_count, closed_here)

    def test_the_app_stays_open_when_it_cannot_be_replaced(self):
        self.installed.side_effect = DownloadError("No.", "permission")
        self.assertEqual(self.api.update_app()["error"]["code"], "permission")
        self.api._window.destroy.assert_not_called()
        self.assertIsNone(self.api.state()["data"]["update"])

    def test_a_full_disk_is_told(self):
        self.patch(updates, "download", mock.Mock(side_effect=OSError(28, "No space left on device")))
        self.assertIn("disk is full", self.api.update_app()["error"]["message"])
        self.installed.assert_not_called()

    def test_downloads_are_never_cut_off(self):
        busy = threading.Event()
        busy.set()
        self.patch(self.api._queue, "busy", busy.is_set)
        self.assertFalse(self.api.update_app()["ok"])
        busy.clear()
        self.patch(updates, "download", lambda *a: (busy.set(), Path("new"))[1])  # one is started meanwhile
        threading.Timer(1, busy.clear).start()
        answers = []
        work = threading.Thread(target=lambda: answers.append(self.api.update_app()))
        work.start()
        time.sleep(0.5)
        self.assertEqual(self.api.state()["data"]["update"]["step"], "ready")
        self.installed.assert_not_called()
        self.assertFalse(self.api.update_app()["ok"], "one at a time")
        work.join(10)
        self.assertTrue(answers[0]["ok"])
        self.installed.assert_called_once()

    def test_running_from_source_changes_nothing(self):
        self.patch(paths, "FROZEN", False)
        self.assertFalse(self.api.update_app()["ok"])
        self.installed.assert_not_called()


@unittest.skipIf(system.MAC, "a Mac replaces the app itself")
class WindowsInstallTests(unittest.TestCase):
    def arguments(self, folder):
        with mock.patch.object(system.subprocess, "Popen") as started:
            system.install_update(Path("C:/new/FramekeepSetup.exe"), folder)
        return started.call_args[0][0][1:]

    def test_the_installer_updates_the_folder_the_app_is_in(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "My Framekeep"
            folder.mkdir()
            self.assertEqual(self.arguments(folder), ["/now", "/open", f"/wait={os.getpid()}"])  # a copy that wasn't installed
            (folder / "installed-files.txt").touch()
            self.assertEqual(self.arguments(folder), ["/now", "/open", f"/wait={os.getpid()}", f"/dir={folder}"])


@unittest.skipUnless(system.MAC, "Windows has an installer for it")
class MacInstallTests(unittest.TestCase):
    """With real disk images and signatures, and a small app in Framekeep's place."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.opened = self.root / "opened"
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "open").write_text(f'#!/bin/sh\necho "$@" >> "{self.opened}"\n')
        (tools / "open").chmod(0o755)
        p = mock.patch.object(importlib.import_module("engine.mac"), "OPEN", str(tools / "open"))
        p.start()
        self.addCleanup(p.stop)
        self.app = self.make(self.root / "Applications folder", "old")
        self.inside = self.app / "Contents" / "MacOS"

    def make(self, folder, text, sign=True):
        app = folder / "Framekeep.app"
        (app / "Contents" / "MacOS").mkdir(parents=True)
        program = app / "Contents" / "MacOS" / "Framekeep"
        program.write_text(f"#!/bin/sh\necho {text}\n")
        program.chmod(0o755)
        with open(app / "Contents" / "Info.plist", "wb") as f:
            plistlib.dump({"CFBundleExecutable": "Framekeep", "CFBundleIdentifier": "test.framekeep", "CFBundlePackageType": "APPL"}, f)
        if sign:
            subprocess.run(["codesign", "--force", "--sign", "-", app], check=True, capture_output=True)
        return app

    def image(self, sign=True):
        made = self.make(self.root / "image", "new", sign)
        file = self.root / "Framekeep.dmg"
        subprocess.run(["hdiutil", "create", "-quiet", "-srcfolder", made.parent, "-volname", "Framekeep", file], check=True)
        return file

    def says(self):
        return subprocess.run([self.inside / "Framekeep"], capture_output=True, text=True).stdout.strip()

    def wait_for(self, what):
        deadline = time.time() + 20
        while not what() and time.time() < deadline:
            time.sleep(0.1)
        self.assertTrue(what())

    def test_it_swaps_once_the_app_has_quit_and_opens_again(self):
        running = subprocess.Popen(["sleep", "60"])
        threading.Thread(target=running.wait, daemon=True).start()
        with mock.patch.object(system.os, "getpid", return_value=running.pid):
            system.install_update(self.image(), self.inside)
        time.sleep(1)
        self.assertEqual((self.says(), self.opened.exists()), ("old", False))
        running.kill()
        self.wait_for(self.opened.exists)
        self.assertEqual(self.says(), "new")
        self.assertEqual(self.opened.read_text().strip(), str(self.app))
        self.wait_for(lambda: [p.name for p in self.app.parent.iterdir()] == ["Framekeep.app"])

    def test_an_ordinary_app_is_where_it_seems_to_be(self):
        self.assertEqual(importlib.import_module("engine.mac")._real_place(self.app).resolve(), self.app.resolve())

    def test_a_damaged_app_is_never_put_in_place(self):
        image = self.image(sign=False)
        (self.app.parent / ".Framekeep-new-0.app").mkdir()  # from an update that was cut off
        with self.assertRaises(DownloadError):
            system.install_update(image, self.inside)
        self.assertEqual((self.says(), [p.name for p in self.app.parent.iterdir()]), ("old", ["Framekeep.app"]))

    def test_a_folder_that_cannot_be_changed_shows_the_image_instead(self):
        image = self.image()
        self.app.parent.chmod(0o555)
        self.addCleanup(self.app.parent.chmod, 0o755)
        with self.assertRaises(DownloadError) as caught:
            system.install_update(image, self.inside)
        self.assertEqual(caught.exception.code, "permission")
        self.wait_for(self.opened.exists)
        self.assertEqual((self.says(), self.opened.read_text().strip()), ("old", str(image)))


if __name__ == "__main__":
    unittest.main()
