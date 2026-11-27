import argparse
import json
import re
import time
from functools import partial
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import Browser, ConsoleMessage, Error, Page, Request, Response, sync_playwright

CHAT_URL = re.compile(r"(session=|/chat/)[A-Za-z0-9_-]{6,}")


class Run:
    def __init__(self, run: Path, config: dict) -> None:
        self.dir = run
        self.config = config
        self.state = json.loads((run / "state.json").read_text())
        self.base = self.state["url"]
        self.host = urlsplit(self.base).hostname
        self.evidence = run / "checks" / "evidence"
        self.evidence.mkdir(parents=True, exist_ok=True)
        self.timeout = config["answer_timeout_seconds"]

    def context(self, browser: Browser, persona: str) -> Any:
        ctx = browser.new_context(viewport={"width": 1400, "height": 900})
        ctx.add_cookies(
            [
                {
                    "name": "access_token",
                    "value": self.state["personas"][persona]["session_token"],
                    "domain": self.host,
                    "path": "/",
                    "httpOnly": True,
                    "secure": True,
                    "sameSite": "Lax",
                }
            ]
        )
        return ctx

    def api(self, persona: str) -> httpx.Client:
        token = self.state["personas"][persona]["session_token"]
        return httpx.Client(base_url=self.base, timeout=60, headers={"Authorization": f"Bearer {token}"})

    def messages(self, persona: str, chat_id: str) -> list[dict]:
        with self.api(persona) as client:
            response = client.get(f"/api/chat/sessions/{chat_id}/messages")
            if response.status_code != 200:
                return []
            body = response.json()
            return body if isinstance(body, list) else body.get("messages") or body.get("items") or []

    def status(self, persona: str, chat_id: str) -> dict:
        with self.api(persona) as client:
            response = client.get(f"/api/chat/sessions/{chat_id}/status")
            return response.json() if response.status_code == 200 else {"http": response.status_code}

    def shot(self, page: Page, name: str) -> str:
        path = self.evidence / f"{name}.png"
        page.screenshot(path=str(path), full_page=True)
        return str(path.relative_to(self.dir))


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def watch(page: Page) -> dict:
    log: dict = {"console_errors": [], "page_errors": [], "http_5xx": [], "ws_sent": [], "cancel_requests": []}

    def on_console(message: ConsoleMessage) -> None:
        if message.type == "error":
            log["console_errors"].append(message.text[:300])

    def on_page_error(error: Error) -> None:
        log["page_errors"].append(str(error)[:300])

    def on_response(response: Response) -> None:
        if response.status >= 500:
            log["http_5xx"].append(f"{response.status} {response.request.method} {urlsplit(response.url).path}")

    def on_request(request: Request) -> None:
        if "/turns/cancel" in request.url:
            log["cancel_requests"].append(f"{request.method} {urlsplit(request.url).path}")

    page.on("console", on_console)
    page.on("pageerror", on_page_error)
    page.on("response", on_response)
    page.on("request", on_request)

    def on_socket(ws: Any) -> None:
        ws.on(
            "framesent",
            lambda payload: log["ws_sent"].append((payload if isinstance(payload, str) else "<binary>")[:400]),
        )

    page.on("websocket", on_socket)
    return log


def chat_id_from(page: Page) -> str | None:
    match = re.search(r"[?&]session=([A-Za-z0-9_-]{6,})", page.url) or re.search(r"/chat/([A-Za-z0-9_-]{6,})", page.url)
    return match.group(1) if match else None


def dismiss_tour(page: Page) -> None:
    for name in ("I'll explore on my own", "Hide getting started"):
        button = page.get_by_role("button", name=name)
        if button.count():
            try:
                button.first.click(timeout=3000)
            except Exception:
                pass


def composer(page: Page) -> Any:
    return page.get_by_role("textbox", name="Message")


def send_button(page: Page) -> Any:
    return page.get_by_role("button", name=re.compile(r"^send", re.I)).first


def stop_button(page: Page) -> Any:
    return page.get_by_role("button", name=re.compile(r"^stop", re.I)).first


def wait_idle(run: Run, page: Page, chat_id: str | None, min_assistant: int = 1) -> dict:
    deadline = time.time() + run.timeout
    while time.time() < deadline:
        if chat_id:
            status = run.status("user", chat_id)
            busy = status.get("state") not in ("idle", None) or any(
                t.get("state") in ("running", "queued") for t in status.get("turns") or []
            )
            assistants = [m for m in run.messages("user", chat_id) if m.get("role") == "assistant"]
            if not busy and len(assistants) >= min_assistant:
                return status
        time.sleep(run.config["poll_seconds"])
    return {"timeout": True}


CANCEL_FRAME = re.compile(r'"(type|action|op|kind)"\s*:\s*"[^"]*(cancel|stop)', re.I)


def cancel_frames(log: dict) -> list[str]:
    return [f for f in log["ws_sent"] if CANCEL_FRAME.search(f)]


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(message.get("text") or "")


