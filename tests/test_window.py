"""The real window on a Mac, where the page's own rules once stopped every answer from Python."""
import subprocess
import sys
import unittest
from pathlib import Path

from engine import system

ROOT = Path(__file__).resolve().parent.parent
OPEN = """
import time, webview
from engine import mac_window, paths
from engine.api import Api
window = webview.create_window("Framekeep", (paths.UI_DIR / "index.html").as_uri(), js_api=Api())
def look():
    for _ in range(150):
        if window.run_js("document.documentElement.classList.contains('mac')"):
            print("answered")
            break
        time.sleep(0.2)
    window.destroy()
webview.start(look, private_mode=True)
"""


@unittest.skipUnless(system.MAC, "opens a window, so only where nobody is looking")
class WindowTests(unittest.TestCase):
    def test_the_page_gets_answers_from_python(self):
        ran = subprocess.run([sys.executable, "-c", OPEN], cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertIn("answered", ran.stdout, ran.stderr)


if __name__ == "__main__":
    unittest.main()
