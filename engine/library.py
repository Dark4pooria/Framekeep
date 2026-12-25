"""The videos open in the editor, and what its timeline shows of them: small pictures and the shape of the
sound. A video that the app's window can't play also gets a light copy, only for looking at: what is saved
always comes from the video itself."""
import array
import contextlib
import math
import queue
import secrets
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from . import encoder, paths, proc, system
from .media_server import MediaServer
from .sites import DownloadError

KINDS = ("mp4", "m4v", "mov", "mkv", "webm", "avi", "ts", "mts", "m2ts", "flv", "mpg", "mpeg", "3gp", "ogv", "wmv")
STILLS, STILL_HEIGHT, COLUMNS = 160, 96, 10
PEAKS = 50  # loudness readings a second
_READ = 8000  # sound samples a second, plenty to draw from
COPY_HEIGHT = 720
MISSING = "“{}” isn’t where it was. Put it back, or take its clips off the timeline."


@dataclass
class Source:
    id: str
    path: Path
    media: encoder.Media
    stamp: tuple
    address: str
    playable: bool  # by the app's window as it is
    stills: dict | None = None
    peaks: bool = False
    copying: float | None = None  # how far the light copy is
    problem: str = ""
    stop: threading.Event = field(default_factory=threading.Event)

    @property
    def work(self) -> Path:
        return paths.JOBS_DIR / "editor" / self.id

    def check(self) -> None:
        """The file has to be the one that was opened."""
        if stamp(self.path) != self.stamp:
            raise DownloadError(MISSING.format(self.path.name))

    def view(self) -> dict:
        media = self.media
        return {"id": self.id, "name": self.path.stem, "file": str(self.path), "duration": media.duration, "fps": media.fps or 30,
                "width": media.shown[0], "height": media.shown[1], "sound": bool(media.audio), "address": self.address,
                "playable": self.playable, "stills": self.stills, "peaks": self.peaks, "copying": self.copying, "problem": self.problem,
                "settled": self.playable and self.stills is not None and self.peaks or bool(self.problem)}


def stamp(path: Path) -> tuple:
    with contextlib.suppress(OSError):
        found = path.stat()
        return found.st_size, found.st_mtime_ns
    return ()


def plays_in_window(path: Path, media: encoder.Media) -> bool:
    """What both Windows' and the Mac's own browser parts can play."""
    return (path.suffix.lower() in (".mp4", ".m4v", ".mov") and media.video == "h264" and media.simple
            and media.audio in ("aac", "mp3", ""))


