"""Run a command-line tool hidden, optionally at low priority, killable as a group.

Each tool runs inside a Windows job object. Closing the job kills the tool and
everything it started, and Windows closes it for us if the app itself dies, so
nothing is ever left running in the background.
"""
import ctypes
import subprocess
import threading
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass

CREATE_SUSPENDED = 0x00000004
KILL_ON_JOB_CLOSE = 0x00002000
EXTENDED_LIMIT_INFORMATION = 9

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateJobObjectW.restype = wintypes.HANDLE
_k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
_k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_ntdll = ctypes.WinDLL("ntdll")
_ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class Cancelled(Exception):
    """The user cancelled the work."""


@dataclass
class Result:
    code: int
    stdout: str
    stderr: str

    @property
    def crashed(self) -> bool:
        """Windows stopped the tool (an access violation, say), rather than it reporting an error."""
        return self.code & 0xFFFFFFFF >= 0xC0000000


def _new_job():
    job = _k32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = _ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE
    _k32.SetInformationJobObject(job, EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits))
    return job


def run_steady(args, **options) -> Result:
    """Like run, but a tool that crashes gets a second chance."""
    result = run(args, **options)
    return run(args, **options) if result.crashed else result


def run(args, cwd=None, on_line=None, cancel=None, low_priority=False, timeout=None) -> Result:
    """Run `args` to completion.

    on_line: called with each stdout line. Lines it returns True for are not kept.
    cancel: a threading.Event. Setting it kills the tool and raises Cancelled.
    timeout: seconds before the tool is killed and TimeoutError is raised.
    """
    if cancel and cancel.is_set():
        raise Cancelled()
    flags = subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED
    if low_priority:
        flags |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
    job = _new_job()
    finished = threading.Event()
    timed_out = threading.Event()
    p = None
    try:
        # Start frozen, join the job, then let it go: no child can slip out first.
        p = subprocess.Popen(
            [str(a) for a in args], cwd=cwd, creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )
        _k32.AssignProcessToJobObject(job, int(p._handle))
        _ntdll.NtResumeProcess(int(p._handle))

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
            _k32.TerminateJobObject(job, 1)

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
        _k32.CloseHandle(job)
        if p:
            p.stdout.close()
            p.stderr.close()
    if cancel and cancel.is_set():
        raise Cancelled()
    if timed_out.is_set():
        raise TimeoutError(f"{args[0]} took longer than {timeout} seconds")
    return Result(code, "".join(kept), "".join(err_tail))


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", ctypes.c_ulong),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIcon", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


KEEP_PROCESS, NO_ERROR_WINDOW = 0x40, 0x400
PERMISSION_REFUSED = 1223


def run_as_administrator(args, timeout, verb="runas") -> int | None:
    """Windows asks the person first. Returns the exit code, or None if they said no."""
    info = _ShellExecuteInfo(cbSize=ctypes.sizeof(_ShellExecuteInfo), fMask=KEEP_PROCESS | NO_ERROR_WINDOW, lpVerb=verb,
                             lpFile=str(args[0]), lpParameters=subprocess.list2cmdline(str(a) for a in args[1:]), nShow=0)
    if not ctypes.WinDLL("shell32", use_last_error=True).ShellExecuteExW(ctypes.byref(info)):
        if ctypes.get_last_error() == PERMISSION_REFUSED:
            return None
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if _k32.WaitForSingleObject(wintypes.HANDLE(info.hProcess), int(timeout * 1000)):
            raise TimeoutError(f"{args[0]} took longer than {timeout} seconds")
        code = wintypes.DWORD()
        _k32.GetExitCodeProcess(wintypes.HANDLE(info.hProcess), ctypes.byref(code))
        return code.value
    finally:
        _k32.CloseHandle(info.hProcess)
