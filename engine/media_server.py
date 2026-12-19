"""Hands the editor's videos to the app's own window, which can only play what it gets from an address.

It answers this computer only, and only addresses that hold a secret made up anew each time the app
runs. Nothing but the videos open in the editor can be asked for.
"""
import contextlib
import hmac
import http.server
import re
import secrets
import socketserver
import threading
from pathlib import Path

CHUNK = 256 * 1024


class MediaServer:
    def __init__(self, find):
        """find(id, what) gives the file to send and its kind, or None."""
        secret = secrets.token_urlsafe(32)

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 60

            def log_message(self, *args):
                pass

            def do_GET(self):
                host = f"127.0.0.1:{self.server.server_address[1]}"
                _, key, *rest = [*self.path.partition("?")[0].split("/"), ""]
                allowed = self.headers.get("Host") == host and hmac.compare_digest(key.encode(), secret.encode())
                found = find(*rest[:2]) if allowed and len(rest) == 3 else None
                if not found:
                    return self.send_error(404)
                with contextlib.suppress(OSError):  # the window stops listening whenever it has enough
                    self.send_file(*found)

            def send_file(self, path: Path, kind: str):
                try:
                    file = path.open("rb")
                except OSError:
                    return self.send_error(404)
                with file:
                    size = file.seek(0, 2)
                    asked = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
                    start, end = 0, size - 1
                    if asked and asked[1]:
                        start, end = int(asked[1]), min(int(asked[2] or end), end)
                    elif asked and asked[2]:
                        start = max(0, size - int(asked[2]))
                    if asked and start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        return self.end_headers()
                    self.send_response(206 if asked else 200)
                    if asked:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    for name, value in (("Content-Type", kind), ("Content-Length", end - start + 1), ("Accept-Ranges", "bytes"),
                                        ("Access-Control-Allow-Origin", "*"),  # the app's page counts as coming from nowhere
                                        ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "no-store")):
                        self.send_header(name, str(value))
                    self.end_headers()
                    file.seek(start)
                    left = end - start + 1
                    while left > 0 and (data := file.read(min(CHUNK, left))):
                        self.wfile.write(data)
                        left -= len(data)

        # Not Python's HTTPServer: it asks the network for this computer's name first, which on a Mac takes half a
        # minute and has macOS ask whether the app may look for devices nearby.
        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass  # the window hung up, which it does all the time

        self._server = Server(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}/{secret}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
