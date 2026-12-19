"""What Framekeep asks of a Mac."""
import contextlib
import os
import re
import signal
import ssl
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path

import AppKit
import Foundation
import objc
import Security
from PyObjCTools import AppHelper

from . import APP_NAME
from .sites import DownloadError

NAME = "macOS"
SUBTITLE_FONT, SUBTITLE_BOLD = "Helvetica Neue", 1  # libass falls back to other fonts on the Mac per script
# FFmpeg's names for the Mac's own video engine, with the encoder's settings.
GPU_DECODER, GPU_ENCODER = "videotoolbox", "h264_videotoolbox"
GPU_OPTIONS = ["-q:v", "62", "-bf", "2"]
GPU_FINER = ["-q:v", "68"]  # for edits, whose picture has usually been through this once already


# Subtitles

_EAST_ASIAN = re.compile("[\u2e80-\u2fdf\u3000-\u312f\u31a0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\ufe30-\ufe4f"
                         "\uff00-\uffef\U00020000-\U0003ffff]+")
_KANA = re.compile("[\u3041-\u3096\u30a1-\u30fa]")
# The ones that are always in colour. ♪, ♥ and the like have a plain form, and stay.
_COLOUR = ("\u231a\u231b\u23e9-\u23f3\u23f8-\u23fa\u25fd\u25fe\u2614\u2615\u2648-\u2653\u267f\u2693\u26a1\u26aa\u26ab\u26bd\u26be"
           "\u26c4\u26c5\u26ce\u26d4\u26ea\u26f2\u26f3\u26f5\u26fa\u26fd\u2705\u270a\u270b\u2728\u274c\u274e\u2753-\u2755\u2757\u2795-\u2797\u27b0\u27bf\u2b1b\u2b1c\u2b50\u2b55"
           "\U0001f000-\U0001fbff\U000e0020-\U000e007f")
_EMOJI = re.compile(f" ?[{_COLOUR}][\ufe0f\u200d\u20e3\u2640\u2642{_COLOUR}]*|[\ufe0f\u20e3]")


def font_chooser(everything: str):
    """Names a font for what macOS would hand libass one it can't use: for Chinese it offers PingFang, which
    only Apple's programs may open, and for emoji a colour font. Those left empty boxes in the video."""
    font = "HiraginoSans-W6" if _KANA.search(everything) else "HiraginoSansGB-W6"
    return lambda text: _EAST_ASIAN.sub(rf"{{\\fn{font}}}\g<0>{{\\fn}}", _EMOJI.sub("", text))


# Running tools

class Group:
    """A tool and everything it starts, as one process group.

    A small guard leads the group. It waits on a pipe that only the app holds, so if the app
    itself dies, the pipe closes and the guard kills the group: nothing is left running.
    """

    def __init__(self):
        # Keeps macOS from slowing the app down (App Nap) while its window is covered.
        self._activity = Foundation.NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            Foundation.NSActivityUserInitiatedAllowingIdleSystemSleep, "Downloading or converting")
        self._guard = subprocess.Popen(["/bin/sh", "-c", "read _; kill -KILL 0"], stdin=subprocess.PIPE,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, process_group=0)

    def start(self, args, low_priority=False, **options) -> subprocess.Popen:
        p = subprocess.Popen(args, process_group=self._guard.pid, **options)
        if low_priority:
            with contextlib.suppress(OSError):  # it may have finished already
                os.setpriority(os.PRIO_PROCESS, p.pid, 10)
        return p

    def kill(self) -> None:
        with contextlib.suppress(OSError):
            os.killpg(self._guard.pid, signal.SIGKILL)

    def close(self) -> None:
        self.kill()
        self._guard.wait()
        self._guard.stdin.close()
        Foundation.NSProcessInfo.processInfo().endActivity_(self._activity)


# Files and folders

def data_folder() -> Path:
    return Path.home() / "Library" / "Application Support" / APP_NAME


def videos_folder() -> Path:
    return Path.home() / "Movies"


def open_file(path: Path) -> None:
    subprocess.Popen(["/usr/bin/open", path])


def show_file(path: Path) -> None:
    subprocess.Popen(["/usr/bin/open", "-R", path])


# Secrets: kept in the person's Keychain, under the file's name

KEYCHAIN = APP_NAME


def _item(file: Path) -> dict:
    return {Security.kSecClass: Security.kSecClassGenericPassword, Security.kSecAttrService: KEYCHAIN,
            Security.kSecAttrAccount: file.stem}


def _check(status: int) -> None:
    if status:
        raise OSError(f"The Keychain answered {status}: {Security.SecCopyErrorMessageString(status, None)}")


def has_secret(file: Path) -> bool:
    return not Security.SecItemCopyMatching({**_item(file), Security.kSecReturnAttributes: True}, None)[0]


