"""Preview pictures. The app fetches them, so the interface never contacts another website itself."""
import base64
import contextlib

from . import web
from .sites import YOUTUBE, host_of, is_public, site_of

LIMIT = 12_000_000
_KINDS = [(b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n", "png"), (b"GIF8", "gif")]


def _allowed(address: str) -> bool:
    return address.lower().startswith(("https://", "http://")) and is_public(host_of(address))


def kind_of(data: bytes) -> str:
    """Judged by the file itself, so nothing but a picture gets through."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "avif"
    return next((kind for start, kind in _KINDS if data.startswith(start)), "")


def fetch(address: str) -> str:
    """The picture as a data: address, or nothing if it can't be had."""
    if not _allowed(address):
        return ""
    with contextlib.suppress(OSError, ValueError):
        with web.fetch(address, _allowed, timeout=10, **{"User-Agent": "Mozilla/5.0"}) as answer:
            data = answer.read(LIMIT + 1)
        if len(data) <= LIMIT and (kind := kind_of(data)):
            return f"data:image/{kind};base64,{base64.b64encode(data).decode()}"
    return ""


def best(info: dict, url: str) -> str:
    addresses = [info.get("thumbnail") or ""]
    if site_of(url) is YOUTUBE and info.get("id"):
        addresses = [f"https://i.ytimg.com/vi/{info['id']}/{size}.jpg" for size in ("maxresdefault", "hqdefault")]
    else:
        addresses += [t.get("url") or "" for t in reversed(info.get("thumbnails") or [])][:3]
    return next((picture for a in dict.fromkeys(addresses) if a and (picture := fetch(a))), "")
