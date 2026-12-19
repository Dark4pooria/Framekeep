"""Turn what's on the editor's timeline into one finished video.

Every clip is made into a piece of its own, all alike, and the pieces are then joined without being
converted again. That way a hundred clips need no more of the computer than one. The sound is kept
uncompressed until the end, so the joins can't be heard.
When only the sound was changed, the picture is copied as it is: quick, and nothing is lost.
"""
import functools
import wave
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from . import encoder, paths, proc, system
from .sites import DownloadError

RATE = 48000  # of the sound
LOUDEST, SHORTEST, LONGEST_FADE = 4.0, 0.04, 10.0
CLIPS_LIMIT = 1000
STEADY = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30), Fraction(50),
          Fraction(60000, 1001), Fraction(60)]
HD, SD = "bt709", "smpte170m"
SOFT_CUT = 0.004  # seconds of fade at a cut, as cutting a sound wave in the middle clicks
JOINING = 0.04  # the share of the progress bar that joining the pieces gets


@dataclass(frozen=True)
class Clip:
    path: Path
    media: encoder.Media
    start: float
    end: float
    volume: float = 1.0
    fade_in: float = 0.0
    fade_out: float = 0.0

    @property
    def length(self) -> float:
        return self.end - self.start

    @property
    def silent(self) -> bool:
        return not self.media.audio or self.volume <= 0


@dataclass(frozen=True)
class Shape:
    """What the finished video is like."""
    width: int
    height: int
    fps: Fraction
    matrix: str = HD  # how its colours are written down


def steady_rate(fps: float) -> Fraction:
    """What FFmpeg rounds to 29.97 is really 30000/1001. Anything faster than 60 is brought down."""
    if not fps:
        return Fraction(30)
    while fps / 2 > 47:
        fps /= 2
    nearest = min(STEADY, key=lambda rate: abs(float(rate) - fps))
    return nearest if abs(float(nearest) - fps) / fps < .0007 else min(Fraction(60), Fraction(round(fps * 100), 100))


def matrix_of(media: encoder.Media) -> str:
    """A file that doesn't say is taken the way players take it."""
    return {"bt470bg": SD, "": HD if media.height >= 720 else SD}.get(media.matrix, media.matrix)


def main_video(clips) -> encoder.Media:
    """The one that's on screen the longest. The others are fitted to it."""
    lengths = {}
    for clip in clips:
        lengths[clip.path] = lengths.get(clip.path, 0) + clip.length
    longest = max(lengths, key=lengths.get)
    return next(clip.media for clip in clips if clip.path == longest)


def shape_of(clips, quality: int = 0) -> Shape:
    """quality: the length of the short side, such as 1080, up to that of the sharpest video. 0 keeps the main video's own."""
    media, sharpest = main_video(clips), max((clip.media.shown for clip in clips), key=min)
    width, height = media.shown
    bigger = min(quality, min(sharpest)) > min(width, height)
    if bigger and abs(sharpest[0] * height / (sharpest[1] * width) - 1) < .01:
        width, height = sharpest  # 854 by 480 is meant to be 16:9 too
    short, quality = min(width, height), min(quality, min(sharpest))
    if 0 < quality != short:
        width, height = (2 * round(side * quality / short / 2) for side in (width, height))
    return Shape(width, height, steady_rate(media.fps), SD if matrix_of(media) == SD and not bigger else HD)


def follows(before: Clip, after: Clip) -> bool:
    """Whether one clip simply carries on where the other stops."""
    return before.path == after.path and abs(after.start - before.end) < .01


def picture_untouched(clips, quality: int) -> bool:
    first, last, media = clips[0], clips[-1], clips[0].media
    return (media.video == "h264" and media.simple and not 0 < quality < min(media.shown)
            and first.start < .02 and last.end > media.duration - .05 and all(map(follows, clips, clips[1:])))


@functools.cache
def _can_tone_down() -> bool:
    return " zscale " in proc.run_steady([paths.FFMPEG, "-hide_banner", "-filters"], timeout=30).stdout