def keep_secret(file: Path, data: bytes) -> None:
    content = {Security.kSecValueData: Foundation.NSData.dataWithBytes_length_(data, len(data))}
    status = Security.SecItemUpdate(_item(file), content)
    if status == Security.errSecItemNotFound:
        status = Security.SecItemAdd({**_item(file), **content}, None)[0]
    _check(status)


def read_secret(file: Path) -> bytes:
    """Raises OSError when there is none, or the person doesn't allow it."""
    status, data = Security.SecItemCopyMatching({**_item(file), Security.kSecReturnData: True}, None)
    _check(status)
    return bytes(data)


def forget_secret(file: Path) -> None:
    status = Security.SecItemDelete(_item(file))
    if status != Security.errSecItemNotFound:
        _check(status)


# Updating

OPEN = "/usr/bin/open"
# If the swap fails, the old app goes back, and the disk image opens so that the person can drag the new one in.
_SWAP = """
app=$2 new=$3 old=$4 image=$5 open=$6
while kill -0 "$1" 2>/dev/null; do sleep 0.2; done
if mv "$app" "$old" && mv "$new" "$app"; then
    "$open" "$app"
    rm -rf "$old"
else
    [ -e "$app" ] || mv "$old" "$app"
    rm -rf "$new"
    "$open" "$image"
fi
"""


def _real_place(app: Path) -> Path:
    """macOS can run an app that came from the internet out of a hidden copy that nothing can change (App Translocation).
    This is where the app itself is."""
    found, name = {}, "SecTranslocateCreateOriginalPathForURL"
    objc.loadBundleFunctions(Foundation.NSBundle.bundleWithIdentifier_("com.apple.security"), found, [(name, b"@@o^@")])
    place = found[name](Foundation.NSURL.fileURLWithPath_(str(app)), None)[0] if name in found else None
    return Path(place.path()) if place else app


def install_update(image: Path, app_dir: Path) -> None:
    """Put the new app next to this one, and swap them once this one has quit. Then the new one opens."""
    def run(*args):
        return subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")

    app = _real_place(next(p for p in (app_dir, *app_dir.parents) if p.suffix == ".app"))
    for left in app.parent.glob(f".{APP_NAME}-*.app"):  # by an update that was cut off
        run("/bin/rm", "-rf", left)
    new, old = (app.with_name(f".{APP_NAME}-{kind}-{uuid.uuid4().hex}.app") for kind in ("new", "old"))
    with tempfile.TemporaryDirectory() as mounted:
        if run("/usr/bin/hdiutil", "attach", "-quiet", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", mounted, image).returncode:
            raise DownloadError("The new version couldn’t be opened, so nothing was changed. Try again.", "error")
        try:
            copied = run("/usr/bin/ditto", Path(mounted) / f"{APP_NAME}.app", new)
        finally:
            run("/usr/bin/hdiutil", "detach", "-quiet", "-force", mounted)
    if copied.returncode:
        run("/bin/rm", "-rf", new)
        if "no space left" in copied.stderr.lower():
            raise DownloadError("The disk is full. Free some space and try again.")
        subprocess.Popen([OPEN, str(image)])
        raise DownloadError("Your Mac won’t let Framekeep replace itself where it is now. The new version is open in Finder: "
                            "quit Framekeep, then drag the new one into Applications.", "permission")
    if run("/usr/bin/codesign", "--verify", "--deep", "--strict", new).returncode:
        run("/bin/rm", "-rf", new)
        raise DownloadError("The new version is damaged, so nothing was changed. Try again later.")
    subprocess.Popen(["/bin/sh", "-c", _SWAP, "sh", *map(str, (os.getpid(), app, new, old, image, OPEN))], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# The rest

def trusted() -> ssl.SSLContext:
    """Believes the websites in the list that comes with macOS. Python's own looks for one where Python was installed."""
    return ssl.create_default_context(cafile="/etc/ssl/cert.pem")


def on_main_thread(work, timeout=10):
    """Run something where macOS wants everything on screen to happen, and return its answer."""
    if threading.current_thread() is threading.main_thread():
        return work()
    answer, done = [], threading.Event()

    def run():
        try:
            answer.append(work())
        finally:
            done.set()

    AppHelper.callAfter(run)
    if not done.wait(timeout) or not answer:
        raise TimeoutError("macOS didn't answer.")
    return answer[0]


def clipboard_text() -> str:
    board = AppKit.NSPasteboard.generalPasteboard
    return str(on_main_thread(lambda: board().stringForType_(AppKit.NSPasteboardTypeString), timeout=60) or "")[:2000]


def language_name(code: str) -> str:
    """The English name for a language code such as "pt-BR", or nothing if macOS has none."""
    english = Foundation.NSLocale.localeWithLocaleIdentifier_("en_US")
    name = str(english.localizedStringForLocaleIdentifier_(code.replace("-", "_")) or "")
    return "" if name.lower().startswith(("unknown", code.lower() + " ")) or name.lower() == code.lower() else name
