"""Open a published prototype artifact in a real browser and walk it.

Loads the reader link at each width and theme, finds the prototype document
inside the reader's sandbox, checks the document around the prototype and
its expand and return by button and keyboard, then, expanded,
reaches every recorded screen by clicking (an
in-app link when the screen shows one, else the prototype's own Recorded
screens menu), starts a new chat and sends a message to see the Simulated mark, and writes
screenshots and ``summary.json`` with every console error, uncaught error and
Content-Security-Policy violation seen.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from prototype_artifact_checks import (
    document_checks,
    edit_mode_check,
    expand,
    fill_check,
    focus_check,
    locked_composers,
    missing_check,
    send_check,
    answer_check,
    simulated_success_check,
)

RECORDING_ID = "agnes-prototype-recording"
WIDTHS = {1440: 900, 768: 1024, 375: 812}
WATCH_VIOLATIONS = """
(() => {
  window.__prototypeViolations = [];
  window.__prototypeErrors = [];
  window.addEventListener('error', (e) => window.__prototypeErrors.push(String(e.message)));
  window.addEventListener('unhandledrejection', (e) => window.__prototypeErrors.push(String(e.reason)));
  document.addEventListener('securitypolicyviolation', (e) => {
    window.__prototypeViolations.push(`${e.violatedDirective} ${e.blockedURI} ${e.sourceFile}:${e.lineNumber}:${e.columnNumber} ${e.sample}`);
  });
})();
"""
SCREEN_TEXT = "() => (document.getElementById('agnes-spa')?.innerText || '').trim().length"
MARKS_TEXT = (
    "() => document.querySelector('agnes-prototype-marks')?.shadowRoot?.querySelector('.latest')?.textContent || ''"
)
CRASH_TEXT_CHARS = 400
CRASH_WORDS = ("Something went wrong", "Unexpected Application Error")


def prototype_frame(page: Any) -> Any:
    for _ in range(120):
        for frame in page.frames:
            try:
                if frame.evaluate(f"() => !!document.getElementById('{RECORDING_ID}')"):
                    return frame
            except Exception:
                continue
        page.wait_for_timeout(500)
    raise RuntimeError("no prototype document found in the reader")


def open_menu(frame: Any) -> None:
    frame.locator("agnes-prototype-marks button[aria-expanded]").click()


def reach(frame: Any, path: str, title: str) -> str:
    link = frame.locator(f'#agnes-spa a[href="{path}"]:visible, #agnes-rail a[href="{path}"]:visible').first
    if link.count():
        try:
            link.click(timeout=3000)
            return "link"
        except Exception:
            pass
    open_menu(frame)
    frame.locator("agnes-prototype-marks .panel").get_by_title(path, exact=True).first.click()
    return "menu"


def reach_path(frame: Any, path: str) -> str:
    return reach(frame, path, path)


def walk(page: Any, frame: Any, out: Path, label: str, pages: list[dict[str, str]]) -> list[dict[str, Any]]:
    screens = []
    for index, screen in enumerate(pages):
        try:
            how = reach(frame, screen["path"], screen["title"])
        except Exception as exc:
            screens.append(
                {
                    "path": screen["path"],
                    "reached_by": f"failed: {str(exc).splitlines()[0]}",
                    "text_chars": 0,
                    "crashed": True,
                    "shot": "",
                }
            )
            continue
        page.wait_for_timeout(1500)
        text = frame.evaluate(SCREEN_TEXT)
        body = frame.evaluate("() => document.body.innerText") if text < CRASH_TEXT_CHARS else ""
        shot = out / f"{label}-{index:02d}.png"
        page.screenshot(path=str(shot))
        locked = locked_composers(frame)
        screens.append(
            {
                "path": screen["path"],
                "reached_by": how,
                "text_chars": text,
                "crashed": any(word in body for word in CRASH_WORDS),
                "shot": shot.name,
                "locked_composers": locked,
            }
        )
    return screens


def simulate_write(page: Any, frame: Any, out: Path, label: str, pages: list[dict[str, str]]) -> dict[str, Any]:
    reach(frame, "/chats", next((p["title"] for p in pages if p["path"] == "/chats"), "/chats"))
    page.wait_for_timeout(1500)
    button = (
        frame.get_by_role("button", name=re.compile("^New chat$"))
        .or_(frame.get_by_role("link", name=re.compile("^New chat$")))
        .first
    )
    if not button.count():
        page.screenshot(path=str(out / f"{label}-simulated.png"))
        return {"clicked": False, "marks": frame.evaluate(MARKS_TEXT), "simulated": False}
    button.click()
    page.wait_for_timeout(2500)
    page.screenshot(path=str(out / f"{label}-new-chat.png"))
    box = frame.get_by_placeholder(re.compile("^Ask Agnes anything", re.I)).first
    if not box.count():
        return {"clicked": True, "composer": False, "marks": frame.evaluate(MARKS_TEXT), "simulated": False}
    box.click()
    box.type("Prototype write check")
    box.press("Enter")
    page.wait_for_timeout(1500)
    page.screenshot(path=str(out / f"{label}-simulated.png"))
    shown = frame.evaluate(MARKS_TEXT)
    return {"clicked": True, "marks": shown, "simulated": shown.startswith("Simulated")}


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def with_token(token: str, route: Any) -> None:
    route.continue_(headers={**route.request.headers, "authorization": f"Bearer {token}"})


def guarded(check: Any, fallback: dict[str, Any]) -> dict[str, Any]:
    try:
        result: dict[str, Any] = check()
        return result
    except Exception as problem:
        return {**fallback, "error": str(problem).splitlines()[0]}


def collect_errors(into: list[str]) -> Any:
    def keep(message: Any) -> None:
        where = message.location.get("url", "")
        if message.type == "error" and "/embed" in where:
            into.append(f"{message.text} @ {where}")

    return keep


def run(url: str, token: str | None, out: Path, widths: list[int], themes: list[str], full: str) -> dict[str, Any]:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {"url": url, "runs": []}
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except PlaywrightError:
            browser = playwright.chromium.launch(channel="chrome")
        for width in widths:
            for theme in themes:
                label = f"{width}-{theme}"
                context = browser.new_context(
                    viewport={"width": width, "height": WIDTHS.get(width, 900)},
                    color_scheme="dark" if theme == "dark" else "light",
                )
                if token:
                    context.route(f"{origin_of(url)}/**", partial(with_token, token))
                context.add_init_script(WATCH_VIOLATIONS)
                page = context.new_page()
                console: list[str] = []
                page.on("console", collect_errors(console))
                page.goto(url, wait_until="load", timeout=120_000)
                frame = prototype_frame(page)
                page.wait_for_timeout(3000)
                page.screenshot(path=str(out / f"{label}-start.png"))
                pages = json.loads(frame.evaluate(f"() => document.getElementById('{RECORDING_ID}').textContent"))[
                    "pages"
                ]
                chosen = pages if label == full else pages[:14]
                around = document_checks(page, frame, out, label)
                fill_window = guarded(partial(fill_check, frame), {"passed": None})
                expand(page, frame)
                page.wait_for_timeout(800)
                fill_expanded = guarded(partial(fill_check, frame), {"passed": None})
                page.screenshot(path=str(out / f"{label}-expanded-start.png"))
                screens = walk(page, frame, out, label, chosen)
                edit_mode = guarded(partial(edit_mode_check, page, frame), {"edit_field_in_prototype": None})
                success = guarded(
                    partial(simulated_success_check, page, frame, out, label, partial(reach_path, frame)),
                    {"passed": None},
                )
                answered = guarded(
                    partial(answer_check, page, frame, out, label, partial(reach_path, frame)), {"passed": None}
                )
                recorded = {screen["path"] for screen in pages}
                agent_paths = sorted(
                    (path for path in recorded if path.startswith("/agents")), key=lambda path: "open=" not in path
                )
                sent = guarded(
                    partial(send_check, page, frame, out, label, partial(reach_path, frame), agent_paths),
                    {"passed": None},
                )
                missing = guarded(partial(missing_check, page, frame, out, label, recorded), {"passed": None})
                focus = guarded(partial(focus_check, page, frame), {"passed": None})
                write = (
                    simulate_write(page, frame, out, label, pages)
                    if "/chats" in recorded
                    else {"skipped": "/chats is not recorded"}
                )
                violations = frame.evaluate("() => window.__prototypeViolations || []")
                errors = frame.evaluate("() => window.__prototypeErrors || []")
                summary["runs"].append(
                    {
                        "label": label,
                        "screens": screens,
                        "simulated_write": write,
                        "document": around,
                        "edit_mode": edit_mode,
                        "simulated_success": success,
                        "fill_window": fill_window,
                        "fill_expanded": fill_expanded,
                        "send": sent,
                        "answer": answered,
                        "not_recorded": missing,
                        "focus": focus,
                        "console_errors": console,
                        "uncaught_errors": errors,
                        "csp_violations": violations,
                    }
                )
                context.close()
        browser.close()
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument(
        "--token-file", type=Path, help="an agnes CLI token.json whose access_token is sent as a Bearer header"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--widths", default="1440,768,375")
    parser.add_argument("--themes", default="light,dark")
    parser.add_argument("--full", default="1440-light", help="the run that walks every recorded screen")
    args = parser.parse_args(argv)
    token = json.loads(args.token_file.read_text())["access_token"] if args.token_file else None
    summary = run(
        args.url, token, args.out, [int(w) for w in args.widths.split(",")], args.themes.split(","), args.full
    )
    bad = 0
    for item in summary["runs"]:
        crashed = [s["path"] for s in item["screens"] if s["crashed"] or s["text_chars"] < 40]
        unexplained = [
            s["path"]
            for s in item["screens"]
            if any(not text.startswith("In this prototype") for text in s.get("locked_composers", []))
        ]
        defects = [
            name
            for name, failed in (
                ("document or expand", not item["document"]["passed"]),
                ("reader edit mode inside the prototype", item["edit_mode"]["edit_field_in_prototype"]),
                (
                    "success toast or a save kept for a simulated write",
                    item["simulated_success"].get("passed") is False,
                ),
                ("list does not fill the window", item["fill_window"].get("passed") is False),
                ("list does not fill the expanded view", item["fill_expanded"].get("passed") is False),
                ("a send stays at Sending", item["send"].get("passed") is False),
                ("an Inbox answer does nothing visible", item["answer"].get("passed") is False),
                (
                    "a screen the recording lacks shows no Not recorded state",
                    item["not_recorded"].get("passed") is False,
                ),
                ("focus leaves or Escape stays expanded", item["focus"].get("passed") is False),
                ("read-only composer without a reason", bool(unexplained)),
            )
            if failed
        ]
        bad += len(item["console_errors"]) + len(item["uncaught_errors"]) + len(item["csp_violations"]) + len(crashed)
        bad += len(defects)
        print(
            f"{item['label']}: {len(item['screens'])} screens, empty or crashed {crashed or 'none'}, "
            f"console errors {len(item['console_errors'])}, uncaught {len(item['uncaught_errors'])}, "
            f"CSP violations {len(item['csp_violations'])}, simulated write marked "
            f"{item['simulated_write'].get('simulated')}, document {item['document']['passed']}, "
            f"defects {defects or 'none'}"
        )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
