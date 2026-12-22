"""Reading a pasted link, and knowing which site it belongs to.

Any public web address is accepted, because yt-dlp knows over a thousand sites. YouTube and
BiliBili are special: they can be signed in to, and their addresses are rebuilt from the
video's ID, so nothing else in the link is ever used.
"""
import ipaddress
import re
import urllib.parse
from dataclasses import dataclass


class DownloadError(Exception):
    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code  # "signin" makes the interface offer the sign-in button


def in_words(e: Exception) -> str:
    """What to tell the person about a problem nobody foresaw."""
    full = getattr(e, "errno", None) == 28 or getattr(e, "winerror", None) == 112
    return "The disk is full. Free some space and try again." if full else f"Something went wrong: {e}"


@dataclass(frozen=True)
class Site:
    key: str
    name: str
    domain: str = ""  # the only cookies kept are this domain's
    home: str = ""  # the host that says whether an account is signed in
    login_cookies: frozenset = frozenset()  # any of these is set only once an account is signed in
    signin_page: str = ""  # empty for a site the app can't sign in to
    open_login: str = ""  # for a site with no login page: brings up its login box, and says whether it's showing
    quiet_page: str = ""  # a page of the site that runs nothing, to copy the sign-in from


YOUTUBE = Site(
    "youtube", "YouTube", "youtube.com", "www.youtube.com", frozenset({"LOGIN_INFO"}),
    "https://accounts.google.com/ServiceLogin?" + urllib.parse.urlencode({
        "service": "youtube",
        "continue": "https://www.youtube.com/signin?action_handle_signin=true&app=desktop&next=%2Frobots.txt"}),
    quiet_page="https://www.youtube.com/robots.txt")
BILIBILI = Site(
    "bilibili", "BiliBili", "bilibili.tv", "www.bilibili.tv", frozenset({"SESSDATA", "DedeUserID"}),
    "https://www.bilibili.tv/en/",
    # The box is always in the page, hidden until asked for, and an advert for another site can cover it.
    """(() => {
        for (const advert of document.querySelectorAll(".dialog__container--show:not(.dialog__container--login)"))
            advert.closest(".dialog")?.querySelector(".dialog__close")?.click();
        if (document.querySelector(".dialog__container--login.dialog__container--show")) return true;
        document.querySelector(".bstar-header-user__btn")?.click();
        return false;
    })()""")
ACCOUNTS = {s.key: s for s in (YOUTUBE, BILIBILI)}

# Proper names for the sites people use most. Any other site goes by its address.
NAMES = {
    "youtube.com": "YouTube", "youtu.be": "YouTube", "youtube-nocookie.com": "YouTube", "bilibili.tv": "BiliBili",
    "bilibili.com": "BiliBili (China)", "b23.tv": "BiliBili (China)", "vimeo.com": "Vimeo",
    "dailymotion.com": "Dailymotion", "dai.ly": "Dailymotion", "twitch.tv": "Twitch", "kick.com": "Kick",
    "facebook.com": "Facebook", "fb.watch": "Facebook", "instagram.com": "Instagram", "tiktok.com": "TikTok",
    "x.com": "X", "twitter.com": "X", "reddit.com": "Reddit", "redd.it": "Reddit", "pinterest.com": "Pinterest",
    "pin.it": "Pinterest", "rumble.com": "Rumble", "odysee.com": "Odysee", "bitchute.com": "BitChute",
    "brighteon.com": "Brighteon", "streamable.com": "Streamable", "ted.com": "TED", "archive.org": "Internet Archive",
    "nicovideo.jp": "Niconico", "nico.ms": "Niconico", "ok.ru": "OK.ru", "vk.com": "VK", "vkvideo.ru": "VK",
    "rutube.ru": "Rutube", "naver.com": "Naver", "uol.com.br": "UOL", "tubitv.com": "Tubi", "likee.video": "Likee",
    "coub.com": "Coub", "bsky.app": "Bluesky", "wikimedia.org": "Wikimedia Commons", "soundcloud.com": "SoundCloud",
    "bandcamp.com": "Bandcamp", "mixcloud.com": "Mixcloud", "audius.co": "Audius", "hearthis.at": "hearthis.at",
    "jamendo.com": "Jamendo", "audiomack.com": "Audiomack", "podcasts.apple.com": "Apple Podcasts", "loom.com": "Loom",
}
# Everything these stream is copy-protected, so there is nothing to download.
_PROTECTED = {"spotify.com": "Spotify", "deezer.com": "Deezer", "netflix.com": "Netflix", "primevideo.com": "Prime Video",
              "disneyplus.com": "Disney+", "music.apple.com": "Apple Music", "tidal.com": "Tidal"}

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com",
                  "www.youtube-nocookie.com"}
