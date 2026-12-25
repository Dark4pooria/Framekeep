"""The queue: one download and one burn-in at a time, so the next video can
download while the current one is being burned in. Edits wait for their turn among the burn-ins."""
import contextlib
import itertools
import json
import queue
import re
import shutil
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from . import downloader, editing, encoder, paths, proc, subtitles, system
from .sites import YOUTUBE, DownloadError, Site, in_words, site_of

LINKS_EXPIRE = 60 * 60  # download links last two hours on BiliBili, six on YouTube; refresh well before
ACTIVE = {"waiting", "downloading", "ready", "burning"}
TRY_AGAIN = {"refused", "network", "tool"}  # problems that new links can solve
YOUTUBE_TRIES = 5  # about one in five of its links is refused after the first megabyte
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"{d}{n}" for d in ("COM", "LPT") for n in range(1, 10))}


def time_left(job) -> float | None:
    """Seconds until the step it's at is done, or None while that's anyone's guess."""
    part = job.progress
    if not part:
        return None
    if job.state == "downloading":
        got, speed = sum(file["got"] for file in job.parts), job.speed  # read once, as the download clears it at any moment
        return got * (1 - part) / part / speed if speed and got else None
    spent = time.monotonic() - job.began
    return spent * (1 - part) / part if job.state == "burning" and spent > 2 else None


NAME_SIZE = 230  # bytes: a Mac allows 255, and " - unfinished 12.mp4" needs some


def file_name(title: str, language: str | None) -> str:
    """A name Windows and macOS accept, built from the video's title."""
    def clean(text, letters, size):
        text = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]', " ", text)
        return " ".join(text.split())[:letters].encode(errors="ignore")[:size].decode(errors="ignore")

    ending = f" [{clean(language, 40, 80)}]" if language else ""
    stem = clean(title, 120, NAME_SIZE - len(ending.encode())).strip(" .") or "Video"
    if stem.split(".")[0].upper() in RESERVED:
        stem = "_" + stem
    return stem + ending


def move_into_place(part: Path, folder: Path, stem: str, kind: str = "mp4") -> Path:
    """Rename without ever replacing a file that's already there."""
    for n in itertools.count(1):
        target = folder / (f"{stem}.{kind}" if n == 1 else f"{stem} ({n}).{kind}")
        try:
            target.touch(exist_ok=False)  # claims the name, as a Mac would rename over another file without a word
        except FileExistsError:
            continue
        try:
            return part.replace(target)
        except OSError:
            target.unlink(missing_ok=True)
            raise


@dataclass
class Job:
    id: int
    video_id: str  # what the interface knows the video by
    url: str
    item: int  # which one, for a link with several
    title: str
    sound_only: bool
    track: dict | None
    quality: int
    size: str
    position: str
    folder: Path
    info: dict | None
    info_time: float
    state: str = "waiting"
    progress: float | None = None
    speed: float | None = None
    held: bool = False  # the site makes every downloader wait a few seconds before some videos
    parts: list = field(default_factory=list)  # each file it downloads: what kind, how far, and its size
    length: float = 0  # seconds of video
    began: float = 0  # when it started on the step it's at
    saved: int = 0  # bytes, once it is
    error: str = ""
    error_code: str = ""
    output: Path | None = None
    used_gpu: bool | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    files: list = field(default_factory=list)
    cues: list = field(default_factory=list)
    formats: list = field(default_factory=list)

    @property
    def work(self) -> Path:
        return paths.JOBS_DIR / str(self.id)

    @property
    def site(self) -> Site:
        return site_of(self.url)

    def view(self) -> dict:
        return {"id": self.id, "video_id": self.video_id, "site": self.site.key, "site_name": self.site.name,
                "title": self.title, "quality": self.quality, "sound_only": self.sound_only,
                "language": self.track["name"] if self.track else None, "state": self.state,
                "progress": self.progress, "speed": self.speed, "held": self.held, "error": self.error, "error_code": self.error_code,
                "converting": self.used_gpu is not None or self.sound_only, "link": self.url, "folder": str(self.folder),
                "length": self.length, "size": self.saved, "left": time_left(self), "parts": self.parts,
                "has_subtitles": bool(self.cues), "text_size": self.size, "position": self.position,
                "file": self.output.name if self.output else None, "gpu": self.used_gpu}


@dataclass
class EditJob:
    """What's on the editor's timeline, to be saved as one video."""
    id: int
    title: str
    clips: list
    quality: int  # the length of the short side, or 0 to keep it
    folder: Path
    state: str = "ready"
    progress: float | None = None
    began: float = 0
    saved: int = 0
    error: str = ""
    error_code: str = ""
    output: Path | None = None
    used_gpu: bool | None = None
    cancel: threading.Event = field(default_factory=threading.Event)

    work = Job.work

    def view(self) -> dict:
        shape = editing.shape_of(self.clips, self.quality)
        return {"id": self.id, "video_id": f"edit {self.id}", "edited": True, "title": self.title, "quality": min(shape.width, shape.height),
                "state": self.state, "progress": self.progress, "error": self.error, "error_code": self.error_code,
                "folder": str(self.folder), "length": sum(clip.length for clip in self.clips), "size": self.saved, "left": time_left(self),
                "file": self.output.name if self.output else None, "gpu": self.used_gpu}


