"""Run the interface in a normal browser, for development. Not part of the packaged app.

Only answers this PC, and only requests carrying the header the page sends, which other
websites can't add.
"""
import json

import bottle

from engine import paths
from engine.api import Api

api = Api()


@bottle.post("/api/<name>")
def call(name):
    if bottle.request.get_header("X-Framekeep") != "1" or name.startswith("_"):
        bottle.abort(403)
    return getattr(api, name)(*json.loads(bottle.request.body.read() or "[]"))


@bottle.get("/")
@bottle.get("/<path:path>")
def page(path="index.html"):
    return bottle.static_file(path, root=str(paths.UI_DIR), headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    import wsgiref.simple_server
    from socketserver import ThreadingMixIn

    class Server(ThreadingMixIn, wsgiref.simple_server.WSGIServer):
        daemon_threads = True

    bottle.run(host="127.0.0.1", port=8765, server_class=Server, quiet=True)
