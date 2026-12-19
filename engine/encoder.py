"""Make the finished file with FFmpeg, on the NVIDIA card or the Mac's video engine when there is one."""
import functools
import os
import re
from dataclasses import dataclass

from . import paths, proc, system

# Leave most of the computer free when there is no such hardware to lean on.
CPU_THREADS = max(1, (os.cpu_count() or 4) // 4)
# Only ever open local files holding real video or sound. Anything else a site sends, such as a
# playlist that points at other files on this computer, is refused.
SAFE_INPUT = ["-protocol_whitelist", "file", "-format_whitelist",
              "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mpegts,flv,live_flv,avi,asf,mpeg,ogg,mp3,aac,flac,wav"]

MATRICES = ("bt709", "smpte170m", "bt470bg", "bt2020nc", "fcc", "smpte240m")


@dataclass
class Media:
    """What is really inside a downloaded file, whatever the site said."""
    video: str = ""  # codec, or empty when there's no picture
    audio: str = ""
    width: int = 0
    height: int = 0
    duration: float = 0.0
    simple: bool = False  # plain 8-bit colour, which every player handles
    fps: float = 0.0
    pixel: float = 1.0  # how wide a pixel is for its height: 1, but for some old recordings
    matrix: str = ""  # how its colours are written down, when the file says
    hdr: bool = False
    mono: bool = False
    kbps: int = 0  # of the whole file

    @property
    def shown(self) -> tuple[int, int]:
        """The size it's meant to be seen at, in even numbers, which H.264 needs."""
        return max(2, 2 * round(self.width * self.pixel / 2)), max(2, 2 * round(self.height / 2))


def parse_media(text: str) -> Media:
    media = Media()
    if found := re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", text):
        media.duration = int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3])
    if found := re.search(r"Duration: .*, bitrate: (\d+) kb/s", text):
        media.kbps = int(found[1])
    for line in re.findall(r"^\s*Stream #.*$", text, re.M):
        if not media.audio and (found := re.search(r": Audio: (\w+)", line)):
            media.audio = found[1]
            media.mono = bool(re.search(r"Hz, (mono|1 channels)\b", line))
        elif not media.video and "attached pic" not in line and (found := re.search(r": Video: (\w+)", line)):
            media.video = found[1]
            media.simple = bool(re.search(r"\byuvj?420p\b(?!1)", line))
            if size := re.search(r"\b(\d{2,5})x(\d{2,5})\b", line):
                media.width, media.height = int(size[1]), int(size[2])
            if (pixel := re.search(r"\bSAR (\d+):(\d+)", line)) and int(pixel[1]) and int(pixel[2]):
                media.pixel = int(pixel[1]) / int(pixel[2])
            # The steady rate is the better guess, unless it's only the clock that the times are written in.
            rates = [float(r) for r in re.findall(r"([\d.]+) (?:fps|tbr)", line)]
            if rates:
                media.fps = rates[-1] if abs(rates[-1] - rates[0]) <= rates[0] * .03 else rates[0]
            if colours := re.search(r"\byuv\w+\(([^)]*)\)", line):
                media.hdr = "smpte2084" in colours[1] or "arib-std-b67" in colours[1]
                media.matrix = next((m for m in MATRICES if re.search(rf"(^|, ){m}\b", colours[1])), "")
    if (turned := re.search(r"rotation of (-?\d+)", text)) and abs(int(turned[1])) % 180 == 90:
        media.width, media.height, media.pixel = media.height, media.width, 1 / media.pixel
    return media


def inspect(file) -> Media:
    """FFmpeg describes a file when given nothing to do with it."""
    return parse_media(proc.run_steady([paths.FFMPEG, "-hide_banner", *SAFE_INPUT, "-i", file], timeout=60).stderr)


@functools.cache
def gpu_available() -> bool:
    """Encode a few blank frames to prove the card and driver really work."""
    try:
        return proc.run_steady([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                         "-i", "color=black:s=320x240:r=30", "-frames:v", "5", "-c:v", system.GPU_ENCODER, "-f", "null", "-"],
                        timeout=30).code == 0
    except (OSError, TimeoutError):
        return False


START = ["-hide_banner", "-nostdin", "-loglevel", "error", "-progress", "pipe:1", "-nostats", "-y"]


def sound_args(source, output, *, copy=False, title="", artist="") -> list:
    """An MP3 of a file's sound."""
    tags = [part for key, text in (("title", title), ("artist", artist)) if text for part in ("-metadata", f"{key}={text}")]
    return [paths.FFMPEG, *START, *SAFE_INPUT, "-i", source, "-map", "0:a:0", "-map_metadata", "-1", *tags,
            *(["-c:a", "copy"] if copy else ["-c:a", "libmp3lame", "-q:a", "2"]), "-id3v2_version", "3", output]


def build_args(inputs, output, *, subtitles=None, copy_video=False, copy_audio=False, gpu=True,
               source_kbps=0, odd_size=False, stop_at=0) -> list:
    """inputs: [video] or [video, audio]. `subtitles` is a file name inside the working folder."""
    args = [paths.FFMPEG, *START]
    for i, source in enumerate(inputs):
        if i == 0 and not copy_video:
            args += ["-hwaccel", system.GPU_DECODER] if gpu else ["-threads", CPU_THREADS]
        args += [*SAFE_INPUT, "-i", source]
    args += ["-map", "0:v:0", "-map", "1:a:0" if len(inputs) > 1 else "0:a:0?", "-map_metadata", "-1"]
    if copy_video:
        args += ["-c:v", "copy"]
    else:
        filters = ["format=nv12"] if gpu else ["format=yuv420p"]
        if odd_size:  # H.264 needs even sides
            filters.insert(0, "scale=trunc(iw/2)*2:trunc(ih/2)*2")
        if subtitles:
            filters.append(f"ass={subtitles}")
        args += ["-filter_threads", "2", "-vf", ",".join(filters)]
        if gpu:
            args += ["-c:v", system.GPU_ENCODER, *system.GPU_OPTIONS]
        else:
            args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-threads", CPU_THREADS]
        if source_kbps:
            # H.264 needs more data than YouTube's newer formats for the same picture, but past
            # about three times the source there is no more detail to keep, only a bigger file.
            cap = max(2000, round(source_kbps * 3))
            args += ["-maxrate", f"{cap}k", "-bufsize", f"{cap * 2}k"]
        args += ["-profile:v", "high"]
    args += ["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-b:a", "160k"]
    return [*args, *(["-t", f"{stop_at:.3f}"] if stop_at else []), "-movflags", "+faststart", output]


def parse_progress(line: str, duration: float):
    """Fraction done from one line of FFmpeg's progress report, else None."""
    key, _, value = line.partition("=")
    if key != "out_time_us" or not duration or not value.strip().lstrip("-").isdigit():
        return None
    return min(max(int(value) / 1e6 / duration, 0.0), 1.0)


def encode(args, folder, duration, on_progress, cancel=None) -> proc.Result:
    def on_line(line):
        fraction = parse_progress(line, duration)
        if fraction is not None:
            on_progress(fraction)
        return True

    return proc.run_steady(args, cwd=folder, on_line=on_line, cancel=cancel, low_priority=True)
