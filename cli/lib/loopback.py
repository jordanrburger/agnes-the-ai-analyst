import base64
import hashlib
import http.server
import secrets
import threading
import webbrowser
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlparse

from cli.lib.server_origin import canonical_server_url

_SUCCESS_HTML = (
    b"<!doctype html><meta charset=utf-8>"
    b"<title>Agnes CLI</title>"
    b"<body style='font-family:system-ui;max-width:32rem;margin:4rem auto;text-align:center'>"
    b"<h2>You're signed in.</h2>"
    b"<p>The Agnes CLI captured your token. You can close this tab and return "
    b"to the terminal.</p></body>"
)
_ERROR_HTML = (
    b"<!doctype html><meta charset=utf-8>"
    b"<title>Agnes CLI</title>"
    b"<body style='font-family:system-ui;max-width:32rem;margin:4rem auto;text-align:center'>"
    b"<h2>Something went wrong.</h2>"
    b"<p>Return to the terminal for details.</p></body>"
)


DEFAULT_LOGIN_TIMEOUT = 180
MIN_LOGIN_TIMEOUT = 30
MAX_LOGIN_TIMEOUT = 3600


@dataclass
class LoopbackResult:
    code: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class CapturedLogin:
    code: str
    code_verifier: str


def new_code_verifier() -> str:
    return secrets.token_urlsafe(48)


def code_challenge_for(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def issuer_mismatch_message(expected: str, got: str | None) -> str:
    if not got:
        return (
            "the server did not identify itself in the sign-in callback, so the sign-in was refused; "
            f"expected {expected}. The server is older than this CLI or is not an Agnes server: "
            "ask its administrator to update it, or use the manual token fallback"
        )
    return (
        f"the sign-in callback named a server other than {expected}, so the sign-in was refused. "
        "Sign in again only with an address your administrator gives you: "
        f"if {expected} is your server, ask them to check that its public URL is set and correct, "
        "then sign in with --server set to that public URL"
    )


def capture_code_via_browser(
    server_url: str,
    *,
    open_browser: bool = True,
    timeout: float = DEFAULT_LOGIN_TIMEOUT,
    extra_params: dict | None = None,
) -> CapturedLogin:
    state = secrets.token_urlsafe(24)
    verifier = new_code_verifier()
    expected_issuer = canonical_server_url(server_url)
    result = LoopbackResult()
    done = threading.Event()

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence default stderr access log
            pass

        def _respond(self, status: int, body: bytes):
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path != "/callback":
                self._respond(204, b"")
                return
            params = parse_qs(parsed.query, keep_blank_values=True)
            if any(len(params.get(name, [])) > 1 for name in ("code", "state", "iss")):
                self._respond(400, _ERROR_HTML)
                return
            got_state = (params.get("state") or [""])[0]
            if not secrets.compare_digest(got_state.encode(), state.encode()):
                self._respond(400, _ERROR_HTML)
                return
            issuer = (params.get("iss") or [""])[0]
            if not issuer or canonical_server_url(issuer) != expected_issuer:
                result.error = issuer_mismatch_message(
                    expected_issuer, canonical_server_url(issuer) if issuer else None
                )
                self._respond(400, _ERROR_HTML)
                done.set()
                return
            code = (params.get("code") or [""])[0]
            if not code:
                result.error = "callback missing code"
                self._respond(400, _ERROR_HTML)
                done.set()
                return
            result.code = code
            self._respond(200, _SUCCESS_HTML)
            done.set()

    # Port 0 → OS assigns a free ephemeral port. Bind to loopback only.
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    server_thread.start()

    query = urlencode(
        {
            "port": port,
            "state": state,
            "code_challenge": code_challenge_for(verifier),
            "code_challenge_method": "S256",
            **(extra_params or {}),
        }
    )
    start_url = server_url.rstrip("/") + "/cli/auth/start?" + query
    try:
        opened = webbrowser.open(start_url) if open_browser else False
        # ALWAYS print the URL, whether or not the auto-open reported success.
        # `webbrowser.open()`'s return value is not evidence that a browser
        # actually surfaced: the macOS backend returns `not rc` from the
        # `osascript` pipe, so it says True whenever osascript merely
        # dispatched, and the Unix backends return True on a zero exit from a
        # launcher that may have gone to a text browser or nowhere at all.
        # Gating the print on it withheld the one thing the user needs in
        # exactly the case where the browser did not come up — leaving a
        # silent wait until the timeout with no URL on screen to click.
        # `start_url` carries the loopback `port` and `state`, so it is the
        # only form that can complete the flow; printing it costs one line
        # when the browser did open.
        print(f"Open this URL in your browser to continue:\n  {start_url}")
        if not opened and open_browser:
            print("(could not launch a browser automatically)")
        print(f"Waiting up to {int(timeout)}s for you to finish signing in in the browser.")
        if not done.wait(timeout=timeout):
            raise TimeoutError(f"timed out after {int(timeout)}s waiting for browser sign-in")
    finally:
        httpd.shutdown()
        httpd.server_close()

    if result.error:
        raise RuntimeError(result.error)
    if not result.code:
        raise RuntimeError("no code captured")
    return CapturedLogin(code=result.code, code_verifier=verifier)
