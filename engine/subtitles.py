"""Turn captions (YouTube's json3, or SRT) into a styled subtitle file FFmpeg can burn in."""
import html
import re
from dataclasses import dataclass

from . import system

# Text height as a share of the video's short side, so vertical videos fit too.
SIZES = {"small": 0.042, "medium": 0.054, "large": 0.070}
POSITIONS = {"bottom": 2, "top": 8}  # ASS numpad alignment


@dataclass
class Cue:
    start: int  # milliseconds
    end: int
    text: str


def parse_json3(data: dict) -> list[Cue]:
    """Read cues, cleaned up and in order.

    Auto-generated captions scroll: each line stays up while the next one appears.
    Those come with a window (`wWinId`), and are cut to show one line at a time.
    Captions without one may overlap on purpose (two speakers), so they are kept.
    """
    cues, rolling = [], []
    for event in data.get("events") or []:
        if event.get("aAppend"):  # only the line break between scrolling lines
            continue
        text = "".join(seg.get("utf8", "") for seg in event.get("segs") or [])
        lines = [" ".join(line.split()) for line in text.replace("\u200b", "").splitlines()]
        text = "\n".join(line for line in lines if line)
        start, length = int(event.get("tStartMs", 0)), int(event.get("dDurationMs", 0))
        if not text or length <= 0:
            continue
        cues.append(Cue(start, start + length, text))
        rolling.append("wWinId" in event)
    order = sorted(range(len(cues)), key=lambda i: cues[i].start)
    out = []
    for here, following in zip(order, order[1:] + [None]):
        cue = cues[here]
        if rolling[here] and following is not None:
            cue.end = min(cue.end, cues[following].start)
        if cue.end > cue.start:
            out.append(cue)
    return out


_SRT_TIME = r"(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})"
_SRT_LINE = re.compile(rf"^\s*{_SRT_TIME}\s*-->\s*{_SRT_TIME}.*$", re.M)


def parse_srt(text: str) -> list[Cue]:
    def milliseconds(hours, minutes, seconds, fraction):
        return ((int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(fraction.ljust(3, "0"))

    times = list(_SRT_LINE.finditer(text := text.replace("\r\n", "\n").replace("\r", "\n")))
    cues = []
    for here, following in zip(times, times[1:] + [None]):
        body = text[here.end():following.start() if following else len(text)].strip("\n")
        if following:  # the next cue's number sits just above its times
            body = re.sub(r"(^|\n)\s*\d+\s*$", "", body)
        body = html.unescape(re.sub(r"<[^>\n]*>|\{\\[^}\n]*\}", "", body))
        lines = [" ".join(line.split()) for line in body.replace("\u200b", "").splitlines()]
        body = "\n".join(line for line in lines if line)
        start, end = milliseconds(*here.groups()[:4]), milliseconds(*here.groups()[4:])
        if body and end > start:
            cues.append(Cue(start, end, body))
    return sorted(cues, key=lambda c: c.start)


def _time(ms: int) -> str:
    cs = round(ms / 10)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def _escape(text: str) -> str:
    # A word joiner after a backslash stops "\N" in a caption acting as a command.
    return text.replace("\\", "\\\u2060").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def to_ass(cues: list[Cue], width: int, height: int, size: str = "medium", position: str = "bottom") -> str:
    short = min(width, height)
    font = round(short * SIZES[size])
    outline = max(1.0, font * 0.07)
    side = round(width * 0.07)
    vertical = round(height * (0.055 if width >= height else 0.12))
    # Encoding -1 lets libass pick the direction per line (Arabic, Persian, Hebrew).
    style = (
        f"Style: Default,{system.SUBTITLE_FONT},{font},&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,"
        f"{system.SUBTITLE_BOLD},0,0,0,100,100,0,0,1,{outline:.1f},{outline * 0.45:.1f},{POSITIONS[position]},{side},{side},{vertical},-1"
    )
    in_font = system.font_chooser("".join(c.text for c in cues))
    events = "\n".join(
        f"Dialogue: 0,{_time(c.start)},{_time(c.end)},Default,,0,0,0,,{in_font(_escape(c.text))}" for c in cues
    )
    return (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"{style}\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"{events}\n"
    )
