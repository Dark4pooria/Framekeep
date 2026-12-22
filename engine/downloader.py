"""Looking up and downloading videos, through yt-dlp."""
import contextlib
import json
import math
import os
import re
import shutil
import urllib.parse
from pathlib import Path

from . import meter, paths, proc, session, subtitles, system
from .meter import Meter
from .sites import BILIBILI, YOUTUBE, DownloadError, Site, host_of, parse_link, site_of

LADDER = [144, 240, 360, 480, 720, 1080, 1440, 2160]  # H.264 tops out around 4K
LIST_LIMIT = 200  # how many videos of a channel or playlist are shown
AT_ONCE = 8  # pieces of one video fetched at the same time
PIECE = 5 * 2**20  # bytes
_YOUTUBE_FILES = "googlevideo.com"  # the servers YouTube keeps its videos on
_SOUND_TYPES = {"mp3", "m4a", "aac", "ogg", "opus", "oga", "flac", "wav", "weba", "wma", "aiff", "alac"}
_SUBTITLE_TYPES = {"srt", "vtt", "ttml", "dfxp", "ass", "ssa", "srv1", "srv2", "srv3", "tt"}
_NOT_SUBTITLES = {"live_chat", "danmaku", "comments", "rechat"}  # viewers' messages
_TWO_LETTERS = {"eng": "en", "spa": "es", "fra": "fr", "fre": "fr", "deu": "de", "ger": "de", "ita": "it", "por": "pt",
                "jpn": "ja", "kor": "ko", "zho": "zh", "chi": "zh", "rus": "ru", "ara": "ar", "hin": "hi", "tur": "tr",
                "nld": "nl", "dut": "nl", "pol": "pl", "fas": "fa", "per": "fa", "iw": "he"}
_FORMAT_FIELDS = {"url", "ext", "format_id", "protocol", "vcodec", "acodec", "width", "height", "fps", "tbr", "vbr", "abr",
                  "filesize", "filesize_approx", "http_headers", "cookies", "manifest_url", "fragments",
                  "fragment_base_url", "downloader_options", "dynamic_range", "has_drm", "resolution", "format_note"}


def _base_args() -> list:
    # Ignore config files and plugins from elsewhere on the computer: either could run other code.
    return [paths.ytdlp(), "--ignore-config", "--no-plugin-dirs", "--no-playlist", "--no-cache-dir",
            "--encoding", "utf-8", "--no-colors", "--socket-timeout", "20",
            "--js-runtimes", f"deno:{paths.DENO}", "--ffmpeg-location", paths.BIN_DIR]


ERRORS = [
    (r"cookies are no longer valid", "Your {site} sign-in has expired. Sign in again.", "signin"),
    (r"unsupported url|no (video|media|formats?)( could be| were)? found|no video in this|there.s no video",
     "There’s no video Framekeep can find at that link. If one plays there, the site may not be supported.", "link"),
    (r"confirm you.{1,3}re not a bot|login_required", "{site} wants you to sign in before it will share this video.",
     "signin"),
    (r"only available for registered users|authentication is required|log.?in (is )?required|only works when logged.in"
     r"|need to log.?in|must be logged|empty media response|requires? (a )?(login|log in|account)|please log in",
     "{site} wants you to sign in before it will share this video.", "signin"),
    (r"confirm your age|age.restricted|inappropriate for some users",
     "This video is age-restricted. Sign in with an account that can watch it.", "signin"),
    (r"members.only|join this channel|subscribers? only|only available to (subscribers|premium)",
     "This video is for paying members only.", "error"),
    (r"video.password|protected by a password|password.protected", "This video needs a password, which Framekeep can’t give.", "error"),
    (r"private video|video is private", "This video is private.", "error"),
    (r"not (made this video )?available (in|from) your (country|location)|geo.?restrict",
     "This video isn’t available in your country.", "error"),
    (r"drm", "This video is copy-protected, so it can’t be downloaded.", "error"),
    (r"premieres in|will begin in|live event", "This video hasn’t been published yet. Try again once it’s out.", "error"),
    (r"video unavailable|has been removed|no longer available|been terminated|currently unavailable|(?<!\d) not found|HTTP Error 4(04|10)",
     "This video is unavailable. It may have been removed, or the link may be wrong.", "error"),
    (r"HTTP Error 429|too many requests", "{site} is limiting requests right now. Wait a few minutes, then try again.", "limit"),
    (r"getaddrinfo|nodename nor servname|timed out|connection (was )?(reset|refused|aborted)|unreachable|temporary failure",
     "Couldn’t reach {site}. Check the link and your internet connection, then try again.", "network"),
    (r"HTTP Error 403", "{site} refused the request. It may only allow its own player.", "refused"),
    (r"no space left", "The disk is full. Free some space and try again.", "error"),
]


