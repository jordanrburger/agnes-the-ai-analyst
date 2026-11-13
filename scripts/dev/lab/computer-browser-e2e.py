from __future__ import annotations

import argparse
import contextlib
import http.server
import json
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qs

import httpx

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

DESCRIPTION = (
    "Drive the computer's browser helper (app/computer/vault-extension) in a real Chromium against a running "
    "local Agnes: a saved login filled into a test sign-in form through POST .../logins/fill, the refusals for "
    "a form that posts elsewhere and a page on another site, and a taught task recorded from real clicks and "
    "typing, saved as a draft skill and replayed. Only the Incus guest is missing: the computer is a row marked "
    "running, the browser runs here and the helper's settings are written the way the runner writes them. "
    "Needs the server's DATABASE_URL, AGNES_VAULT_KEY, TESTING and the computers, computer_browser, "
    "computer_logins and computer_teach switches on."
)

SITE_HOST = "login.localhost"
OTHER_HOST = "elsewhere.localhost"
OWNER_EMAIL = "dev@localhost"
E2E_IMAGE = "agnes-computer/browser-e2e"
USERNAME = "e2e-user@example.com"
PASSWORD = "e2e-Secret-Value-41"
SESSION_COOKIE = "e2e-cookie-value-77"

PAGES = {
    "/login": """<!doctype html><title>Sign in</title><h1>Sign in</h1>
<form action="/session" method="post">
<label>Email <input type="email" name="email" autocomplete="username"></label>
<label>Password <input type="password" name="password" autocomplete="current-password"></label>
<button type="submit">Sign in</button></form>""",
    "/posts-elsewhere": f"""<!doctype html><title>Sign in</title><h1>Sign in</h1>
<form action="https://{OTHER_HOST}:{{port}}/session" method="post">
<label>Email <input type="email" name="email" autocomplete="username"></label>
<label>Password <input type="password" name="password" autocomplete="current-password"></label>
<button type="submit">Sign in</button></form>""",
    "/task": """<!doctype html><title>Orders</title><h1>Orders</h1>
<label>Order number <input type="text" name="order" aria-label="Order number"></label>
<button type="button" id="find" onclick="document.getElementById('result').textContent='Found order ' + document.querySelector('input[name=order]').value">Find order</button>
<p id="result" role="status"></p>""",
    "/signin": """<!doctype html><title>Signed in</title><h1>Welcome</h1>
<script>localStorage.setItem("e2e-theme", "dark")</script>""",
}


class Site(http.server.BaseHTTPRequestHandler):
    port = 0
    posted: ClassVar[list[dict[str, Any]]] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send(self, status: int, body: str) -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/account":
            cookie = self.headers.get("Cookie") or ""
            who = "Signed in as e2e" if f"session={SESSION_COOKIE}" in cookie else "Not signed in"
            self._send(200, f"<!doctype html><title>Account</title><p id=who>{who}</p>")
            return
        if path == "/signin":
            data = PAGES[path].encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Set-Cookie", f"session={SESSION_COOKIE}; Path=/; Secure; HttpOnly; Max-Age=3600")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        page = PAGES.get(path)
        if page is None:
            self._send(404, "<!doctype html><title>Not found</title>")
            return
        self._send(200, page.replace("{port}", str(self.port)))

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(length).decode())
        Site.posted.append({key: values[0] for key, values in form.items()})
        self._send(200, "<!doctype html><title>Signed in</title><h1>Signed in</h1>")


def _certificate(directory: Path) -> tuple[Path, Path]:
    cert, key = directory / "site.crt", directory / "site.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            f"/CN={SITE_HOST}",
            "-addext",
            f"subjectAltName=DNS:{SITE_HOST},DNS:{OTHER_HOST}",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


@contextlib.contextmanager
def _site(directory: Path) -> Iterator[int]:
    cert, key = _certificate(directory)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    Site.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Site.port
    finally:
        server.shutdown()


