"""Run a command-line tool hidden, optionally at low priority, killable as a group.

Each tool runs in a group of its own (see windows.py and mac.py). Closing the group kills
the tool and everything it started, even if the app itself dies, so nothing is ever left
running in the background.
"""
import os
import subprocess
import threading
from collections import deque
from dataclasses import dataclass

from . import system


class Cancelled(Exception):
    """The user cancelled the work."""


@dataclass
class Result:
    code: int
    stdout: str
    stderr: str

    @property
    def crashed(self) -> bool:
        """The system stopped the tool (an access violation, say), rather than it reporting an error.
        Windows gives a code from 0xC0000000 up, and a Mac a small negative number, which looks the same here."""
        return self.code & 0xFFFFFFFF >= 0xC0000000


def run_steady(args, **options) -> Result:
    """Like run, but a tool that crashes gets a second chance."""
    result = run(args, **options)
    return run(args, **options) if result.crashed else result


def run(args, cwd=None, on_line=None, cancel=None, low_priority=False, timeout=None) -> Result:
    """Run `args` to completion.

    cwd: the folder to work in, also for temporary files. yt-dlp unpacks itself into 30 MB of them
        and leaves them behind when it's killed, so they have to be where the app clears up.
    on_line: called with each stdout line. Lines it returns True for are not kept.
    cancel: a threading.Event. Setting it kills the tool and raises Cancelled.
    timeout: seconds before the tool is killed and TimeoutError is raised.
    """
    if cancel and cancel.is_set():
        raise Cancelled()
    group = system.Group()
    finished = threading.Event()
    timed_out = threading.Event()
    p = None
    try:
        p = group.start(
            [str(a) for a in args], low_priority, cwd=cwd,
            env={**os.environ, **dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(cwd))} if cwd else None,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )

        def watch():
            waited = 0.0
            while not finished.wait(0.1):
                waited += 0.1
                if cancel and cancel.is_set():
                    break
                if timeout and waited > timeout:
                    timed_out.set()
                    break
            else:
                return
            group.kill()

        err_tail = deque(maxlen=200)

        def drain_stderr():
            for line in p.stderr:
                err_tail.append(line)

        watcher = threading.Thread(target=watch, daemon=True)
        drainer = threading.Thread(target=drain_stderr, daemon=True)
        watcher.start()
        drainer.start()
        kept = []
        for line in p.stdout:
            if not (on_line and on_line(line.rstrip("\r\n"))):
                kept.append(line)
        code = p.wait()
        drainer.join(5)
        finished.set()
        watcher.join()
    finally:
        finished.set()
        group.close()
        if p:
            p.stdout.close()
            p.stderr.close()
    if cancel and cancel.is_set():
        raise Cancelled()
    if timed_out.is_set():
        raise TimeoutError(f"{args[0]} took longer than {timeout} seconds")
    return Result(code, "".join(kept), "".join(err_tail))