def explain(stderr: str, site: Site) -> DownloadError:
    for pattern, message, code in ERRORS:
        if re.search(pattern, stderr, re.I):
            if code == "signin" and not site.signin_page:
                return DownloadError(f"{site.name} only shares this with people who are signed in, "
                                     "and Framekeep can’t sign in there.")
            if code == "signin" and session.signed_in(site):
                if "not a bot" in stderr:
                    message = "{site} refused this request even though you’re signed in. Wait a while, or sign in again."
                elif "registered users" in stderr:
                    message = "Your {site} account can’t watch this video. It may need Premium, or a fresh sign-in."
            return DownloadError(message.format(site=site.name), code)
    if site is BILIBILI and "'NoneType' object" in stderr:  # how yt-dlp reports a video that isn't there
        return DownloadError("BiliBili couldn’t find that video. It may have been removed.")
    line = next((l for l in stderr.splitlines() if l.startswith("ERROR:")), "")
    detail = re.sub(r"^ERROR:\s*(\[[^\]]*\]\s*)?(([\w-]{11}|\d+):\s*)?", "", line)
    detail = re.split(r"; please report|\. See +http|\(caused by", detail)[0].strip()[:160]
    return DownloadError(
        f"{site.name} couldn’t be read. Updating the downloader in Settings often fixes this."
        + (f" (Details: {detail})" if detail else ""), "tool")


def _run(args, folder, site: Site, signed=False, **kw) -> proc.Result:
    try:
        if signed:
            for again in (False, True):
                with session.cookie_args(folder, site, again) as cookies:
                    result = proc.run_steady([*_base_args(), *cookies, *args], cwd=folder, **kw)
                if not cookies.refused:
                    break
        else:
            result = proc.run_steady([*_base_args(), *args], cwd=folder, **kw)
    except FileNotFoundError:
        raise DownloadError("The downloader is missing from the app's bin folder. Put the whole app folder back.",
                           "tool") from None
    except TimeoutError:
        raise DownloadError(f"{site.name} took too long to answer. Try again.", "network") from None
    if result.crashed:
        raise DownloadError("The downloader crashed twice. Try again.", "tool")
    if result.code:
        raise explain(result.stderr, site)
    return result