def _computer(origin: str) -> tuple[dict[str, Any], str]:
    from app.auth.jwt import create_access_token
    from app.chat.types import Surface
    from src.computers import logins
    from src.repositories import chat_session_repo, computers_repo, users_repo

    user = users_repo().get_by_email(OWNER_EMAIL)
    if user is None:
        raise SystemExit(f"no user {OWNER_EMAIL}; run against a LOCAL_DEV_MODE instance that has served a request")
    repo = computers_repo()
    for old in repo.list_for_owner(user["id"]):
        if old["image"] == E2E_IMAGE:
            logins.forget_computer(old["id"], lambda: None)
            repo.delete(old["id"])
    if repo.get_default(user["id"]) is not None:
        raise SystemExit(f"{OWNER_EMAIL} already has a default computer; run against a disposable instance")
    computer = repo.create(user["id"], "Browser e2e", "container", E2E_IMAGE, 2, 4096, 20, True)
    computer = repo.update(computer["id"], status="running", allowed_origins=[origin])
    session = chat_session_repo().create_session(user_email=OWNER_EMAIL, surface=Surface.WEB, title="computer e2e")
    session_id = getattr(session, "id", None) or session["id"]
    token = create_access_token(
        user_id=user["id"],
        email=OWNER_EMAIL,
        expires_delta=timedelta(hours=1),
        typ="session",
        extra_claims={"scope": "chat", "chat_session_id": session_id},
    )
    logins.extension_token(computer["id"])
    return computer, token


def _settings(agnes: str, computer_id: str, screens: bool, role: str) -> dict[str, Any]:
    from src.computers import logins

    settings: dict[str, Any] = {
        "agnesUrl": agnes,
        "computerId": computer_id,
        "token": logins.extension_token(computer_id),
        "logins": True,
        "teach": not screens or role == "owner",
    }
    if screens:
        settings.update({"store": True, "role": role, "profile": "owner" if role == "owner" else "default"})
    return settings


def _browser(
    playwright: Any, work: Path, name: str, settings: dict[str, Any], chromium: str | None, headed: bool
) -> Any:
    target = work / f"extension-{name}"
    shutil.copytree(REPO_ROOT / "app" / "computer" / "vault-extension", target)
    (target / "config.json").write_text(json.dumps(settings))
    launch = ["--no-sandbox", "--ignore-certificate-errors", f"--disable-extensions-except={target}"]
    launch.append(f"--load-extension={target}")
    if not headed:
        launch.append("--headless=new")
    return playwright.chromium.launch_persistent_context(
        str(work / f"profile-{name}"),
        executable_path=chromium or None,
        headless=False,
        args=launch,
        ignore_default_args=["--disable-extensions"],
        ignore_https_errors=True,
    )