class Queue:
    def __init__(self):
        self.jobs: dict[int, Job] = {}
        self._ids = itertools.count(1)
        self._download, self._burn = queue.Queue(), queue.Queue()
        self.wipe()  # anything left over from a crash
        for source, step in ((self._download, self._do_download), (self._burn, self._do_burn)):
            threading.Thread(target=self._work, args=(source, step), daemon=True).start()

    @staticmethod
    def wipe() -> None:
        """Delete every temporary file, including any copy of the sign-in."""
        shutil.rmtree(paths.JOBS_DIR, ignore_errors=True)

    def add(self, **details) -> Job:
        job = Job(id=next(self._ids), length=(details["info"] or {}).get("duration") or 0, **details)
        self.jobs[job.id] = job
        self._download.put(job)
        return job

    def add_edit(self, **details) -> EditJob:
        job = EditJob(id=next(self._ids), **details)
        self.jobs[job.id] = job
        self._burn.put(job)
        return job

    def retry(self, job_id: int, folder: Path) -> None:
        job = self.jobs[job_id]
        if job.state in ("failed", "cancelled"):
            job.folder = folder
            if isinstance(job, Job):
                job.parts = []
            job.cancel = threading.Event()
            edited = isinstance(job, EditJob)
            job.state, job.error, job.error_code, job.progress = "ready" if edited else "waiting", "", "", None
            job.used_gpu = None
            (self._burn if edited else self._download).put(job)

    def stop(self, job_id: int) -> None:
        job = self.jobs[job_id]
        job.cancel.set()
        if job.state in ("waiting", "ready"):  # nothing is running for it, so nothing else would notice
            self._end(job, "cancelled")

    def remove(self, job_id: int) -> None:
        if self.jobs[job_id].state not in ACTIVE:
            del self.jobs[job_id]

    def stop_all(self) -> None:
        for job in list(self.jobs.values()):
            if job.state in ACTIVE:
                self.stop(job.id)

    def busy(self) -> bool:
        return any(j.state in ACTIVE for j in list(self.jobs.values()))

    def _end(self, job, state, error="", code=""):
        shutil.rmtree(job.work, ignore_errors=True)
        if isinstance(job, Job):
            job.files, job.cues, job.speed, job.held = [], [], None, False
        job.progress = None
        if state == "done":
            with contextlib.suppress(OSError):
                job.saved = job.output.stat().st_size
        job.error, job.error_code, job.state = error, code, state

    def _work(self, source, step):
        while True:
            job = source.get()
            if job.state not in ("waiting", "ready"):  # cancelled while it was in line
                continue
            try:
                step(job)
            except proc.Cancelled:
                self._end(job, "cancelled")
            except DownloadError as e:
                self._end(job, "failed", str(e), e.code)
            except Exception as e:
                traceback.print_exc()
                self._end(job, "failed", in_words(e), "error")

    def _do_download(self, job):
        job.state, job.progress = "downloading", None
        shutil.rmtree(job.work, ignore_errors=True)
        job.work.mkdir(parents=True)
        whole = False
        for attempt in itertools.count(1):
            try:
                self._fetch(job, whole)
                break
            except DownloadError as e:
                refused = e.code == "refused"
                if e.code not in TRY_AGAIN or attempt >= (YOUTUBE_TRIES if refused and job.site is YOUTUBE else 2):
                    raise
                whole = not refused
                job.info = job.progress = job.speed = None  # start again with new links
                job.parts = []
        job.progress, job.speed, job.held = None, None, False
        if job.cancel.is_set():
            raise proc.Cancelled()
        job.state = "ready"
        self._burn.put(job)

    def _fetch(self, job, whole=False):
        """The subtitles and the video, as the site sends them."""
        if not job.info or time.time() - job.info_time > LINKS_EXPIRE:
            job.info, job.info_time = downloader.probe(job.url, job.item, job.work, job.cancel), time.time()
        job.formats = (downloader.pick_sound(job.info) if job.sound_only
                       else downloader.pick_formats(job.info, job.quality, burning=bool(job.track)))
        # Subtitles first: if they can't be had, say so before a long download.
        if job.track and not job.cues:
            info_file = job.work / "info.json"
            info_file.write_text(json.dumps(job.info), encoding="utf-8")
            job.cues = downloader.fetch_subtitles(info_file, job.track, job.work, job.site, job.cancel)
            if not job.cues:
                raise DownloadError(f"The {job.track['name']} subtitles are empty. Pick another language.")

        kinds = ["sound"] if job.sound_only else ["video", "sound"] if len(job.formats) > 1 else ["both"]

        def show(fraction, speed, held, files):
            job.progress, job.speed, job.held = fraction, speed, held
            job.parts = [{"kind": kind, **file} for kind, file in zip(kinds, files)]

        job.files = downloader.fetch_media(job.info, job.formats, job.work, job.site, show, job.cancel, whole)

    def _do_burn(self, job):
        job.state, job.progress, job.began = "burning", 0.0, time.monotonic()
        if isinstance(job, EditJob):
            return self._make_edit(job)
        found = encoder.inspect(job.files[0])
        sound = encoder.inspect(job.files[1]) if len(job.files) > 1 else found
        if not (sound.audio if job.sound_only else found.video):
            raise DownloadError(f"What {job.site.name} sent isn’t a {'sound' if job.sound_only else 'video'} file "
                                "Framekeep can read. Try another quality.")
        job.folder.mkdir(parents=True, exist_ok=True)
        stem = file_name(job.title, job.track["name"] if job.track else None)
        kind = "mp3" if job.sound_only else "mp4"
        part = job.folder / f"{stem} - unfinished {job.id}.{kind}"
        try:
            (self._make_sound if job.sound_only else self._make_video)(job, found, sound, part)
            job.output = move_into_place(part, job.folder, stem, kind)
        finally:
            part.unlink(missing_ok=True)
        self._end(job, "done")

    def _encode(self, job, args, duration) -> proc.Result:
        def on_progress(fraction):
            job.progress = fraction

        return encoder.encode(args, job.work, duration or job.info.get("duration") or 0, on_progress, job.cancel)

    def _make_sound(self, job, found, sound, part):
        result = self._encode(job, encoder.sound_args(
            job.files[-1], part, copy=sound.audio == "mp3", title=job.title,
            artist=job.info.get("artist") or job.info.get("uploader") or ""), sound.duration)
        if result.code:
            raise DownloadError(self._encode_error(result.stderr))

    def _make_video(self, job, found, sound, part):
        if job.track:
            (job.work / "subs.ass").write_text(
                subtitles.to_ass(job.cues, found.width, found.height, job.size, job.position), encoding="utf-8")
        copy_video = not job.track and found.video == "h264" and found.simple
        gpu = not copy_video and encoder.gpu_available()
        kbps = job.formats[0].get("vbr") or job.formats[0].get("tbr") or 0
        if not kbps and found.duration:
            kbps = job.files[0].stat().st_size / 125 / found.duration
        for attempt_gpu in ([True, False] if gpu else [False]):
            job.progress, job.began = 0.0, time.monotonic()  # a second try starts from nothing
            job.used_gpu = None if copy_video else attempt_gpu
            args = encoder.build_args(job.files, part, subtitles="subs.ass" if job.track else None,
                                      copy_video=copy_video, copy_audio=sound.audio == "aac", gpu=attempt_gpu,
                                      source_kbps=kbps, odd_size=bool(found.width % 2 or found.height % 2),
                                      # A looping clip can come with a whole song. Stop when the picture does.
                                      stop_at=found.duration if 0 < found.duration * 1.5 < sound.duration else 0)
            result = self._encode(job, args, found.duration)
            if result.code == 0:
                return
        raise DownloadError(self._encode_error(result.stderr))

    def _make_edit(self, job):
        def on_progress(fraction):
            job.progress = fraction

        job.folder.mkdir(parents=True, exist_ok=True)
        stem = file_name(job.title, None)
        part = job.folder / f"{stem} - unfinished {job.id}.mp4"
        whole = editing.picture_untouched(job.clips, job.quality)
        try:
            for gpu in ([True, False] if not whole and encoder.gpu_available() else [False]):
                job.progress, job.began = 0.0, time.monotonic()
                job.used_gpu = None if whole else gpu
                shutil.rmtree(job.work, ignore_errors=True)
                job.work.mkdir(parents=True)
                result = editing.make(job.clips, job.quality, job.title, job.work, part, on_progress, job.cancel, gpu)
                if result.code == 0:
                    break
            else:
                raise DownloadError(self._encode_error(result.stderr))
            job.output = move_into_place(part, job.folder, stem)
        finally:
            part.unlink(missing_ok=True)
        self._end(job, "done")

    @staticmethod
    def _encode_error(stderr):
        if "no space left" in stderr.lower():
            return "The disk is full. Free some space and try again."
        if re.search("permission denied|operation not permitted", stderr, re.I):
            return f"{system.NAME} won’t let Framekeep save in that folder. Choose another folder and try again."
        last = (stderr.strip().splitlines() or ["no details"])[-1][:200]
        return f"The file couldn’t be saved. (Details: {last})"
