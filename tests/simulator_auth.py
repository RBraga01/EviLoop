"""Authenticated loopback bridge for the simulator's unattended test window.

The app itself still requires Basic authentication. This harness lasts for one test.
"""
import secrets
from contextlib import contextmanager
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx


@contextmanager
def authenticated_simulator_url(upstream, *, auth):
    assert upstream.startswith("http://127.0.0.1:")
    ticket = secrets.token_urlsafe(32)
    session = secrets.token_urlsafe(32)

    class Gateway(BaseHTTPRequestHandler):
        admitted = False

        def log_message(self, *_):
            return

        def do_GET(self):
            self.forward()

        def do_POST(self):
            self.forward()

        def forward(self):
            authority = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != authority:
                self.send_error(403)
                return
            if self.command == "GET" and self.path == "/" + ticket and not Gateway.admitted:
                Gateway.admitted = True
                self.send_response(303)
                self.send_header("Location", "/")
                self.send_header("Set-Cookie", f"evi={session}; HttpOnly; SameSite=Strict; Path=/")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                return
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
            if "evi" not in cookies or not secrets.compare_digest(cookies["evi"].value, session):
                self.send_error(401)
                return
            if self.command == "POST" and self.headers.get("Origin") != "http://" + authority:
                self.send_error(403)
                return
            length = self.headers.get("Content-Length", "0")
            if not length.isdecimal() or int(length) > 644_000 or not self.path.startswith("/") or self.path.startswith("//"):
                self.send_error(413)
                return
            headers = {"Origin": upstream} if self.command == "POST" else {}
            content_type = self.headers.get("Content-Type")
            if content_type:
                headers["Content-Type"] = content_type
            with httpx.Client(follow_redirects=False, trust_env=False, timeout=25) as client:
                reply = client.request(self.command, upstream + self.path, auth=auth, headers=headers,
                                       content=self.rfile.read(int(length)))
            self.send_response(reply.status_code)
            self.send_header("Content-Type", reply.headers.get("content-type", "application/octet-stream"))
            self.send_header("Content-Length", str(len(reply.content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(reply.content)

    service = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    thread = Thread(target=service.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{service.server_port}"
    try:
        assert httpx.get(base + "/api/workflows", trust_env=False).status_code == 401
        yield base + "/" + ticket
    finally:
        service.shutdown()
        service.server_close()
        thread.join(timeout=5)