def says_ok(message: dict) -> bool:
    return message.get("role") == "assistant" and re.fullmatch(r"\W*ok\W*", text_of(message).strip(), re.I) is not None


def errors(log: dict) -> dict:
    return {k: log[k] for k in ("console_errors", "page_errors", "http_5xx")}


def check_pages(run: Run, browser: Browser, deadline: float) -> list[dict]:
    results = []
    for persona, paths in run.config["pages"].items():
        ctx = run.context(browser, persona)
        for path in paths:
            if time.time() > deadline:
                results.append(
                    {
                        "check": "page_console",
                        "persona": persona,
                        "path": path,
                        "result": "blocked",
                        "reason": "harness: past the checks deadline",
                    }
                )
                continue
            page = ctx.new_page()
            log = watch(page)
            started = time.time()
            status = None
            harness = ""
            try:
                response = page.goto(run.base + path, wait_until="networkidle", timeout=45000)
                status = response.status if response else None
            except Exception as exc:
                harness = f"harness: page did not load: {exc}"[:300]
            name = f"page_{persona}_{path.strip('/').replace('/', '_') or 'root'}"
            failed = log["page_errors"] or log["http_5xx"] or log["console_errors"]
            outcome = "blocked" if harness else ("fail" if failed else "pass")
            results.append(
                {
                    "check": "page_console",
                    "persona": persona,
                    "path": path,
                    "status": status,
                    "final_path": urlsplit(page.url).path,
                    "load_s": round(time.time() - started, 1),
                    **errors(log),
                    "evidence": run.shot(page, name),
                    "result": outcome,
                    "reason": harness,
                }
            )
            page.close()
        ctx.close()
    return results


def activate_twice(page: Page, mode: str, log: dict) -> None:
    box = composer(page)
    if mode == "enter":
        box.press("Enter")
        box.press("Enter")
    elif mode == "dblclick":
        send_button(page).dblclick()
    elif mode == "same_spot_two_clicks":
        box_rect = send_button(page).bounding_box()
        if not box_rect:
            raise RuntimeError("Send button has no bounding box")
        x = box_rect["x"] + box_rect["width"] / 2
        y = box_rect["y"] + box_rect["height"] / 2
        page.mouse.click(x, y)
        time.sleep(0.08)
        page.mouse.click(x, y)
    elif mode == "click_twice_in_one_task":
        page.evaluate("""() => {
          const b = [...document.querySelectorAll('button')].find(x => /^send/i.test((x.getAttribute('aria-label')||x.textContent||'').trim()));
          if (!b) throw new Error('no send button');
          b.click(); b.click();
        }""")
    else:
        log["page_errors"].append(f"unknown mode {mode}")


def check_double_send(run: Run, browser: Browser, mode: str) -> dict:
    ctx = run.context(browser, "user")
    page = ctx.new_page()
    log = watch(page)
    marker = f"{run.state['prefix']}dbl-{mode}-{int(time.time())}"
    page.goto(run.base + "/chat", wait_until="networkidle", timeout=45000)
    dismiss_tour(page)
    composer(page).click()
    composer(page).fill(f"{marker}: reply with the single word OK and nothing else.")
    activate_twice(page, mode, log)
    page.wait_for_url(CHAT_URL, timeout=30000)
    chat_id = chat_id_from(page)
    end = wait_idle(run, page, chat_id)
    page.reload(wait_until="networkidle")
    rows = run.messages("user", chat_id) if chat_id else []
    users = [m for m in rows if m.get("role") == "user" and marker in json.dumps(m)]
    assistants = [m for m in rows if m.get("role") == "assistant"]
    answered = bool(assistants) and says_ok(assistants[-1])
    cancels = log["cancel_requests"] + cancel_frames(log)
    bubbles = page.get_by_text(marker).count()
    reasons = []
    if len(users) != 1 or bubbles > 1:
        reasons.append(f"{len(users)} user messages, {bubbles} bubbles after reload")
    if cancels:
        reasons.append("the second activation sent a cancel")
    if not answered or end.get("timeout"):
        reasons.append("no complete answer")
    ctx_result = {
        "check": f"double_send_{mode}",
        "chat_id": chat_id,
        "user_messages": len(users),
        "assistant_messages": len(assistants),
        "answered": answered,
        "cancel_signals": cancels,
        "bubbles_after_reload": bubbles,
        "end_status": end,
        **errors(log),
        "evidence": run.shot(page, f"double_send_{mode}"),
        "result": "fail" if reasons else "pass",
        "reasons": reasons,
    }
    ctx.close()
    return ctx_result


def one_double_send(run: Run, browser: Browser, mode: str) -> list[dict]:
    return [check_double_send(run, browser, mode)]