def read_peaks(file: Path) -> bytes:
    """The loudest moment of every fiftieth of a second, as the square root of it: quiet sounds keep their detail."""
    step, out = _READ // PEAKS, bytearray()
    with file.open("rb") as sound:
        while data := sound.read(step * 2 * 4096):
            samples = array.array("h", data[:len(data) // 2 * 2])
            for i in range(0, len(samples), step):
                part = samples[i:i + step]
                out.append(round(255 * math.sqrt(min(1, max(max(part), -min(part)) / 32767))))
    return bytes(out)


class Library:
    def __init__(self):
        self._sources: dict[str, Source] = {}
        self._server = None
        self._quick, self._slow = queue.Queue(), queue.Queue()
        self._lock = threading.Lock()

    def find(self, source_id) -> Source:
        if source_id not in self._sources:
            raise DownloadError("That video isn’t open any more. Add it again.")
        return self._sources[source_id]

    def views(self) -> list[dict]:
        return [source.view() for source in list(self._sources.values())]

    def open(self, path: Path) -> Source:
        path = Path(path)
        with self._lock:
            found = next((s for s in self._sources.values() if s.path == path and s.stamp == stamp(path)), None)
            if found:
                return found
            if not path.is_file():
                raise DownloadError(MISSING.format(path.name))
            media = encoder.inspect(path)
            if not media.video or media.duration < .1:
                raise DownloadError(f"“{path.name}” isn’t a video Framekeep can edit.")
            if not self._server:
                self._server = MediaServer(self._file)
                for jobs in (self._quick, self._slow):
                    threading.Thread(target=self._work, args=(jobs,), daemon=True).start()
            name = secrets.token_hex(8)
            source = Source(name, path, media, stamp(path), f"{self._server.address}/{name}", plays_in_window(path, media))
            self._sources[name] = source
        self._quick.put((source, self._make_stills))
        self._quick.put((source, self._make_peaks))
        if not source.playable:
            self.make_copy(source)
        return source

    def make_copy(self, source: Source) -> None:
        if source.copying is None and not source.problem:
            source.playable, source.copying = False, 0.0
            self._slow.put((source, self._make_copy))

    def stop(self) -> None:
        for source in list(self._sources.values()):
            source.stop.set()

    def _file(self, source_id, what):
        source = self._sources.get(source_id)
        if not source:
            return None
        if what == "video" and source.playable:
            copy = source.work / "copy.mp4"
            return (copy if source.copying is not None else source.path), "video/mp4"
        return {"stills": (source.work / "stills.jpg", "image/jpeg"), "peaks": (source.work / "peaks", "application/octet-stream")}.get(what)

    def _work(self, jobs):
        while True:
            source, make = jobs.get()
            if source.stop.is_set():
                continue
            try:
                source.work.mkdir(parents=True, exist_ok=True)
                make(source)
            except proc.Cancelled:
                pass
            except Exception:
                traceback.print_exc()
                self._give_up(source, make)

    def _give_up(self, source, make):
        """Pictures and sound waves can be missed. Without a copy there's nothing to look at."""
        if make == self._make_stills:
            source.stills = {}
        elif make == self._make_peaks:
            source.peaks = True
        else:
            source.problem = f"“{source.path.name}” can’t be shown here, but its clips can still be saved."

    def _run(self, source, args, on_progress=lambda fraction: None):
        result = encoder.encode([paths.FFMPEG, *encoder.START, *args], source.work, source.media.duration, on_progress, source.stop)
        if result.code:
            raise OSError(result.stderr[-400:])

    def _make_stills(self, source):
        """One sheet with little pictures from all through the video."""
        media = source.media
        step = max(media.duration / STILLS, .25)
        count = max(1, min(STILLS, math.ceil(media.duration / step)))
        width = max(2, 2 * round(STILL_HEIGHT * media.shown[0] / media.shown[1] / 2))
        # Between the full pictures of a long video there's too much to read, and they're close enough.
        sparse = ["-skip_frame", "nokey"] if media.duration > 90 else []
        self._run(source, [*sparse, "-threads", encoder.CPU_THREADS, *encoder.SAFE_INPUT, "-i", source.path, "-map", "0:v:0", "-vf",
                           f"fps={1 / step:.6f}:start_time=0,scale={width}:{STILL_HEIGHT},setsar=1,tpad=stop={COLUMNS * 2}:stop_mode=clone,"
                           f"tile={COLUMNS}x{math.ceil(count / COLUMNS)}", "-frames:v", "1", "-q:v", "4", "stills.jpg"])
        source.stills = {"step": step, "count": count, "columns": COLUMNS, "width": width, "height": STILL_HEIGHT}

    def _make_peaks(self, source):
        if source.media.audio:
            self._run(source, ["-threads", encoder.CPU_THREADS, *encoder.SAFE_INPUT, "-i", source.path, "-map", "0:a:0", "-vn",
                               "-af", f"aresample={_READ}:async=1:first_pts=0", "-ac", "1", "-f", "s16le", "sound.raw"])
            raw = source.work / "sound.raw"
            (source.work / "peaks").write_bytes(read_peaks(raw))
            raw.unlink()
        else:
            (source.work / "peaks").write_bytes(b"")
        source.peaks = True

    def _make_copy(self, source):
        def on_progress(fraction):
            source.copying = fraction

        short = min(COPY_HEIGHT, min(source.media.shown))
        size = f"-2:{short}" if source.media.shown[0] >= source.media.shown[1] else f"{short}:-2"
        for gpu in ([True, False] if encoder.gpu_available() else [False]):
            try:
                # A full picture twice a second, so that moving about in it is instant.
                self._run(source, [
                    *(["-hwaccel", system.GPU_DECODER] if gpu else ["-threads", encoder.CPU_THREADS]), *encoder.SAFE_INPUT, "-i", source.path,
                    "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"scale={size},setsar=1,format={'nv12' if gpu else 'yuv420p'}",
                    *(["-c:v", system.GPU_ENCODER, *system.GPU_OPTIONS] if gpu else
                      ["-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-threads", encoder.CPU_THREADS]),
                    "-g", max(1, round((source.media.fps or 30) / 2)), "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-movflags", "+faststart",
                    "-y", "making.mp4"], on_progress)
                break
            except OSError:
                if not gpu:
                    raise
        (source.work / "making.mp4").replace(source.work / "copy.mp4")
        source.copying, source.playable = 1.0, True


def videos_in(folder: Path) -> list[Path]:
    """The videos in the folder that downloads are saved to, the newest first."""
    found = []
    with contextlib.suppress(OSError):
        for path in folder.iterdir():
            with contextlib.suppress(OSError):
                if path.suffix.lower().lstrip(".") in KINDS and " - unfinished " not in path.name and path.is_file():
                    found.append((path.stat().st_mtime, path))
    return [path for _, path in sorted(found, key=lambda item: item[0], reverse=True)]


def recent(folder: Path, limit: int = 12) -> list[Path]:
    return videos_in(folder)[:limit]


def still_of(path: Path, media: encoder.Media, out: Path) -> bytes:
    """One picture from a little way into a video, to know it by."""
    out.parent.mkdir(parents=True, exist_ok=True)
    result = proc.run_steady([paths.FFMPEG, *encoder.START, "-ss", f"{min(media.duration * .1, 20):.2f}", *encoder.SAFE_INPUT, "-i", path,
                              "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=400:-2,setsar=1", "-q:v", "4", out], timeout=60, low_priority=True)
    if result.code:
        return b""
    data = out.read_bytes()
    out.unlink()
    return data