def _page(report: Report, context: Any, name: str) -> Any:
    worker = (
        context.service_workers[0]
        if context.service_workers
        else context.wait_for_event("serviceworker", timeout=15000)
    )
    report.check(f"Chromium loads the helper extension ({name} browser)", "chrome-extension://" in worker.url)
    return context.pages[0] if context.pages else context.new_page()


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.rows.append((name, ok, detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}{f'  ({detail})' if detail else ''}", flush=True)

    @property
    def failed(self) -> int:
        return sum(1 for _, ok, _ in self.rows if not ok)


def _wait(predicate: Callable[[], Any], seconds: float, step: float = 0.5) -> Any:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(step)
    return predicate()


def _fill_checks(
    report: Report, person: httpx.Client, api: httpx.Client, page: Any, computer_id: str, base: str, out: Path
) -> None:
    seen = _wait(lambda: person.get(f"/api/v1/computers/{computer_id}/logins/check").json().get("connected"), 30)
    report.check("the helper connects to Agnes (agnes computer logins check)", bool(seen))

    page.goto(f"{base}/login")
    page.wait_for_load_state("domcontentloaded")
    answer = api.post(f"/api/v1/computers/{computer_id}/logins/fill", json={"site": base}, timeout=60)
    body = answer.json()
    report.check(
        "computer_fill_login answers the site and the fields, never a value",
        answer.status_code == 200 and body.get("fields") == ["username", "password"] and PASSWORD not in answer.text,
        f"{answer.status_code} {answer.text[:200]}",
    )
    typed = (page.input_value("input[name=email]"), page.input_value("input[name=password]"))
    report.check("the saved username and password are typed into the sign-in form", typed == (USERNAME, PASSWORD))
    page.screenshot(path=str(out / "fill-login.png"))
    page.click("button[type=submit]")
    page.wait_for_load_state("domcontentloaded")
    report.check(
        "the form posts the filled values to its own site",
        bool(Site.posted) and Site.posted[-1] == {"email": USERNAME, "password": PASSWORD},
    )

    page.goto(f"{base}/posts-elsewhere")
    page.wait_for_load_state("domcontentloaded")
    refused = api.post(f"/api/v1/computers/{computer_id}/logins/fill", json={"site": base}, timeout=60)
    report.check(
        "a form that posts to another site is refused and nothing is typed",
        refused.status_code == 409
        and refused.json().get("detail", {}).get("code") == "form_posts_elsewhere"
        and page.input_value("input[name=password]") == ""
        and page.input_value("input[name=email]") == "",
        f"{refused.status_code} {refused.text[:160]}",
    )

    other = base.replace(SITE_HOST, OTHER_HOST)
    page.goto(f"{other}/login")
    page.wait_for_load_state("domcontentloaded")
    mismatch = api.post(f"/api/v1/computers/{computer_id}/logins/fill", json={"site": base}, timeout=60)
    report.check(
        "a page on another site gets no password",
        mismatch.status_code == 409
        and mismatch.json().get("detail", {}).get("code") == "origin_mismatch"
        and page.input_value("input[name=password]") == ""
        and page.input_value("input[name=email]") == "",
        f"{mismatch.status_code} {mismatch.text[:160]}",
    )


def _hold(report: Report, api: httpx.Client, computer_id: str) -> None:
    held = api.post(f"/api/v1/computers/{computer_id}/take-control")
    report.check(
        "the owner takes control of the screen", held.status_code == 200, f"{held.status_code} {held.text[:160]}"
    )


def _hand_back(report: Report, api: httpx.Client, computer_id: str) -> None:
    back = api.post(f"/api/v1/computers/{computer_id}/hand-back", json={})
    report.check("the owner hands the screen back", back.status_code == 200, f"{back.status_code} {back.text[:160]}")


def _teach_checks(report: Report, api: httpx.Client, page: Any, computer_id: str, base: str, out: Path) -> None:
    unheld = api.post(f"/api/v1/computers/{computer_id}/teach/start")
    report.check(
        "teaching without holding the screen is refused",
        unheld.status_code == 409 and unheld.json().get("detail", {}).get("code") == "screen_not_held",
        unheld.text[:160],
    )
    _hold(report, api, computer_id)
    started = api.post(f"/api/v1/computers/{computer_id}/teach/start")
    report.check("a recording starts once the owner holds the screen", started.status_code == 201, started.text[:200])
    recording_id = started.json().get("id", "")
    page.goto(f"{base}/login")
    page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(3000)
    page.fill("input[name=email]", "someone@example.com")
    page.dispatch_event("input[name=email]", "change")
    page.fill("input[name=password]", "typed-by-hand-secret")
    page.dispatch_event("input[name=password]", "change")
    page.goto(f"{base}/task")
    page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(1500)
    page.click("input[name=order]")
    page.fill("input[name=order]", "A-1042")
    page.dispatch_event("input[name=order]", "change")
    page.click("#find")
    page.wait_for_timeout(2500)

    steps = _wait(
        lambda: (
            (api.get(f"/api/v1/computers/{computer_id}/teach/{recording_id}").json().get("steps") or [])
            if recording_id
            else []
        ),
        15,
    )
    kinds = [step.get("kind") for step in steps]
    report.check(
        "the recorder reports navigations, clicks and typed text as steps",
        "navigate" in kinds and "click" in kinds and "type" in kinds,
        ", ".join(f"{s.get('kind')}:{s.get('text') or s.get('url') or ''}"[:60] for s in steps),
    )
    raw = json.dumps(steps)
    report.check("a typed password is never recorded", "typed-by-hand-secret" not in raw and PASSWORD not in raw)

    saved = api.post(
        f"/api/v1/computers/{computer_id}/teach/stop",
        json={"name": f"find-order-e2e-{int(time.time())}", "recording_id": recording_id},
    )
    report.check("the recording is saved as a private draft skill", saved.status_code == 201, saved.text[:240])
    _hand_back(report, api, computer_id)

    page.goto(f"{base}/login")
    page.wait_for_load_state("domcontentloaded")
    tested = api.post(f"/api/v1/computers/{computer_id}/teach/{recording_id}/test")
    report.check("a test run starts", tested.status_code == 202, tested.text[:200])

    def finished() -> dict[str, Any] | None:
        row = api.get(f"/api/v1/computers/{computer_id}/teach/{recording_id}").json()
        return row if row.get("test_status") not in (None, "running") else None

    final = _wait(finished, 120, 1)
    report_rows = (final or {}).get("test_report") or []
    report.check(
        "the replay passes every step in the real browser",
        bool(final) and final.get("test_status") == "passed" and all(r.get("status") == "passed" for r in report_rows),
        json.dumps({"status": (final or {}).get("test_status"), "report": report_rows})[:400],
    )
    page.screenshot(path=str(out / "teach-replay.png"))
    found = page.locator("#result").text_content() if page.url.endswith("/task") else None
    report.check("the replayed click left the page in the taught state", found == "Found order A-1042", str(found))


def _store_checks(report: Report, api: httpx.Client, owner: Any, agent: Any, computer_id: str, base: str) -> None:
    _hold(report, api, computer_id)
    owner.goto(f"{base}/signin")
    owner.wait_for_load_state("load")
    owner.wait_for_timeout(2500)
    _hand_back(report, api, computer_id)
    stored = _wait(
        lambda: [
            site
            for site in api.get(f"/api/v1/computers/{computer_id}/login-store").json().get("sites", [])
            if site.get("origin") == base and site.get("cookies") and site.get("local_items")
        ],
        30,
    )
    listing = api.get(f"/api/v1/computers/{computer_id}/login-store").text
    report.check(
        "Hand back captures the owner's cookies and local storage for the site, and the list shows no value",
        bool(stored) and SESSION_COOKIE not in listing and "dark" not in listing,
        listing[:240],
    )
    agent.goto(f"{base}/account")
    agent.wait_for_load_state("domcontentloaded")

    def signed_in() -> str | None:
        agent.reload()
        agent.wait_for_load_state("domcontentloaded")
        text = agent.locator("#who").text_content()
        return text if text == "Signed in as e2e" else None

    who = _wait(signed_in, 30, 3)
    report.check("the agent's browser opens the site already signed in", who == "Signed in as e2e", str(who))
    theme = agent.evaluate("localStorage.getItem('e2e-theme')")
    report.check("the agent's browser gets the owner's local storage for the site", theme == "dark", str(theme))


def _clean(work: Path, out: Path) -> None:
    for child in work.iterdir():
        if child == out:
            continue
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
    if out.parent != work:
        work.rmdir()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--agnes", default="http://127.0.0.1:9100", help="the running local Agnes")
    parser.add_argument("--out", default="", help="directory for screenshots (default: a temporary one)")
    parser.add_argument("--chromium", default="", help="Chromium executable (default: Playwright's own Chromium)")
    parser.add_argument("--headed", action="store_true", help="show the browser instead of the new headless mode")
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright

    work = Path(tempfile.mkdtemp(prefix="agnes-computer-e2e-"))
    out = Path(args.out) if args.out else work / "evidence"
    out.mkdir(parents=True, exist_ok=True)
    from src.computers.config import screens_enabled

    screens = screens_enabled()
    print(f"computer_screens is {'on: an owner and an agent browser' if screens else 'off: one browser'}", flush=True)
    try:
        report = Report()
        with _site(work) as port:
            base = f"https://{SITE_HOST}:{port}"
            computer, token = _computer(base)
            agent = httpx.Client(base_url=args.agnes, headers={"Authorization": f"Bearer {token}"}, timeout=30)
            with agent, httpx.Client(base_url=args.agnes, timeout=30) as api:
                for row in api.get(f"/api/v1/computers/{computer['id']}/logins").json():
                    api.delete(f"/api/v1/computers/{computer['id']}/logins/{row['id']}")
                added = api.post(
                    f"/api/v1/computers/{computer['id']}/logins",
                    json={"origin": base, "label": "e2e", "username": USERNAME, "password": PASSWORD},
                )
                report.check("a login is saved for the test site", added.status_code == 201, added.text[:200])
                with sync_playwright() as playwright:
                    browse = (args.chromium, args.headed)
                    agent_ctx = _browser(
                        playwright, work, "agent", _settings(args.agnes, computer["id"], screens, "agent"), *browse
                    )
                    owner_ctx = None
                    try:
                        agent_page = _page(report, agent_ctx, "agent")
                        owner_page = agent_page
                        if screens:
                            owner_ctx = _browser(
                                playwright,
                                work,
                                "owner",
                                _settings(args.agnes, computer["id"], screens, "owner"),
                                *browse,
                            )
                            owner_page = _page(report, owner_ctx, "owner")
                        _fill_checks(report, api, agent, agent_page, computer["id"], base, out)
                        _teach_checks(report, api, owner_page, computer["id"], base, out)
                        if screens:
                            _store_checks(report, api, owner_page, agent_page, computer["id"], base)
                    finally:
                        agent_ctx.close()
                        if owner_ctx is not None:
                            owner_ctx.close()
    finally:
        _clean(work, out)
    print(f"\n{len(report.rows) - report.failed} passed, {report.failed} failed; screenshots in {out}")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