def probe(url: str, item: int, folder: Path, cancel=None) -> dict:
    """Everything yt-dlp knows about one video. For a link with several, a list of them
    ({"entries": ...}) unless `item` says which one is wanted, counting from 1."""
    site = site_of(url)

    def ask(page, *options):
        answer = json.loads(_run(["-J", *options, "--", page], folder, site, signed=True, cancel=cancel,
                                 timeout=120).stdout)
        if not answer:
            raise DownloadError("There’s no video at that link.", "link")
        return answer

    if site is BILIBILI:
        info = _probe_bilibili(url, ask)
    else:
        one = ["--yes-playlist", "--playlist-items"]
        info = ask(url, *([*one, str(item)] if item else ["--flat-playlist", "--playlist-items", f"1:{LIST_LIMIT + 1}"]))
        if info.get("_type") == "playlist":
            entries = list(_entries(info, url))
            if not entries:
                raise DownloadError("There’s no video at that link.", "link")
            if len(entries) > 1 and not item:
                return {**info, "entries": entries}
            info = next((e for e in info["entries"] if e), {})
            if not info.get("formats"):  # only its address so far
                link, number = entries[0]["link"], entries[0]["item"]
                info = ask(link, *([*one, str(number)] if number else []))
                info = next((e for e in info["entries"] if e), {}) if info.get("_type") == "playlist" else info
    _tidy(info)
    if info.get("live_status") in ("is_live", "is_upcoming", "post_live") or info.get("is_live"):
        raise DownloadError("This is a live stream. It can be downloaded once the stream has ended "
                            f"and {site.name} has processed it.")
    if not list_qualities(info) and not _audio_formats(info):
        raise DownloadError(f"{site.name} didn’t offer a downloadable version of this video.", "tool")
    return info


def _entries(listing: dict, url: str):
    """The videos in a list, each with a link of its own, or its number in the list when it has none."""
    for number, entry in enumerate(listing.get("entries") or [], 1):
        if not entry:
            continue
        if entry.get("entries"):  # a list inside the list, such as a channel's tabs
            yield from _entries(entry, url)
            continue
        link, item = url, entry.get("playlist_index") or number
        if str(entry.get("_type") or "").startswith("url"):
            with contextlib.suppress(DownloadError):
                link, item = parse_link(entry.get("url") or ""), 0
        yield {"link": link, "item": item, "title": entry.get("title") or "", "duration": _seconds(entry)}


def _seconds(info: dict) -> int:
    with contextlib.suppress(TypeError, ValueError):
        return max(0, math.ceil(float(info.get("duration") or 0)))
    return 0


def _tidy(info: dict) -> None:
    if not info.get("formats") and info.get("url"):  # a site with a single version puts it at the top
        info["formats"] = [{k: v for k, v in info.items() if k in _FORMAT_FIELDS}]
    info["duration"] = _seconds(info)


def _probe_bilibili(url: str, ask) -> dict:
    """A video, or an episode with its series' name in the title. A series link means
    its first episode, which is what the website plays for it."""
    video_id = url.split("/en/", 1)[1]
    page = "https://www.bilibili.tv/en/{}".format
    series = ""
    if video_id.startswith("play/"):
        _, season, *episode = video_id.split("/")
        found = {}
        with contextlib.suppress(DownloadError) if episode else contextlib.nullcontext():
            found = ask(page(f"play/{season}"), "--flat-playlist", "--playlist-items", "1")
        series = found.get("title") or ""
        if not episode:
            if not found.get("entries"):
                raise DownloadError("BiliBili couldn’t find that series. It may have been removed.")
            video_id = f"play/{season}/{found['entries'][0]['id']}"
    info = ask(page(video_id))
    if series and series not in (info.get("title") or ""):
        info["title"] = f"{series} {info.get('title') or ''}".strip()
    for f in info.get("formats") or []:
        if (f.get("tbr") or 0) > 10_000:  # yt-dlp passes on bits where it means kilobits
            f["tbr"] /= 1000
    if not info.get("duration"):  # not given, but it follows from a format's size and bitrate
        info["duration"] = next((f["filesize"] / f["tbr"] / 125 for f in info.get("formats") or []
                                 if f.get("filesize") and f.get("tbr")), None)
    info["subtitles"] = info["automatic_captions"] = {}  # not wanted from this site
    return info