_BILIBILI_HOSTS = {"bilibili.tv", "www.bilibili.tv", "m.bilibili.tv"}
_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_LIST_ID = re.compile(r"[A-Za-z0-9_-]{2,64}")
_BILIBILI_ID = re.compile(r"video/[0-9]{1,20}|play/[0-9]{1,20}(/[0-9]{1,20})?")
_WEBSITE = re.compile(r"(?=.{4,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)+(xn--[a-z0-9-]+|[a-z]{2,63})")
_PRIVATE = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".arpa", ".test", ".onion")


def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def is_public(host: str) -> bool:
    """A website's name, never this computer or something on the home network."""
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        return bool(_WEBSITE.fullmatch(host)) and not host.endswith(_PRIVATE)


def _under(host: str, table: dict) -> str:
    """The name for this host or any domain above it."""
    labels = host.split(".")
    return next((table[d] for i in range(len(labels)) if (d := ".".join(labels[i:])) in table), "")


def site_of(url: str) -> Site:
    host = host_of(url)
    if host in _BILIBILI_HOSTS:
        return BILIBILI
    name = _under(host, NAMES)
    if name == "YouTube":
        return YOUTUBE
    plain = host.removeprefix("www.").removeprefix("m.")
    return Site(plain, name or plain)


def _youtube(url) -> str:
    """A single video's address or a list's, rebuilt from the ID in the link."""
    parts = url.path.strip("/").split("/")
    query = urllib.parse.parse_qs(url.query)
    video = ""
    if parts[0] == "watch":
        video = query.get("v", [""])[0]
    elif parts[0] in ("shorts", "live", "embed", "v") and len(parts) > 1:
        video = parts[1]
    if _YOUTUBE_ID.fullmatch(video):
        return f"https://www.youtube.com/watch?v={video}"
    if parts[0] == "playlist" and _LIST_ID.fullmatch(listed := query.get("list", [""])[0]):
        return f"https://www.youtube.com/playlist?list={listed}"
    if re.fullmatch(r"@[\w.%-]{1,100}", parts[0]) or (
            parts[0] in ("channel", "c", "user") and len(parts) > 1 and re.fullmatch(r"[\w.%-]{1,100}", parts[1])):
        base = parts[:1] if parts[0].startswith("@") else parts[:2]
        tab = parts[len(base)] if len(parts) > len(base) and parts[len(base)] in ("shorts", "streams") else "videos"
        return f"https://www.youtube.com/{'/'.join(base)}/{tab}"
    return ""


def _bilibili(url) -> str:
    parts = url.path.strip("/").split("/")
    if parts[0] not in ("video", "play", "media"):  # the language, as in /en/video/123
        parts = parts[1:]
    if parts[:1] == ["media"]:  # a series' information page
        parts = ["play", *parts[1:2]]
    video = "/".join(parts[:3] if parts[:1] == ["play"] else parts[:2])
    return f"https://www.bilibili.tv/en/{video}" if _BILIBILI_ID.fullmatch(video) else ""


def parse_link(text: str) -> str:
    """The address to open for whatever was pasted: a bare link, or a message with one in it."""
    text = (text or "").strip()
    if found := re.search(r"https?://[^\s<>\"]+", text, re.I):
        text = found[0]
    elif re.match(r"[a-z][a-z0-9+.-]*:(?!\d)", text, re.I) or re.search(r"\s", text):
        text = ""  # another kind of link (file:, javascript:), or no link at all
    else:
        text = "https://" + text
    try:
        url = urllib.parse.urlsplit(text)
        port = url.port
    except ValueError:
        url = port = None
    host = host_of(text)
    if not url or not is_public(host):
        raise DownloadError("That doesn’t look like a link to a video. Copy the address of the page the video is on.",
                            "link")
    if host == "youtu.be" or host in _YOUTUBE_HOSTS:
        if host == "youtu.be":
            url = url._replace(path="/v" + url.path)
        if address := _youtube(url):
            return address
        raise DownloadError("That YouTube link isn’t a video, playlist or channel.", "link")
    if host in _BILIBILI_HOSTS:
        if address := _bilibili(url):
            return address
        raise DownloadError("That BiliBili link isn’t a video. Open the video or episode and copy that link.", "link")
    if name := _under(host, _PROTECTED):
        raise DownloadError(f"{name} copy-protects everything it streams, so it can’t be downloaded.", "link")
    # Drop any user name and password, yt-dlp's own hidden instructions, and anything that isn't plain address text.
    place = host + (f":{port}" if port else "")
    fragment = "" if "__youtubedl" in url.fragment else url.fragment
    return urllib.parse.urlunsplit((url.scheme.lower(), place, urllib.parse.quote(url.path, safe="/%:@!$&'()*+,;=~-._"),
                                    urllib.parse.quote(url.query, safe="/%:@!$&'()*+,;=~-._?"),
                                    urllib.parse.quote(fragment, safe="/%:@!$&'()*+,;=~-._?")))
