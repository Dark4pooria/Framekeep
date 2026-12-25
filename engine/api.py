"""What the interface can ask for. Every answer is {"ok": ..., "data" or "error": ...}."""
import base64
import functools
import json
import os
import shutil
import tempfile
import threading
import time
import traceback
from pathlib import Path

from . import VERSION, downloader, editing, encoder, jobs, library, paths, session, settings, system, thumbs, updates
from .sites import ACCOUNTS, DownloadError, in_words, parse_link, site_of


CLIP = ("start", "end", "volume", "fade_in", "fade_out")  # what the timeline says of a clip, besides its video


def _answer(method):
    @functools.wraps(method)
    def wrapped(self, *args):
        try:
            return {"ok": True, "data": method(self, *args)}
        except DownloadError as e:
            return {"ok": False, "error": {"code": e.code, "message": str(e)}}
        except Exception as e:
            traceback.print_exc()
            return {"ok": False, "error": {"code": "error", "message": in_words(e)}}
    return wrapped


class Api:
    def __init__(self):
        # Underscored names stay out of the interface's reach.
        self._queue = jobs.Queue()
        self._found = {}  # video ID -> (time, info), for the last few links
        self._lookup = threading.Event()
        self._library = library.Library()
        self._recent = {}  # key -> (path, what's in it)
        self._window = None
        self._signin = None  # the signin module, when running in the real window
        self._version = None
        self._sites = None
        self._updating = False
        self._update = None  # what updating Framekeep itself is doing now
        threading.Thread(target=updates.wipe, daemon=True).start()
        self._account_changes = 0  # lets the interface tell a finished sign-in from a closed window

    @_answer
    def start(self):
        return {"settings": settings.load(), "app_version": VERSION, "mac": system.MAC}

    @_answer
    def about(self):
        """Slower facts, asked for after the window is up."""
        if self._version is None:
            self._version = downloader.downloader_version()
        return {"downloader": self._version, "gpu": encoder.gpu_available()}

    @_answer
    def state(self):
        return {"jobs": [j.view() for j in list(self._queue.jobs.values())],
                "signed_in": {key: session.signed_in(site) for key, site in ACCOUNTS.items()},
                "signing_in": bool(self._signin and self._signin.is_open()), "updating": self._updating, "update": self._update,
                "account_changes": self._account_changes}

    @_answer
    def folder_facts(self):
        """How much room there is where videos are saved, and how many are there."""
        folder = Path(settings.load()["folder"])
        try:
            free = shutil.disk_usage(folder).free
        except OSError:  # a network folder that's away
            free = None
        return {"free": free, "videos": len(library.videos_in(folder))}

    @_answer
    def clipboard(self):
        return system.clipboard_text().strip()

    @_answer
    def look_up(self, link, item=0):
        self._lookup.set()  # a newer link replaces one still being looked up
        self._lookup = cancel = threading.Event()
        url, item = parse_link(link), int(item)
        video_id = f"{item}|{url}"
        found_at, info = self._found.get(video_id, (0, None))
        if time.time() - found_at > jobs.LINKS_EXPIRE / 2:
            paths.JOBS_DIR.mkdir(parents=True, exist_ok=True)
            folder = Path(tempfile.mkdtemp(prefix="lookup-", dir=paths.JOBS_DIR))
            try:
                info = downloader.probe(url, item, folder, cancel)
            except downloader.proc.Cancelled:
                raise DownloadError("Replaced by a newer link.", "replaced") from None
            finally:
                shutil.rmtree(folder, ignore_errors=True)
            self._found[video_id] = (time.time(), info)
            while len(self._found) > 12:
                del self._found[next(iter(self._found))]
        site = site_of(url)
        about = {"id": video_id, "site": site.key, "site_name": site.name, "title": info.get("title") or "Untitled",
                 "channel": info.get("channel") or info.get("uploader") or ""}
        if "entries" in info:
            return {**about, "entries": info["entries"][:downloader.LIST_LIMIT],
                    "more": len(info["entries"]) > downloader.LIST_LIMIT}
        tracks, qualities = downloader.list_tracks(info), downloader.list_qualities(info)
        shape = downloader.pick_formats(info, 1080, False)[0] if qualities else {}

        def size(formats):
            return downloader.download_size(formats, info["duration"])

        return {**about, "duration": info["duration"], "width": shape.get("width") or 0, "height": shape.get("height") or 0,
                "tracks": tracks, "sound": size(downloader.pick_sound(info)) if downloader.has_sound(info) else None,
                "qualities": [{"height": q, "bytes": size(downloader.pick_formats(info, q, False)),
                               "bytes_burning": size(downloader.pick_formats(info, q, True))} for q in qualities]}

    @_answer
    def picture(self, video_id):
        return thumbs.best(self._found[video_id][1], video_id.split("|", 1)[1])

    @_answer
    def sites(self):
        """Every site the installed downloader can read."""
        if self._sites is None:
            self._sites = downloader.known_sites()
        return self._sites

    @_answer
    def download(self, video_id, track_key, quality, size, position, sound_only):
        found_at, info = self._found[video_id]
        track = None
        if track_key and not sound_only:
            track = next(t for t in downloader.list_tracks(info) if t["key"] == track_key)
        saved = settings.save(size=size, position=position,
                              **({"language": track["key"].split("-")[0], "kind": track["kind"]} if track else {}))
        item, url = video_id.split("|", 1)
        return self._queue.add(
            video_id=video_id, url=url, item=int(item), title=info.get("title") or "Untitled", track=track,
            sound_only=bool(sound_only), quality=int(quality), size=saved["size"], position=saved["position"],
            folder=Path(saved["folder"]), info=info, info_time=found_at).view()

    @_answer
    def cancel(self, job_id):
        self._queue.stop(int(job_id))

    @_answer
    def retry(self, job_id):
        self._queue.retry(int(job_id), Path(settings.load()["folder"]))

    @_answer
    def remove(self, job_id):
        self._queue.remove(int(job_id))

    @_answer
    def play(self, job_id):
        system.open_file(self._finished(job_id))

    @_answer
    def show_in_folder(self, job_id):
        system.show_file(self._finished(job_id))

    def _finished(self, job_id) -> Path:
        path = self._queue.jobs[int(job_id)].output
        if not path or not path.is_file():
            raise DownloadError("That file has been moved or deleted.")
        return path

    # The editor

    @_answer
    def choose_videos(self):
        import webview
        kinds = ";".join(f"*.{kind}" for kind in library.KINDS)
        chosen = self._window and self._window.create_file_dialog(
            webview.FileDialog.OPEN, directory=settings.load()["folder"], allow_multiple=True, file_types=(f"Videos ({kinds})",))
        return self._open(chosen or ())

    def _open(self, files) -> dict:
        """Open what can be opened, and say what was wrong with the rest."""
        opened, problems = [], []
        for file in files:
            try:
                opened.append(self._library.open(Path(file)).view())
            except DownloadError as e:
                problems.append(str(e))
        return {"opened": opened, "problems": problems}

    @_answer
    def open_finished(self, job_id):
        return self._open([self._finished(job_id)])

    @_answer
    def recent_videos(self):
        """The newest videos in the folder that downloads are saved to."""
        found = library.recent(Path(settings.load()["folder"]))
        self._recent = {str(i): path for i, path in enumerate(found)}
        return [{"key": key, "name": path.stem} for key, path in self._recent.items()]

    @_answer
    def recent_picture(self, key):
        path = self._recent[key]
        media = encoder.inspect(path)
        picture = library.still_of(path, media, paths.JOBS_DIR / "editor" / f"recent-{int(key)}.jpg") if media.video else b""
        return {"duration": media.duration, "picture": f"data:image/jpeg;base64,{base64.b64encode(picture).decode()}" if picture else ""}

    @_answer
    def open_recent(self, key):
        return self._open([self._recent[key]])

    @_answer
    def open_videos(self):
        return self._library.views()

    @_answer
    def make_copy(self, source_id):
        """For a video that turns out not to play in the window."""
        self._library.make_copy(self._library.find(source_id))

    @_answer
    def keep_edit(self, clips, name):
        """Remember the timeline, so that it's still there after a crash or the next day."""
        kept = [{**{key: clip[key] for key in CLIP}, "path": str(self._library.find(clip["source"]).path)} for clip in clips]
        paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
        new = paths.EDIT_FILE.with_suffix(".new")
        new.write_text(json.dumps({"name": str(name), "clips": kept}, ensure_ascii=False), encoding="utf-8")
        os.replace(new, paths.EDIT_FILE)

    @_answer
    def last_edit(self):
        try:
            kept = json.loads(paths.EDIT_FILE.read_text(encoding="utf-8"))
            wanted = [(str(clip["path"]), {key: float(clip[key]) for key in CLIP}) for clip in kept["clips"]]
            name = str(kept["name"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        found = self._open(dict.fromkeys(path for path, _ in wanted))
        ids = {view["file"]: view["id"] for view in found["opened"]}
        return {**found, "name": name, "clips": [{**clip, "source": ids[path]} for path, clip in wanted if path in ids]}

    @_answer
    def save_edit(self, clips, quality, name):
        return self._queue.add_edit(clips=editing.read_clips(clips, self._library.find), quality=int(quality),
                                    title=" ".join(str(name).split()) or "My video", folder=Path(settings.load()["folder"])).view()

    def _dropped(self, event):
        """Files dragged into the window. Only Python gets to see where they are."""
        files = [file["pywebviewFullPath"] for file in event["dataTransfer"]["files"] if file.get("pywebviewFullPath")]
        self._window.run_js(f"editor.dropped({json.dumps(self._open(files))})")

    @_answer
    def choose_folder(self):
        import webview
        current = settings.load()["folder"]
        chosen = self._window and self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=current)
        return settings.save(folder=chosen[0])["folder"] if chosen else current

    @_answer
    def set_usual_quality(self, quality):
        return settings.save(quality=int(quality))["quality"]

    @_answer
    def sign_in(self, site_key):
        if not self._signin:
            raise DownloadError("Signing in only works in the app window.")
        self._signin.open_window(ACCOUNTS[site_key], self._account_changed)

    @_answer
    def sign_out(self, site_key):
        session.clear(ACCOUNTS[site_key])
        self._account_changed()

    def _account_changed(self):
        """What a site offers depends on the account, so look every link up again."""
        self._found = {video_id: (0, info) for video_id, (_, info) in self._found.items()}
        self._account_changes += 1

    @_answer
    def update_downloader(self):
        if self._queue.busy():
            raise DownloadError("Wait for the current downloads to finish, then update.")
        self._updating = True
        try:
            self._version, self._sites = downloader.update_downloader(), None
        finally:
            self._updating = False
        return self._version

    @_answer
    def update_app(self):
        """If there's a newer Framekeep, get it, close, and let it take this one's place. It then opens by itself."""
        if not paths.FROZEN:
            raise DownloadError("This copy runs from its source code, so it can’t replace itself.")
        if self._update:
            raise DownloadError("An update is already on its way.")
        if self._queue.busy():
            raise DownloadError("Wait for the current downloads to finish, then look for updates.")
        self._update = {"step": "looking"}
        try:
            release = updates.latest()
            if not release:
                return None

            def step(name, progress=None):
                self._update = {"step": name, "version": release.version, "progress": progress}

            step("downloading", 0)
            file = updates.download(release, lambda part: step("downloading", part))
            step("ready")
            while self._queue.busy():  # one was started in the meantime
                time.sleep(0.5)
            step("installing")
            system.install_update(file, paths.APP_DIR)
            if system.MAC:  # where this doesn't ask whether to stop, so app.py's closing() isn't heard
                self._signin.close()  # the app only ends with its last window
            self._window.destroy()
            return release.version
        finally:
            self._update = None