def list_tracks(info: dict) -> list[dict]:
    """Subtitle choices, one per language and kind: uploaded, then auto, then translated."""
    if info.get("extractor_key") != "Youtube":
        return _plain_tracks(info)
    uploaded, auto, translated = [], [], {}
    for key, entries in (info.get("subtitles") or {}).items():
        if key != "live_chat" and entries:
            uploaded.append({"key": key, "kind": "uploaded", "name": entries[0].get("name") or key})
    have = {t["key"].split("-")[0] for t in uploaded}
    spoken = (info.get("language") or "").split("-")[0]
    for key, entries in (info.get("automatic_captions") or {}).items():
        if not entries:
            continue
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(entries[0].get("url", "")).query)
        name = entries[0].get("name") or key
        source, target = query.get("lang", [""])[0], query.get("tlang", [""])[0]
        if key.endswith("-orig"):
            auto.append({"key": key, "kind": "auto", "name": name.removesuffix(" (Original)")})
        elif target and target != source and target not in have:
            # Translating real subtitles beats translating speech recognition, and
            # subtitles in the spoken language beat other ones.
            from_speech = query.get("kind", [""])[0] == "asr"
            rank = (from_speech, source.split("-")[0] != spoken, source != "en")
            if target not in translated or rank < translated[target][0]:
                translated[target] = (rank, {"key": key, "kind": "translated", "name": name.split(" from ")[0]})
    return (sorted(uploaded, key=_by_name) + sorted(auto, key=_by_name)
            + sorted((t for _, t in translated.values()), key=_by_name))


def _by_name(track: dict) -> str:
    return track["name"].casefold()


def _plain_tracks(info: dict) -> list[dict]:
    """The same for every other site, where languages come as bare codes."""
    out = []
    for group, kind in (("subtitles", "uploaded"), ("automatic_captions", "auto")):
        tracks = []
        for key, entries in (info.get(group) or {}).items():
            if key in _NOT_SUBTITLES or not any(e.get("ext") in _SUBTITLE_TYPES for e in entries or []):
                continue
            tracks.append({"key": key, "kind": "auto" if "auto" in key else kind, "listed": group == "subtitles",
                           "name": language_name(key) or entries[0].get("name") or key})
        out += sorted(tracks, key=_by_name)
    return out


def language_name(code: str) -> str:
    """The English name for a language code such as "pt-BR", or nothing if there is none."""
    code = re.sub(r"[-_]?x[-_]auto.*$", "", code).replace("_", "-")
    code = _TWO_LETTERS.get(code.lower(), code)
    if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,2}", code):
        return ""
    return system.language_name(code)


def _label(fmt: dict) -> int:
    """The quality name the site would use, so 1920x800 still counts as 1080p. 0 when it doesn't say."""
    w, h = fmt.get("width") or 0, fmt.get("height") or 0
    if not h:
        said = re.search(r"(?<!\d)(\d{3,4})p", f"{fmt.get('format_note')} {fmt.get('format_id')} {fmt.get('resolution')}")
        h = int(said[1]) if said else 0
    if not h:
        return 0
    target = max(min(w, h), round(max(w, h) * 9 / 16)) if w else h
    nearest = min([*LADDER, 4320], key=lambda step: abs(step - target))
    return nearest if abs(nearest - target) <= nearest * 0.06 else target


def _has_video(f: dict) -> bool:
    if f.get("vcodec") == "none" or f.get("protocol") == "mhtml" or f.get("ext") in ("mhtml", "jpg", "png", "webp", "gif"):
        return False
    return bool(f.get("height") or f.get("vcodec")) or f.get("ext") not in _SOUND_TYPES


def _video_formats(info: dict) -> list[dict]:
    """Usable formats, worst to best (yt-dlp's own order)."""
    usable = [f for f in info.get("formats") or [] if _has_video(f) and not f.get("has_drm") and _label(f) <= LADDER[-1]]
    usable = [f for f in usable if (f.get("dynamic_range") or "SDR") == "SDR"] or usable
    return [f for f in usable if _label(f)] or usable  # leave out unnamed ones unless that's all there is


def _audio_formats(info: dict) -> list[dict]:
    return [f for f in info.get("formats") or [] if not _has_video(f) and f.get("acodec") != "none"
            and f.get("protocol") != "mhtml" and not f.get("has_drm")
            and (f.get("acodec") or f.get("ext") in _SOUND_TYPES or f.get("vcodec") == "none")]


