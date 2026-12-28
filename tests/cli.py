"""Exercise the built CLI against an isolated loopback receiver."""

import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.seen.append((self.path, body))
        status = self.server.responses.pop(0) if self.server.responses else 200
        self.send_response(status)
        self.send_header("Content-Length", "0")
        if status == 307:
            self.send_header("Location", "/redirected")
        if status == 429:
            self.send_header("Retry-After", "0")
        self.end_headers()


class TestCLI(unittest.TestCase):
    def setUp(self):
        server = HTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(server.server_close)
        server.seen = []
        server.responses = []
        self.server = server
        self.host = f"127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def url(self, name, service="generic"):
        return f"{service}://{self.host}/{name}?transport=http"

    def invoke(self, urls, code, *args, plain=None, lan=None):
        env = {"TMPDIR": os.environ["TMPDIR"]}
        if urls is not None:
            env["NOTIFY_URLS"] = "\n".join(urls)
        if plain is not None:
            env["NOTIFY_ALLOW_HTTP"] = plain
        if lan is not None:
            env["NOTIFY_ALLOW_PRIVATE_IPS"] = lan
        proc = subprocess.run([binary, *args], env=env, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, code)
        self.assertFalse(proc.stdout)
        for value in [self.host, "://", "/private", "payload", *args]:
            if value:
                self.assertFalse(value.encode() in proc.stderr)
        return proc.stderr

    def test_invalid_last_entry_prevents_every_request(self):
        urls = [self.url("private")]
        self.invoke(None, 2, "payload")
        self.invoke([], 2, "payload")
        self.invoke(urls, 2)
        self.invoke(urls, 2, "payload", "extra")
        self.invoke(urls, 2, "payload", plain="0,1", lan="0")
        self.invoke(urls, 2, "payload", plain="0", lan="0,0")
        self.invoke(urls + ["bad"], 2, "payload", plain="0", lan="0")
        self.invoke(urls, 1, "", plain="0", lan="0")
        self.assertFalse(self.server.seen)

    def test_permissions_do_not_cross_destinations(self):
        urls = [self.url(name) for name in ["neither", "onlylan", "both", "onlyhttp", "last"]]
        errors = self.invoke(urls, 1, "payload", plain="2,3", lan="1,2")
        self.assertEqual(errors.count(b"Blocked"), 4)
        for index in [0, 1, 3, 4]:
            self.assertIn(f"destination {index} ".encode(), errors)
        self.assertEqual(self.server.seen, [("/both", b"payload")])

    def test_no_redirects_and_no_retry_of_accepted_parts(self):
        self.server.responses = [200, 503, 307, 200]
        urls = [self.url("parts", "ntfy"), self.url("redirect"), self.url("last")]
        body = "x" * 4095 + "😀" + "y" * 4096
        errors = self.invoke(urls, 1, body, plain="0,1,2", lan="0,1,2")
        self.assertIn(b"destination 0 failed after 1 accepted", errors)
        self.assertIn(b"destination 1 failed after 0 accepted", errors)
        self.assertEqual(self.server.seen, [
            ("/parts", b"x" * 4095),
            ("/parts", ("😀" + "y" * 4092).encode()),
            ("/redirect", body.encode()),
            ("/last", body.encode()),
        ])

    def test_rate_limit_then_success(self):
        self.server.responses = [429, 429, 200, 429, 200]
        body = "x" * 4096 + "本文"
        self.invoke([self.url("private", "ntfy")], 0, body, plain="0", lan="0")
        self.assertEqual(self.server.seen,
                         [("/private", b"x" * 4096)] * 3 + [("/private", "本文".encode())] * 2)


if __name__ == "__main__":
    binary = sys.argv.pop(1)
    unittest.main()