def picture_filters(media: encoder.Media, shape: Shape, gpu: bool) -> str:
    fit = f"scale={shape.width}:{shape.height}:force_original_aspect_ratio=decrease:force_divisible_by=2"
    if media.hdr and _can_tone_down():  # a phone's HDR would look washed out next to ordinary video
        colour = [fit, "zscale=t=linear:npl=200", "format=gbrpf32le", "zscale=p=bt709", "tonemap=hable:desat=0",
                  f"zscale=t=bt709:m={'170m' if shape.matrix == SD else '709'}:r=tv", "format=yuv420p"]
    elif matrix_of(media) == shape.matrix:
        colour = [f"{fit}:out_range=tv"]
    else:
        colour = [f"{fit}:in_color_matrix={matrix_of(media).removesuffix('nc')}:out_color_matrix={shape.matrix}:out_range=tv"]
    square = [] if abs(media.pixel - 1) < .01 else ["scale=iw*sar:ih"]
    return ",".join([f"fps={shape.fps}:start_time=0", *square, *colour, f"pad={shape.width}:{shape.height}:-1:-1", "setsar=1",
                     f"setparams=range=tv:color_primaries={shape.matrix}:color_trc={shape.matrix}:colorspace={shape.matrix}",
                     "format=nv12" if gpu else "format=yuv420p", "tpad=stop=-1:stop_mode=clone"])


def rate_limit(media: encoder.Media, shape: Shape) -> list:
    """Past a few times what the video took to begin with, there's no more detail to keep, only a bigger file."""
    if not media.kbps:
        return []
    smaller = min(1, shape.width * shape.height / (media.shown[0] * media.shown[1]))
    cap = max(2000, round(media.kbps * smaller * (2 if media.video == "h264" else 3)))  # the newer formats are denser
    return ["-maxrate", f"{cap}k", "-bufsize", f"{cap * 2}k"]


def sound_filters(clip: Clip, samples: int, cut_before: bool, cut_after: bool) -> str:
    length = samples / RATE
    fade_in, fade_out = (min(max(fade, SOFT_CUT if cut else 0), length) for fade, cut in
                         ((clip.fade_in, cut_before), (clip.fade_out, cut_after)))
    return ",".join(filter(None, [
        f"aresample={RATE}:async=1:first_pts=0",
        "pan=stereo|c0=c0|c1=c0" if clip.media.mono else "aformat=channel_layouts=stereo",
        f"volume={clip.volume:.4f}" if clip.volume != 1 else "",
        # Holds back the loudest moments, which would crackle otherwise.
        "alimiter=limit=0.97:level=0:latency=1" if clip.volume > 1 else "",
        "apad", f"atrim=end_sample={samples}",
        f"afade=t=in:d={fade_in:.4f}" if fade_in else "",
        f"afade=t=out:st={length - fade_out:.4f}:d={fade_out:.4f}" if fade_out else "",
    ]))