def list_qualities(info: dict) -> list[int]:
    return sorted({_label(f) for f in _video_formats(info)}, reverse=True)


def has_sound(info: dict) -> bool:
    return bool(_audio_formats(info)) or any(f.get("acodec") != "none" for f in _video_formats(info))


def download_size(formats: list[dict], duration: float = 0) -> int:
    """Bytes to download, or 0 when the site doesn't say. Not knowing only the sound's share is fine."""
    sizes = [f.get("filesize") or f.get("filesize_approx") or (f.get("tbr") or 0) * 125 * duration for f in formats]
    return round(sum(sizes)) if sizes[0] else 0


def pick_formats(info: dict, quality: int, burning: bool) -> list[dict]:
    """The video format, plus an audio format unless the video already has sound."""
    formats = _video_formats(info)
    best = max((_label(f) for f in formats if _label(f) <= quality), default=min(_label(f) for f in formats))
    choices = [f for f in formats if _label(f) == best]
    if not burning:  # H.264 can be copied straight into the MP4 with no encoding at all
        fastest = max(f.get("fps") or 0 for f in choices)
        choices = [f for f in choices if str(f.get("vcodec")).startswith(("avc", "h264"))
                   and (f.get("fps") or 0) >= fastest - 1] or choices
    video = choices[-1]
    if video.get("acodec") != "none":  # it has sound, or the site doesn't say it hasn't
        return [video]
    audio = _audio_formats(info)
    aac = [f for f in audio if str(f.get("acodec")).startswith(("mp4a", "aac"))]
    return [video, *(aac or audio)[-1:]]


def pick_sound(info: dict) -> list[dict]:
    """The best sound on its own, or else a small version of the video to take it from."""
    if audio := _audio_formats(info):
        return audio[-1:]
    formats = [f for f in _video_formats(info) if f.get("acodec") != "none"]
    return [next((f for f in formats if _label(f) >= 360), formats[-1])]


def fetch_subtitles(info_file: Path, track: dict, folder: Path, site: Site, cancel=None) -> list:
    """The cues of one subtitle track."""
    group = "--write-auto-subs" if track["kind"] != "uploaded" and not track.get("listed") else "--write-subs"
    youtube = site is YOUTUBE
    kind = ["--sub-format", "json3"] if youtube else ["--sub-format", "srt/vtt/best", "--convert-subs", "srt"]
    try:
        _run(["--load-info-json", info_file, "--skip-download", group, "--sub-langs", re.escape(track["key"]), *kind,
              "-o", "subs.%(ext)s"], folder, site, signed=True, cancel=cancel, timeout=120)
    except DownloadError as e:
        if e.code == "limit":
            raise DownloadError(f"{site.name} is limiting {track['name']} subtitles right now. Wait a few minutes and "
                               "retry, or pick a language that isn’t auto-translated.", "limit") from None
        raise
    file = next(Path(folder).glob("subs*.json3" if youtube else "subs*.srt"), None)
    if not file:
        raise DownloadError(f"{site.name} didn’t return the {track['name']} subtitles. Retry, or pick another language.",
                           "limit")
    text = file.read_text(encoding="utf-8-sig", errors="replace")
    return subtitles.parse_json3(json.loads(text)) if youtube else subtitles.parse_srt(text)


def in_pieces(f: dict) -> dict:
    """The same file as a list of pieces. YouTube holds every connection back, so one alone gets a fraction of what
    the internet connection can do, and several together most of it. Other sites send whole files at full speed."""
    size, url = f.get("filesize") or 0, f.get("url") or ""
    if (f.get("protocol") != "https" or size <= PIECE or "range=" in url
            or not f".{host_of(url)}".endswith("." + _YOUTUBE_FILES)):
        return f
    ranges = (f"{url}&range={start}-{min(start + PIECE, size) - 1}" for start in range(0, size, PIECE))
    return {**f, "protocol": "http_dash_segments", "fragments": [{"url": address} for address in ranges], "downloader_options": {}}


