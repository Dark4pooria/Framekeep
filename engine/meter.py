"""How far a download is and how fast it goes, from what yt-dlp says line by line."""
import time
from collections import deque

TEMPLATE = "|".join(["FKP", "%(info.format_id)s", *(f"%(progress.{name})s" for name in (
    "downloaded_bytes", "total_bytes", "total_bytes_estimate", "fragment_index", "fragment_count"))])
SPEED_OVER = 3  # seconds. yt-dlp's own figure starts again with every piece of a file, so it jumps about.
clock = time.monotonic


def _number(text: str) -> float:
    try:
        return float(text)
    except ValueError:  # "NA"
        return 0.0


def _shares(formats: list[dict]) -> list[float]:
    """How much of the whole download each file is."""
    for size in (lambda f: f.get("filesize") or f.get("filesize_approx"), lambda f: f.get("tbr")):
        sizes = [size(f) or 0 for f in formats]
        if all(sizes):
            return [s / sum(sizes) for s in sizes]
    return [0.9, 0.1] if len(formats) == 2 else [1 / len(formats)] * len(formats)


class Meter:
    """Calls show(fraction or None, bytes per second or None, whether the site makes us wait, how far each file is)."""

    def __init__(self, formats: list[dict], show):
        self._names = [f"part{i}" for i in range(len(formats))]
        self._sizes = dict(zip(self._names, (f.get("filesize") or 0 for f in formats)))
        self._shares = dict(zip(self._names, _shares(formats)))
        self._bytes, self._parts = dict.fromkeys(self._names, 0.0), {}
        self._best, self._recent, self._show = None, deque(), show

    def read(self, line: str) -> bool:
        """Whether the line was progress, and so needn't be kept."""
        if "as required by the site" in line:
            self._show(self._best, None, True, self._files())
        if not line.startswith("FKP|"):
            return False
        _, name, *numbers = line.split("|")
        got, total, estimate, piece, pieces = map(_number, numbers)
        if name in self._bytes:
            self._bytes[name] = got
            # An estimate only counts when there's nothing better: it's made from the pieces so far,
            # and the first of them can be a few hundred bytes of a file of hundreds of megabytes.
            for done, whole in ((got, total or self._sizes[name]), (piece, pieces), (got, estimate)):
                if whole:
                    self._parts[name] = min(done / whole, 1.0)
                    break
            if total:
                self._sizes[name] = total
            if self._parts:
                now = sum(self._shares[n] * part for n, part in self._parts.items())
                self._best = min(max(now, self._best or 0.0), 1.0)
        self._show(self._best, self._speed(), False, self._files())
        return True

    def _files(self) -> list[dict]:
        """In the order of the formats. The size is 0 when nobody knows it."""
        return [{"part": self._parts.get(n, 0), "got": round(self._bytes[n]), "size": round(self._sizes[n])} for n in self._names]

    def _speed(self) -> float | None:
        now, got = clock(), sum(self._bytes.values())
        self._recent.append((now, got))
        while len(self._recent) > 2 and now - self._recent[1][0] >= SPEED_OVER:
            self._recent.popleft()
        since, had = self._recent[0]
        return (got - had) / (now - since) if now - since >= 0.5 and got > had else None