def check_stop_reload(run: Run, browser: Browser) -> dict:
    ctx = run.context(browser, "user")
    page = ctx.new_page()
    log = watch(page)
    marker = f"{run.state['prefix']}stop-{int(time.time())}"
    page.goto(run.base + "/chat", wait_until="networkidle", timeout=45000)
    dismiss_tour(page)
    composer(page).click()
    composer(page).fill(
        f"{marker}: write the numbers from 1 to 400, one per line, with the English word for each. No tools."
    )
    composer(page).press("Enter")
    page.wait_for_url(CHAT_URL, timeout=30000)
    chat_id = chat_id_from(page)
    stopped = False
    try:
        stop_button(page).wait_for(state="visible", timeout=90000)
        time.sleep(run.config["stream_before_stop_seconds"])
        stop_button(page).click()
        stopped = True
        stop_button(page).wait_for(state="hidden", timeout=30000)
    except Exception as exc:
        log["page_errors"].append(f"stop: {exc}"[:300])
    page.reload(wait_until="networkidle")
    status_after = run.status("user", chat_id) if chat_id else {}
    stop_recorded = bool(log["cancel_requests"] or cancel_frames(log)) or any(
        t.get("state") in ("stopped", "cancelled") for t in status_after.get("turns") or []
    )
    composer_enabled = composer(page).is_enabled()
    after_reload = run.shot(page, "stop_reload_after")
    before = [m for m in run.messages("user", chat_id) if m.get("role") == "assistant"] if chat_id else []
    end: dict = {}
    answered = False
    if composer_enabled:
        composer(page).fill(f"{marker}-follow: reply with the single word OK.")
        composer(page).press("Enter")
        end = wait_idle(run, page, chat_id, min_assistant=len(before) + 1)
        rows = run.messages("user", chat_id) if chat_id else []
        answered = bool(rows) and says_ok(rows[-1])
    stopped_answer = next((m for m in reversed(before) if m.get("role") == "assistant"), {})
    reasons = []
    if not stopped:
        reasons.append("Stop was never clickable")
    if stopped and not stop_recorded:
        reasons.append("no cancel request and no stopped turn after Stop")
    if not composer_enabled:
        reasons.append("composer disabled after reload")
    if composer_enabled and not answered:
        reasons.append("follow-up not answered")
    result = {
        "check": "stop_reload",
        "chat_id": chat_id,
        "stopped": stopped,
        "stop_recorded": stop_recorded,
        "status_after_reload": status_after,
        "composer_enabled_after_reload": composer_enabled,
        "follow_up_answered": answered,
        "stopped_answer_fields": sorted(stopped_answer.keys()),
        "end_status": end,
        **errors(log),
        "evidence": [after_reload, run.shot(page, "stop_reload_follow")],
        "result": "fail" if reasons else "pass",
        "reasons": reasons,
    }
    ctx.close()
    return result


def log_step(run: Run, name: str, start: str) -> None:
    with open(run.dir / "runs.jsonl", "a") as f:
        f.write(json.dumps({"step": f"check:{name}", "start": start, "end": now()}) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Scripted browser checks of the daily run: page console errors, double Send, Stop and reload."
    )
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("daily_config.json"))
    parser.add_argument("checks", nargs="*", default=["pages", "double_send", "stop_reload"])
    args = parser.parse_args()
    run = Run(args.run_dir, json.loads(args.config.read_text()))
    results: list[dict] = []
    deadline = time.time() + run.config["checks_deadline_minutes"] * 60
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel=run.config["browser_channel"], headless=True)
            for name in args.checks:
                start = now()
                jobs: list[tuple[str, Callable[[], list[dict]]]]
                if name == "pages":
                    jobs = [("page_console", lambda: check_pages(run, browser, deadline))]
                elif name == "double_send":
                    jobs = [
                        (f"double_send_{mode}", partial(one_double_send, run, browser, mode))
                        for mode in run.config["double_send_modes"]
                    ]
                elif name == "stop_reload":
                    jobs = [("stop_reload", lambda: [check_stop_reload(run, browser)])]
                else:
                    jobs = []
                    results.append({"check": name, "result": "blocked", "reason": "harness: unknown check"})
                for label, job in jobs:
                    if time.time() > deadline:
                        results.append(
                            {"check": label, "result": "blocked", "reason": "harness: past the checks deadline"}
                        )
                        continue
                    try:
                        results += job()
                    except Exception as exc:
                        results.append(
                            {
                                "check": label,
                                "result": "blocked",
                                "reason": f"harness: {type(exc).__name__}: {exc}"[:400],
                            }
                        )
                log_step(run, name, start)
            browser.close()
    except Exception as exc:
        results.append(
            {"check": "browser", "result": "blocked", "reason": f"harness: {type(exc).__name__}: {exc}"[:400]}
        )
    out = run.dir / "checks" / "results.json"
    out.write_text(json.dumps(results, indent=1))
    for r in results:
        print(
            r["check"],
            r.get("persona", ""),
            r.get("path", ""),
            r["result"],
            "; ".join(r.get("reasons", [])) or r.get("reason", ""),
        )


main()
