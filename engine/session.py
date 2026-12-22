"""The saved sign-ins, one per site. On Windows, YouTube's is kept in a browser instead: see keeper.py.

Only the site's own cookies are kept, never those of a Google account used to sign in.
Windows keeps them in a file only this Windows user on this PC can read, and a Mac in the
person's Keychain. yt-dlp needs a plain file, so one is written for the length of a single
run and then deleted.
"""
import contextlib
import threading
import time
from pathlib import Path

from . import keeper, paths, system
from .sites import Site

_HEADER = "# Netscape HTTP Cookie File\n"
_lock = threading.Lock()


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
            c["path"], "TRUE",  # only over https, whatever the site itself allows
            str(int(c.get("expires") or 0)), c["name"], c["value"],
        ]))
    return _HEADER + "\n".join(lines) + "\n"


def has_login(text: str, site: Site) -> bool:
    return any(site.login_cookies.intersection(line.split("\t")[5:6]) for line in text.splitlines())


def signed_in(site: Site) -> bool:
    if keeper.handles(site):
        return keeper.signed_in()
    return bool(site.signin_page) and system.has_secret(_file(site))


def save(text: str, site: Site) -> None:
    with _lock:
        system.keep_secret(_file(site), text.encode())


def load(site: Site) -> str | None:
    try:
        return system.read_secret(_file(site)).decode()
    except (OSError, UnicodeDecodeError):
        return None


def clear(site: Site) -> None:
    if keeper.handles(site):
        return keeper.forget()
    with _lock:
        system.forget_secret(_file(site))


def _renew(used: str, left: str, site: Site) -> None:
    """Sites renew session cookies as they are used, so keep the ones a run left behind. When the login itself is
    gone from them, the site has ended the sign-in: forget it, so that the app says so and offers a new one."""
    with _lock:
        if left in ("", used) or load(site) != used:  # cut short, unchanged, or signed out or in again meanwhile
            return
        if has_login(left, site):
            system.keep_secret(_file(site), left.encode())
        else:
            system.forget_secret(_file(site))


class Arguments(list):
    refused = False  # whether the site turned the sign-in down, and a new copy may do better


@contextlib.contextmanager
def cookie_args(folder: Path, site: Site, again=False):
    """yt-dlp arguments for the sign-in, or none when signed out. `again` when the last ones were refused."""
    kept = keeper.handles(site)
    text = (keeper.cookies(again) if kept else load(site)) if site.signin_page else None
    args = Arguments()
    if not text:
        yield args
        return
    path = Path(folder) / f"c{time.time_ns()}.txt"
    try:
        path.write_text(text, encoding="utf-8", newline="\n")
        args += ["--cookies", path]
        yield args
        with contextlib.suppress(OSError):
            left = path.read_text(encoding="utf-8")
            if kept:  # the browser renews it, so a run's changes are never saved
                args.refused = bool(left) and not has_login(left, site)
            else:
                _renew(text, left, site)
    finally:
        path.unlink(missing_ok=True)
