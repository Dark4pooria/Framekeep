"""Make the finished file with FFmpeg, on the NVIDIA card when there is one."""
import functools
import os
import re
from dataclasses import dataclass

from . import paths, proc

# Leave most of the PC free when there is no graphics card to lean on.
CPU_THREADS = max(1, (os.cpu_count() or 4) // 4)
# Only ever open local files holding real video or sound. Anything else a site sends, such as a
# playlist that points at other files on this PC, is refused.
SAFE_INPUT = ["-protocol_whitelist", "file", "-format_whitelist",
              "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mpegts,flv,live_flv,avi,asf,mpeg,ogg,mp3,aac,flac,wav"]


@dataclass
class Media:
    """What is really inside a downloaded file, whatever the site said."""
    video: str = ""  # codec, or empty when there's no picture
    audio: str = ""
    width: int = 0
    height: int = 0
    duration: float = 0.0
    simple: bool = False  # plain 8-bit colour, which every player handles


def parse_media(text: str) -> Media:
    media = Media()
    if found := re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", text):
        media.duration = int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3])
    for line in re.findall(r"^\s*Stream #.*$", text, re.M):
        if not media.audio and (found := re.search(r": Audio: (\w+)", line)):
            media.audio = found[1]
        elif not media.video and "attached pic" not in line and (found := re.search(r": Video: (\w+)", line)):
            media.video = found[1]
            media.simple = bool(re.search(r"\byuvj?420p\b(?!1)", line))
            if size := re.search(r"\b(\d{2,5})x(\d{2,5})\b", line):
                media.width, media.height = int(size[1]), int(size[2])
    if (turned := re.search(r"rotation of (-?\d+)", text)) and abs(int(turned[1])) % 180 == 90:
        media.width, media.height = media.height, media.width
    return media


def inspect(file) -> Media:
    """FFmpeg describes a file when given nothing to do with it."""
    return parse_media(proc.run_steady([paths.FFMPEG, "-hide_banner", *SAFE_INPUT, "-i", file], timeout=60).stderr)


@functools.cache
def gpu_available() -> bool:
    """Encode a few blank frames to prove the card and driver really work."""
    try:
        return proc.run_steady([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                         "-i", "color=black:s=320x240:r=30", "-frames:v", "5", "-c:v", "h264_nvenc", "-f", "null", "-"],
                        timeout=30).code == 0
    except (OSError, TimeoutError):
        return False


_START = ["-hide_banner", "-nostdin", "-loglevel", "error", "-progress", "pipe:1", "-nostats", "-y"]


def sound_args(source, output, *, copy=False, title="", artist="") -> list:
    """An MP3 of a file's sound."""
    tags = [part for key, text in (("title", title), ("artist", artist)) if text for part in ("-metadata", f"{key}={text}")]
    return [paths.FFMPEG, *_START, *SAFE_INPUT, "-i", source, "-map", "0:a:0", "-map_metadata", "-1", *tags,
            *(["-c:a", "copy"] if copy else ["-c:a", "libmp3lame", "-q:a", "2"]), "-id3v2_version", "3", output]


def build_args(inputs, output, *, subtitles=None, copy_video=False, copy_audio=False, gpu=True,
               source_kbps=0, odd_size=False, stop_at=0) -> list:
    """inputs: [video] or [video, audio]. `subtitles` is a file name inside the working folder."""
    args = [paths.FFMPEG, *_START]
    for i, source in enumerate(inputs):
        if i == 0 and not copy_video:
            args += ["-hwaccel", "cuda"] if gpu else ["-threads", CPU_THREADS]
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
            args += ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "24", "-b:v", "0",
                     "-bf", "3", "-b_ref_mode", "middle", "-rc-lookahead", "20", "-spatial-aq", "1"]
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
