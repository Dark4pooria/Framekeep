import http.server
import ssl
import threading
import unittest
import urllib.error

from engine import system, web


class WebTests(unittest.TestCase):
    def test_every_address_it_is_sent_on_to_has_to_be_allowed(self):
        asked = []

        class Site(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                self.send_response(302 if self.path != "/end" else 200)
                self.send_header("Location", {"/good": "/end", "/bad": "/secret"}.get(self.path, "/"))
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        with web.fetch(base + "/good", lambda address: "secret" not in address) as answer:
            self.assertEqual(answer.status, 200)
        with self.assertRaises(urllib.error.HTTPError):
            web.fetch(base + "/bad", lambda address: "secret" not in address)
        self.assertEqual(asked, ["/good", "/end", "/bad"])

    def test_websites_have_to_prove_who_they_are(self):
        trusted = system.trusted()
        self.assertEqual((trusted.verify_mode, trusted.check_hostname), (ssl.CERT_REQUIRED, True))
        self.assertGreater(len(trusted.get_ca_certs()), 10)


if __name__ == "__main__":
    unittest.main()
