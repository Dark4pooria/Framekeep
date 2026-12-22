"""What Framekeep asks of Windows."""
import ctypes
import os
import ssl
import subprocess
import uuid
from ctypes import wintypes
from pathlib import Path

from . import APP_NAME

NAME = "Windows"
SUBTITLE_FONT, SUBTITLE_BOLD = "Segoe UI Semibold", 0  # libass falls back to other Windows fonts per script
# FFmpeg's names for the NVIDIA card's decoder and encoder, with the encoder's settings.
GPU_DECODER, GPU_ENCODER = "cuda", "h264_nvenc"
GPU_OPTIONS = ["-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "24", "-b:v", "0",
               "-bf", "3", "-b_ref_mode", "middle", "-rc-lookahead", "20", "-spatial-aq", "1"]
GPU_FINER = ["-cq", "21"]  # for edits, whose picture has usually been through this once already

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)


def font_chooser(everything: str):
    """Windows always offers libass a font that it can draw."""
    return lambda text: text


# Running tools

CREATE_SUSPENDED = 0x00000004
KILL_ON_JOB_CLOSE = 0x00002000
EXTENDED_LIMIT_INFORMATION = 9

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


class Group:
    """A tool and everything it starts, in a Windows job object. Closing the job kills them
    all, and Windows closes it for us if the app itself dies."""

    def __init__(self):
        self._job = _k32.CreateJobObjectW(None, None)
        if not self._job:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE
        _k32.SetInformationJobObject(self._job, EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits))

    def start(self, args, low_priority=False, **options) -> subprocess.Popen:
        flags = subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED
        if low_priority:
            flags |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
        # Start frozen, join the job, then let it go: no child can slip out first.
        p = subprocess.Popen(args, creationflags=flags, **options)
        _k32.AssignProcessToJobObject(self._job, int(p._handle))
        _ntdll.NtResumeProcess(int(p._handle))
        return p

    def kill(self) -> None:
        _k32.TerminateJobObject(self._job, 1)

    def close(self) -> None:
        _k32.CloseHandle(self._job)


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


# Files and folders

def data_folder() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_NAME


def videos_folder() -> Path:
    """The user's Videos folder, even if they moved it to another drive."""
    folder_id = uuid.UUID("18989B1D-99B5-455B-841C-AB7C74E4DDFC").bytes_le
    out = ctypes.c_wchar_p()
    get = ctypes.windll.shell32.SHGetKnownFolderPath
    get.argtypes = [ctypes.c_char_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
    try:
        if get(folder_id, 0, None, ctypes.byref(out)) == 0 and out.value:
            return Path(out.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)
    return Path.home() / "Videos"


def can_change(folder: Path) -> bool:
    """Whether Windows lets us write here. os.access doesn't know: it only looks at the read-only mark."""
    probe = folder / f".framekeep-{uuid.uuid4().hex}"
    try:
        os.close(os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_TEMPORARY))
    except PermissionError:
        return False
    return True


def open_file(path: Path) -> None:
    os.startfile(path)


def show_file(path: Path) -> None:
    subprocess.Popen(f'explorer.exe /select,"{path}"')  # file names can't contain quotes


# Secrets: files encrypted with DPAPI, so only this Windows user on this PC can read them

class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(name: str, data: bytes) -> bytes:
    def blob(raw):
        return _Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw, len(raw)), ctypes.POINTER(ctypes.c_char)))

    source, entropy, out = blob(data), blob(APP_NAME.encode()), _Blob()
    no_prompt = 1
    call = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
    if not call(ctypes.byref(source), None, ctypes.byref(entropy), None, None, no_prompt, ctypes.byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(out.data)


def has_secret(file: Path) -> bool:
    return file.exists()


def keep_secret(file: Path, data: bytes) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(".new")
    try:
        tmp.write_bytes(_dpapi("CryptProtectData", data))
        os.replace(tmp, file)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def read_secret(file: Path) -> bytes:
    """Raises OSError when there is none, or it can't be read. A damaged one is no use to anyone, so it goes."""
    data = file.read_bytes()
    try:
        return _dpapi("CryptUnprotectData", data)
    except OSError:
        file.unlink(missing_ok=True)
        raise


def forget_secret(file: Path) -> None:
    file.with_suffix(".new").unlink(missing_ok=True)  # half saved, if the PC stopped at that moment
    file.unlink(missing_ok=True)


# The rest

def trusted() -> ssl.SSLContext:
    """Believes the websites that Windows does."""
    return ssl.create_default_context()


def install_update(installer: Path, app_dir: Path) -> None:
    """Start the new version's installer. It waits until this app has closed, replaces it, and opens the new one."""
    args = [installer, "/now", "/open", f"/wait={os.getpid()}"]
    if (app_dir / "installed-files.txt").exists():  # otherwise this copy wasn't installed, and the installer picks the folder
        args.append(f"/dir={app_dir}")
    subprocess.Popen([str(a) for a in args], cwd=installer.parent)


def clipboard_text() -> str:
    u32, k32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    u32.GetClipboardData.restype = wintypes.HANDLE
    k32.GlobalLock.restype, k32.GlobalLock.argtypes = ctypes.c_void_p, [wintypes.HANDLE]
    k32.GlobalUnlock.argtypes = [wintypes.HANDLE]
    if not u32.OpenClipboard(None):
        return ""
    try:
        handle = u32.GetClipboardData(13)  # CF_UNICODETEXT
        address = handle and k32.GlobalLock(handle)
        if not address:
            return ""
        try:
            return ctypes.wstring_at(address)[:2000]
        finally:
            k32.GlobalUnlock(handle)
    finally:
        u32.CloseClipboard()


def language_name(code: str) -> str:
    """The English name for a language code such as "pt-BR", or nothing if Windows has none."""
    out, english = ctypes.create_unicode_buffer(128), 0x1001 if "-" not in code else 0x72
    if not ctypes.windll.kernel32.GetLocaleInfoEx(code, english, out, len(out)):
        return ""
    return "" if out.value.lower().startswith(("unknown", code.lower() + " ")) or out.value == code else out.value
