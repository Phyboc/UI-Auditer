"""server.py
--------
The fixture site the browser agent drives.

Why this exists instead of ``python -m http.server``: a static server has no
POST handler, so the signup form could never actually submit, and ``/pricing``
could never be gated on a session cookie. Cookies, 302s and form posts are the
three things that behave differently under ``file://``, which is why the agent
tests need a real origin.

Run it by hand:
    python tests/fixtures/site/server.py --port 8765

The tests import ``make_server()`` and run it on an ephemeral port in a thread.
"""

from __future__ import annotations

import argparse
import http.server
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).parent

# Pretty routes -> files. Keeping routes and filenames apart is what lets the
# nav link to /signup while the file stays signup.html.
PAGES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/signup": "signup.html",
    "/signup.html": "signup.html",
    "/pricing": "pricing.html",
    "/pricing.html": "pricing.html",
    "/settings": "settings.html",
    "/settings.html": "settings.html",
    "/docs": "docs.html",
    "/changelog": "changelog.html",
}

SESSION_COOKIE = "fixture_session"
SESSION_VALUE = "signed-in"


class FixtureHandler(http.server.BaseHTTPRequestHandler):
    server_version = "FixtureSite/1.0"

    def log_message(self, *args):  # noqa: D102 - silence test noise
        pass

    # -- helpers ---------------------------------------------------------
    def _send(self, status: int, body: bytes = b"", headers: list[tuple[str, str]] | None = None):
        self.send_response(status)
        for key, value in headers or []:
            self.send_header(key, value)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _page(self, filename: str) -> bytes:
        return (ROOT / filename).read_bytes()

    def _signed_in(self) -> bool:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE and value == SESSION_VALUE:
                return True
        return False

    # -- routes ----------------------------------------------------------
    def do_GET(self):  # noqa: N802 - required by BaseHTTPRequestHandler
        path = urllib.parse.urlparse(self.path).path
        if path == "/go/pricing":
            # An entry point that chains: /go/pricing -> /pricing -> /signup.
            return self._send(302, headers=[("Location", "/pricing")])
        if path in ("/pricing", "/pricing.html") and not self._signed_in():
            # The gate: no session, no pricing.
            return self._send(302, headers=[("Location", "/signup")])
        filename = PAGES.get(path)
        if filename is None:
            return self._send(404, b"<h1>Not found</h1>")
        self._send(200, self._page(filename))

    def do_POST(self):  # noqa: N802 - required by BaseHTTPRequestHandler
        path = urllib.parse.urlparse(self.path).path
        if path != "/signup":
            return self._send(404, b"<h1>Not found</h1>")

        length = int(self.headers.get("Content-Length") or 0)
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
        email = (form.get("email") or [""])[0].strip()
        password = (form.get("password") or [""])[0]

        # The page validates client-side; the server validates again, because a
        # server that trusts the client is the bug this fixture should not teach.
        if "@" not in email or len(password) < 6:
            return self._send(200, self._page("signup.html"))

        self._send(
            302,
            headers=[
                ("Location", "/pricing"),
                ("Set-Cookie", f"{SESSION_COOKIE}={SESSION_VALUE}; Path=/; HttpOnly"),
            ],
        )


class FixtureServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    @property
    def base_url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


def make_server(port: int = 0, host: str = "127.0.0.1") -> FixtureServer:
    """Bind a server now (so the port is known), serve it later."""
    return FixtureServer((host, port), FixtureHandler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the agent fixture site.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    server = make_server(args.port, args.host)
    print(f"Fixture site on {server.base_url}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
