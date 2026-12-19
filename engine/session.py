"""The saved sign-ins, one file per site.

Only the site's own cookies are kept, never those of a Google account used to sign in.
They are encrypted with Windows DPAPI, so only this Windows user on this PC can read them. yt-dlp needs a
plain file, so one is written for the length of a single run and then deleted.
"""
import contextlib
import ctypes
import os
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import APP_NAME, paths
from .sites import Site

_HEADER = "# Netscape HTTP Cookie File\n"
_lock = threading.Lock()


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


def _file(site: Site) -> Path:
    return paths.DATA_DIR / f"session-{site.key}.bin"


def _belongs(domain: str, site: Site) -> bool:
    return ("." + domain.lstrip(".").lower()).endswith("." + site.domain)


def to_netscape(cookies: list[dict], site: Site) -> str:
    """Cookies as yt-dlp reads them, dropping any that aren't the site's own."""
    lines = []
    for c in cookies:
        fields = (c["domain"], c["path"], c["name"], c["value"])
        if not _belongs(c["domain"], site) or any(ch in f for f in fields for ch in "\t\r\n"):
            continue
        lines.append("\t".join([
            ("#HttpOnly_" if c.get("httponly") else "") + c["domain"],
            "TRUE" if c["domain"].startswith(".") else "FALSE",
            c["path"], "TRUE" if c.get("secure") else "FALSE",
            str(int(c.get("expires") or 0)), c["name"], c["value"],
        ]))
    return _HEADER + "\n".join(lines) + "\n"


def _has_login(text: str, site: Site) -> bool:
    return any(site.login_cookies.intersection(line.split("\t")[5:6]) for line in text.splitlines())


def signed_in(site: Site) -> bool:
    return bool(site.signin_page) and _file(site).exists()


def save(text: str, site: Site) -> None:
    with _lock:
        file = _file(site)
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(".new")
        tmp.write_bytes(_dpapi("CryptProtectData", text.encode()))
        os.replace(tmp, file)


def load(site: Site) -> str | None:
    try:
        return _dpapi("CryptUnprotectData", _file(site).read_bytes()).decode()
    except (OSError, UnicodeDecodeError):
        return None


def clear(site: Site) -> None:
    with _lock:
        _file(site).unlink(missing_ok=True)


@contextlib.contextmanager
def cookie_args(folder: Path, site: Site):
    """yt-dlp arguments for the saved sign-in, or none when signed out."""
    text = load(site) if site.signin_page else None
    if not text:
        yield []
        return
    path = Path(folder) / f"c{time.time_ns()}.txt"
    try:
        path.write_text(text, encoding="utf-8", newline="\n")
        yield ["--cookies", path]
        # Sites renew session cookies as they are used. Keep the renewed ones.
        with contextlib.suppress(OSError):
            renewed = path.read_text(encoding="utf-8")
            if renewed != text and _has_login(renewed, site) and signed_in(site):
                save(renewed, site)
    finally:
        path.unlink(missing_ok=True)
