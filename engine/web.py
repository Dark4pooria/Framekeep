"""Fetching something ourselves, without yt-dlp."""
import urllib.request

from . import system


def fetch(address: str, allowed, timeout=20, **headers):
    """Open an address. `allowed` is also asked about every address the site sends us on to."""
    class Redirects(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, fp, code, message, headers, to):
            return super().redirect_request(request, fp, code, message, headers, to) if allowed(to) else None

    opener = urllib.request.build_opener(Redirects, urllib.request.HTTPSHandler(context=system.trusted()))
    return opener.open(urllib.request.Request(address, headers=headers), timeout=timeout)