def fetch_media(info: dict, formats: list[dict], folder: Path, site: Site, show, cancel=None, whole=False) -> list[Path]:
    """Download these formats, the sound first: it's small, so if the site refuses, little time is lost.
    show: see Meter. whole: don't fetch any file in pieces."""
    # Renamed, so that the files' names are known in advance.
    named = [{**(f if whole else in_pieces(f)), "format_id": f"part{i}"} for i, f in enumerate(formats)]
    for left in folder.glob("part*"):  # by an attempt that failed: yt-dlp would carry on with it
        left.unlink()
    info_file = folder / "info.json"
    # Without the page's address, which yt-dlp would look up again by itself when a download fails.
    info_file.write_text(json.dumps({**info, "formats": named, "webpage_url": None}), encoding="utf-8")
    split = [n["protocol"] != f.get("protocol") for n, f in zip(named, formats)]
    _run(["--load-info-json", info_file, "-f", ",".join(f["format_id"] for f in reversed(named)), "-o", "%(format_id)s.%(ext)s",
          "--fixup", "never", "--no-mtime", "--concurrent-fragments", AT_ONCE, "--retries", "5", "--abort-on-error",
          *(["--abort-on-unavailable-fragments"] if any(split) else []),
          "--newline", "--progress", "--progress-template", "download:" + meter.TEMPLATE], folder, site,
         on_line=Meter(formats, show).read, cancel=cancel)
    info_file.unlink()
    files = []
    for f, in_parts in zip(named, split):
        file = next((p for p in Path(folder).glob(f"{f['format_id']}.*") if p.suffix not in (".part", ".ytdl")), None)
        if not file or in_parts and file.stat().st_size != f["filesize"]:
            raise DownloadError("The download didn’t finish. Try again.", "network")
        files.append(file)
    return files


def known_sites() -> list[str]:
    """The name of every site the installed yt-dlp says it can read, without the ones it lists as broken."""
    lines = proc.run([paths.ytdlp(), "--ignore-config", "--no-plugin-dirs", "--list-extractors"], timeout=60).stdout
    names = {}
    for line in lines.splitlines():
        if "CURRENTLY BROKEN" not in line and (name := line.split(":")[0].strip()) not in ("", "generic"):
            names.setdefault(name.lower(), name)
    return sorted(names.values(), key=str.lower)


def downloader_version() -> str:
    try:
        return proc.run([paths.ytdlp(), "--ignore-config", "--version"], timeout=60).stdout.strip()
    except (OSError, TimeoutError):
        return "missing"


def update_downloader() -> str:
    """yt-dlp fetches its own release from GitHub over HTTPS and checks its published checksum."""
    options = ["--ignore-config", "--no-plugin-dirs", "--update-to", "stable"]
    if system.MAC:
        code = _update_a_copy(options)
    elif system.can_change(paths.BIN_DIR):
        code = proc.run([paths.YTDLP, *options], timeout=300).code
    else:  # installed in Program Files: Windows asks first
        code = system.run_as_administrator([paths.YTDLP, *options], timeout=300)
        if code is None:
            raise DownloadError("Windows needs your permission to update the downloader. Press Update again and choose Yes.", "permission")
    if code:
        raise DownloadError("The update didn't finish. Check your internet connection and try again.", "network")
    return downloader_version()


def _update_a_copy(options) -> int:
    """Leaves the one in use alone until the new one is complete."""
    paths.UPDATED_YTDLP.parent.mkdir(parents=True, exist_ok=True)
    copy = paths.UPDATED_YTDLP.with_name("yt-dlp-unfinished")
    try:
        shutil.copy2(paths.ytdlp(), copy)
        code = proc.run([copy, *options], timeout=300).code
        if not code:
            os.replace(copy, paths.UPDATED_YTDLP)
        return code
    finally:
        copy.unlink(missing_ok=True)