def piece_args(clip: Clip, shape: Shape, frames: int, samples: int, number: int, *, gpu: bool, picture=True,
               cut_before=True, cut_after=True) -> list:
    # A hair early, so that rounding can't lose the first frame.
    args = [paths.FFMPEG, *encoder.START]
    if picture:
        args += ["-hwaccel", system.GPU_DECODER] if gpu else ["-threads", encoder.CPU_THREADS]
    args += ["-ss", f"{max(0, clip.start - .001):.6f}", *encoder.SAFE_INPUT, "-i", clip.path]
    if picture:
        args += ["-map", "0:v:0", "-filter_threads", "2", "-vf", picture_filters(clip.media, shape, gpu), "-frames:v", frames]
        args += (["-c:v", system.GPU_ENCODER, *system.GPU_OPTIONS, *system.GPU_FINER] if gpu else
                 ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-threads", encoder.CPU_THREADS])
        args += [*rate_limit(clip.media, shape), "-profile:v", "high", "-video_track_timescale", shape.fps.numerator, f"{number}.mp4"]
    if not clip.silent:
        args += ["-map", "0:a:0", "-vn", "-af", sound_filters(clip, samples, cut_before, cut_after), "-c:a", "pcm_s16le", f"{number}.wav"]
    return args


def join_args(output, title: str, *, picture=None, sound=True) -> list:
    """picture: a video whose picture is used as it is, instead of the pieces."""
    args = [paths.FFMPEG, *encoder.START]
    args += [*encoder.SAFE_INPUT, "-i", picture] if picture else ["-f", "concat", "-i", "pictures.txt"]
    if sound:
        args += ["-f", "concat", "-i", "sounds.txt"]
    return [*args, "-map", "0:v:0", *(["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k"] if sound else []), "-c:v", "copy",
            "-map_metadata", "-1", "-metadata", f"title={title}", "-movflags", "+faststart", output]


def _silence(file: Path, samples: int) -> None:
    with wave.open(str(file), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        while samples > 0:
            out.writeframes(bytes(4 * min(samples, RATE)))
            samples -= RATE


def make(clips, quality: int, title: str, work: Path, output: Path, on_progress, cancel, gpu: bool) -> proc.Result:
    """Make the video. Returns how the last tool that ran got on."""
    shape, whole = shape_of(clips, quality), picture_untouched(clips, quality)
    frames = [max(1, round(clip.length * shape.fps)) for clip in clips]
    ends = [round(sum(frames[:i + 1]) * RATE / shape.fps) for i in range(len(clips))]
    samples = [end - start for start, end in zip([0, *ends], ends)]
    sound = not all(clip.silent for clip in clips)
    total = sum(frames)

    for i, clip in enumerate(clips):
        done = sum(frames[:i]) / total
        if sound and clip.silent:
            _silence(work / f"{i}.wav", samples[i])
        if whole and clip.silent:
            continue
        result = encoder.encode(
            piece_args(clip, shape, frames[i], samples[i], i, gpu=gpu, picture=not whole,
                       cut_before=i > 0 and not follows(clips[i - 1], clip),
                       cut_after=i < len(clips) - 1 and not follows(clip, clips[i + 1])),
            work, float(frames[i] / shape.fps), lambda part: on_progress((done + part * frames[i] / total) * (1 - JOINING)), cancel)
        if result.code:
            return result

    for kind, name, lengths in (("pictures.txt", "mp4", [float(n / shape.fps) for n in frames]), ("sounds.txt", "wav", [n / RATE for n in samples])):
        (work / kind).write_text("ffconcat version 1.0\n" + "".join(
            f"file {i}.{name}\nduration {length:.6f}\n" for i, length in enumerate(lengths)), encoding="utf-8")
    return encoder.encode(join_args(output, title, picture=clips[0].path if whole else None, sound=sound), work, float(total / shape.fps),
                          lambda part: on_progress(1 - JOINING + part * JOINING), cancel)


def read_clips(wanted, sources) -> list[Clip]:
    """The timeline as the interface describes it, checked. `sources` finds a video by its ID."""
    if not wanted:
        raise DownloadError("There’s nothing on the timeline yet. Add a video first.")
    if len(wanted) > CLIPS_LIMIT:
        raise DownloadError(f"That’s more than {CLIPS_LIMIT} clips. Save a part of it first, then add the result to a new edit.")
    clips = []
    for item in wanted:
        source = sources(item["source"])
        source.check()
        start = min(max(0.0, float(item["start"])), source.media.duration)
        end = min(max(start, float(item["end"])), source.media.duration)
        if end - start < SHORTEST:
            continue
        clips.append(Clip(source.path, source.media, start, end, min(max(0.0, float(item["volume"])), LOUDEST),
                          *(min(max(0.0, float(item[fade])), LONGEST_FADE) for fade in ("fade_in", "fade_out"))))
    if not clips:
        raise DownloadError("The clips on the timeline are too short to save.")
    return clips
