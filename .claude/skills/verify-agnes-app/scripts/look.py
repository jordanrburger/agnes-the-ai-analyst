from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

WIDTHS = {1440: 900, 768: 1024, 375: 812}
THEMES = ("light", "dark")
STEP_TIMEOUT_MS = 10_000
SETTLE_TIMEOUT_MS = 10_000
TEXT_LIMIT = 6000
CLICK_ROLES = ("button", "link", "tab", "menuitem", "option", "checkbox", "radio", "switch", "combobox", "treeitem")
ADMIN_EMAIL = "admin@verify.localhost"
EMAIL_PATTERN = re.compile(r"[a-z0-9._+-]+@[a-z0-9.-]+")
LAYOUT_CHECKS = (Path(__file__).resolve().parent / "layout_checks.js").read_text(encoding="utf-8")
LAYOUT_PROBE_PX = 200
LAYOUT_LINES_PER_KIND = 20
TWO_FRAMES = "() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(null))))"
LAYOUT_KINDS = (
    "page-taller-than-window",
    "page-wider-than-window",
    "content-cut-off",
    "covered-by-floating-element",
    "glued-to-edge",
    "small-click-target",
    "cut-text-not-readable",
)


class LookError(Exception):
    pass


@dataclass
class Step:
    kind: str
    value: str


@dataclass
class Findings:
    landed_url: str = ""
    final_url: str = ""
    text_cell: str = ""
    status: int | None = None
    text: str = ""
    console: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    shots: list[Path] = field(default_factory=list)
    layout: list[dict[str, Any]] = field(default_factory=list)


class StepAction(argparse.Action):
    def __call__(self, parser: Any, namespace: Any, values: Any, option_string: str | None = None) -> None:
        steps = list(getattr(namespace, "steps", None) or [])
        steps.append(Step(self.dest, str(values)))
        namespace.steps = steps


def slug_for(path: str) -> str:
    parts = urlsplit(path)
    raw = (
        (parts.path.strip("/").replace("/", "__") or "home")
        + (f"_{parts.query}" if parts.query else "")
        + (f"_{parts.fragment}" if parts.fragment else "")
    )
    return re.sub(r"[^a-z0-9_-]+", "-", raw.lower()).strip("-")[:80] or "home"


def same_origin_path(url: str, base_url: str) -> str:
    return url[len(base_url) :] or "/" if url.startswith(base_url) else url


def launch_browser(playwright: Any, choice: str) -> tuple[Any, str]:
    from playwright.sync_api import Error as PlaywrightError

    reasons = []
    for name in ("chromium", "chrome"):
        if choice not in ("auto", name):
            continue
        try:
            browser = (
                playwright.chromium.launch() if name == "chromium" else playwright.chromium.launch(channel="chrome")
            )
            return browser, name
        except PlaywrightError as exc:
            reasons.append(f"{name}: {str(exc).splitlines()[0]}")
    raise LookError(
        "no browser: neither Playwright's bundled Chromium nor a system Google Chrome could be started; "
        "install one (.venv/bin/python -m playwright install chromium, or Google Chrome) and run look.sh again ("
        + "; ".join(reasons)
        + ")"
    )


def persona_password(run_dir: Path, email: str) -> str:
    state = run_dir / "state"
    path = state / "admin.password" if email == ADMIN_EMAIL else state / "personas" / email / "password"
    if not path.is_file():
        raise LookError(f"no password for {email} in {path}; create the persona first with persona.sh {email}")
    return path.read_text().strip()


def sign_in(playwright: Any, args: argparse.Namespace) -> None:
    args.session_token = None
    if args.auth != "real":
        args.signed_in_as = "dev@localhost"
        return
    email = args.persona or ADMIN_EMAIL
    request = playwright.request.new_context()
    try:
        response = request.post(
            f"{args.base_url}/auth/password/login",
            data={"email": email, "password": persona_password(args.run_dir, email)},
        )
        if response.status != 200:
            raise LookError(f"sign-in as {email} answered {response.status}: {response.text()[:200]}")
        args.session_token = response.json()["access_token"]
    finally:
        request.dispose()
    args.signed_in_as = email


def locate_click_target(page: Any, name: str) -> Any:
    candidates = [page.get_by_role(role, name=name, exact=True) for role in CLICK_ROLES]
    candidates += [page.get_by_role(role, name=name) for role in CLICK_ROLES]
    candidates += [page.get_by_label(name, exact=True), page.get_by_text(name, exact=True), page.get_by_text(name)]
    deadline = time.monotonic() + STEP_TIMEOUT_MS / 1000
    while time.monotonic() < deadline:
        for locator in candidates:
            visible = locator.filter(visible=True)
            if visible.count():
                return visible.first
        page.wait_for_timeout(200)
    raise LookError(f"click: no visible control named {name!r}; read the page text above for the exact name")


def locate_field(page: Any, label: str) -> Any:
    candidates = [
        page.get_by_label(label, exact=True),
        page.get_by_role("textbox", name=label),
        page.get_by_role("searchbox", name=label),
        page.get_by_role("combobox", name=label),
        page.get_by_placeholder(label),
        page.get_by_label(label),
    ]
    deadline = time.monotonic() + STEP_TIMEOUT_MS / 1000
    while time.monotonic() < deadline:
        for locator in candidates:
            visible = locator.filter(visible=True)
            if visible.count():
                return visible.first
        page.wait_for_timeout(200)
    raise LookError(f"fill: no visible field labelled {label!r}")


def settle(page: Any, idle: bool = True) -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    if idle:
        try:
            page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
        except PlaywrightTimeout:
            pass
    page.evaluate("document.fonts ? document.fonts.ready.then(() => true) : true")
    page.wait_for_timeout(300)


def find_frame(page: Any, part: str) -> Any:
    deadline = time.monotonic() + STEP_TIMEOUT_MS / 1000
    while time.monotonic() < deadline:
        for frame in page.frames:
            if frame is not page.main_frame and part in frame.url:
                return frame
        page.wait_for_timeout(200)
    seen = [frame.url for frame in page.frames if frame is not page.main_frame] or ["none"]
    raise LookError(f"--frame: no frame whose address contains {part!r}; frames on the page: {', '.join(seen)}")


def run_step(page: Any, step: Step, idle: bool = True, frame_part: str | None = None) -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    scope = find_frame(page, frame_part) if frame_part else page
    if step.kind == "click":
        locate_click_target(scope, step.value).click(timeout=STEP_TIMEOUT_MS)
    elif step.kind == "press":
        if frame_part and page.evaluate("() => document.activeElement?.tagName") not in ("IFRAME", "FRAME"):
            scope.evaluate("() => window.focus()")
        page.keyboard.press(step.value)
    elif step.kind == "fill":
        label, sep, text = step.value.partition("=")
        if not sep:
            raise LookError(f"fill: expected LABEL=TEXT, got {step.value!r}")
        locate_field(scope, label.strip()).fill(text)
    elif step.kind == "wait":
        try:
            scope.get_by_text(step.value).filter(visible=True).first.wait_for(timeout=STEP_TIMEOUT_MS)
        except PlaywrightTimeout as exc:
            raise LookError(f"wait: {step.value!r} did not appear within {STEP_TIMEOUT_MS // 1000} s") from exc
    settle(page, idle)


def watch_page(page: Any, base_url: str, findings: Findings) -> None:
    def on_console(msg: Any) -> None:
        if msg.type == "error":
            findings.console.append(msg.text[:500])

    def on_page_error(exc: Any) -> None:
        findings.console.append(f"uncaught: {str(exc)[:500]}")

    def on_request_failed(req: Any) -> None:
        findings.failed.append(f"{req.method} {same_origin_path(req.url, base_url)} failed: {req.failure or 'unknown'}")

    def on_response(res: Any) -> None:
        if res.status >= 400:
            findings.failed.append(f"{res.request.method} {same_origin_path(res.url, base_url)} {res.status}")

    page.on("console", on_console)
    page.on("pageerror", on_page_error)
    page.on("requestfailed", on_request_failed)
    page.on("response", on_response)


def capture_cell(
    browser: Any, args: argparse.Namespace, path: str, width: int, theme: str, out_dir: Path, findings: Findings
) -> None:
    from playwright.sync_api import Error as PlaywrightError

    context = browser.new_context(
        viewport={"width": width, "height": WIDTHS[width]},
        color_scheme=theme,
        device_scale_factor=1,
    )
    context.add_init_script(f"try {{ localStorage.setItem('agnes-color-scheme', '{theme}'); }} catch (e) {{}}")
    try:
        if args.session_token:
            context.add_cookies([{"name": "access_token", "value": args.session_token, "url": args.base_url}])
        page = context.new_page()
        watch_page(page, args.base_url, findings)
        idle = not args.while_loading
        response = page.goto(args.base_url + path, wait_until="load", timeout=30_000)
        settle(page, idle)
        landed_url = page.url
        stem = f"{slug_for(path)}-{width}-{theme}"
        if args.frame and not args.steps:
            try:
                find_frame(page, args.frame)
            except LookError as exc:
                shot = out_dir / f"{stem}-failed.png"
                page.screenshot(path=str(shot), full_page=True, animations="disabled")
                raise LookError(f"{exc} at {width} px {theme}; the page at that moment: {shot}") from exc
        for step in args.steps:
            try:
                run_step(page, step, idle, args.frame)
            except (LookError, PlaywrightError) as exc:
                shot = out_dir / f"{stem}-failed.png"
                page.screenshot(path=str(shot), full_page=True, animations="disabled")
                raise LookError(
                    f"--{step.kind} {step.value!r} at {width} px {theme}: {str(exc).splitlines()[0]}; "
                    f"the page at that moment: {shot}"
                ) from exc
        for item in layout_findings(page):
            findings.layout.append({**item, "cell": f"{width} px {theme}"})
        for kind, full in (("viewport", False), ("full", True)):
            shot = out_dir / f"{stem}-{kind}.png"
            page.screenshot(path=str(shot), full_page=full, animations="disabled")
            findings.shots.append(shot)
        if not findings.final_url:
            findings.landed_url = landed_url
            findings.final_url = page.url
            findings.text_cell = f"{width} px {theme}"
            findings.status = response.status if response else None
            findings.text = page.evaluate("document.body ? document.body.innerText : ''")
    finally:
        context.close()


def unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def layout_findings(page: Any) -> list[dict[str, Any]]:
    found = []
    for item in page.evaluate(LAYOUT_CHECKS):
        confirm = item.pop("confirm", None)
        if confirm is not None and not confirm.get("twoScrollbars"):
            size = page.viewport_size
            page.set_viewport_size({"width": size["width"], "height": size["height"] + LAYOUT_PROBE_PX})
            page.evaluate(TWO_FRAMES)
            taller = page.evaluate("document.documentElement.scrollHeight - window.innerHeight")
            page.set_viewport_size(size)
            page.evaluate(TWO_FRAMES)
            if abs(taller - confirm["overflow"]) > 2:
                continue
        found.append(item)
    return found


def layout_lines(layout: list[dict[str, Any]]) -> list[str]:
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in layout:
        element = str(item.get("element"))
        shape = re.sub(r"\d+", "#", str(item.get("detail")))
        key = (str(item.get("kind")), element.split(' "', 1)[0], shape)
        group = grouped.setdefault(
            key, {"element": element, "detail": str(item.get("detail")), "cells": [], "seen": set()}
        )
        group["cells"].append(str(item.get("cell")))
        group["seen"].add(element)
    lines: list[str] = []
    for kind in LAYOUT_KINDS:
        of_kind = sorted((entry for entry in grouped.items() if entry[0][0] == kind), key=lambda entry: entry[0][1])
        for _key, group in of_kind[:LAYOUT_LINES_PER_KIND]:
            more = f" (and {len(group['seen']) - 1} more like it)" if len(group["seen"]) > 1 else ""
            lines.append(f"{kind}: {group['element']}{more}: {group['detail']} [{', '.join(unique(group['cells']))}]")
        if len(of_kind) > LAYOUT_LINES_PER_KIND:
            lines.append(
                f"{kind}: and {len(of_kind) - LAYOUT_LINES_PER_KIND} more kinds of element; all are in the .layout.json file"
            )
    return lines


def report(args: argparse.Namespace, path: str, out_dir: Path, findings: Findings, browser_name: str) -> str:
    landed = same_origin_path(findings.landed_url, args.base_url)
    final = same_origin_path(findings.final_url, args.base_url)
    console = unique(findings.console)
    failed = unique(findings.failed)
    steps = " ".join(f"--{s.kind} {json.dumps(s.value)}" for s in args.steps) or "none"
    lines = [
        f"look: {path} as {args.signed_in_as}, label {args.label}, browser {browser_name}",
        f"look: landed on {landed} (HTTP {findings.status}), steps {steps}"
        + (f", then at {final}" if args.steps and final != landed else ""),
    ]
    if urlsplit(landed).path.startswith("/login") and not path.startswith("/login"):
        lines.append("look: WARN the page redirected to sign-in; the persona cannot open it or the session is missing")
    lines.append(
        f"look: {len(findings.shots)} screenshots in {out_dir}/{slug_for(path)}-<width>-<light|dark>-<viewport|full>.png"
    )
    text = findings.text.strip()
    shown = text if len(text) <= TEXT_LIMIT else text[:TEXT_LIMIT] + f"\n[... {len(text) - TEXT_LIMIT} more characters]"
    lines += [
        f"--- visible text at {findings.text_cell} ({out_dir / (slug_for(path) + '.text.txt')}) ---",
        shown,
    ]
    lines.append(f"--- console errors ({len(console)}) ---")
    lines += console or ["none"]
    lines.append(f"--- failed requests ({len(failed)}) ---")
    lines += failed or ["none"]
    layout = layout_lines(findings.layout)
    lines.append(f"--- layout findings ({len(layout)}) ({out_dir / (slug_for(path) + '.layout.json')}) ---")
    lines += layout or ["none"]
    return "\n".join(lines)


def parse_widths(spec: str) -> list[int]:
    allowed = {str(w): w for w in WIDTHS}
    parts = [w.strip() for w in spec.split(",") if w.strip()]
    widths = [allowed[w] for w in parts if w in allowed]
    if not parts or len(widths) != len(parts):
        raise LookError(f"--widths takes a comma list of {', '.join(map(str, WIDTHS))}, not {spec!r}")
    return widths


def parse_themes(spec: str) -> list[str]:
    themes = [t.strip() for t in spec.split(",") if t.strip()]
    if not themes or any(t not in THEMES for t in themes):
        raise LookError(f"--themes takes light, dark or light,dark, not {spec!r}")
    return themes


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="look.sh",
        description="Look at pages of this checkout's running Agnes: screenshots, visible text, console errors, failed requests.",
    )
    parser.add_argument("paths", nargs="+", help="app paths such as /agents or '/library?scope=available'")
    parser.add_argument("--label", default="look", help="evidence set name, e.g. before or after (default: look)")
    parser.add_argument("--as", dest="persona", help="persona email in AGNES_VERIFY_AUTH=real (default: the admin)")
    parser.add_argument("--widths", default="1440,768,375", help="comma list from 1440,768,375")
    parser.add_argument("--themes", default="light,dark", help="light, dark or light,dark")
    parser.add_argument("--browser", default="auto", choices=("auto", "chromium", "chrome"))
    parser.add_argument("--click", action=StepAction, help="click the control with this accessible name or text")
    parser.add_argument("--press", action=StepAction, help="press keys, e.g. Escape or Control+K")
    parser.add_argument("--fill", action=StepAction, help="type into a field: 'LABEL=TEXT'")
    parser.add_argument("--wait", action=StepAction, help="wait until this text is visible")
    parser.add_argument(
        "--frame",
        help="run --click, --press, --fill and --wait inside the frame whose address contains this text "
        "(an artifact in the reader, e.g. artifacts.localhost)",
    )
    parser.add_argument(
        "--while-loading",
        action="store_true",
        help="capture while requests are still open (a loading state): do not wait for the network to go quiet",
    )
    parser.add_argument("--base-url", required=True, help=argparse.SUPPRESS)
    parser.add_argument("--run-dir", required=True, type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--auth", default="dev", choices=("dev", "real"), help=argparse.SUPPRESS)
    args = parser.parse_intermixed_args(argv)
    args.steps = getattr(args, "steps", None) or []
    args.widths = parse_widths(args.widths)
    args.themes = parse_themes(args.themes)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.label):
        raise LookError("--label must match [A-Za-z0-9_-]+")
    bad = [p for p in args.paths if not p.startswith("/") or p.startswith("//")]
    if bad:
        raise LookError(f"paths are app paths starting with one /, not {', '.join(bad)}")
    slugs = [slug_for(p) for p in args.paths]
    clashing = sorted({p for p, s in zip(args.paths, slugs, strict=True) if slugs.count(s) > 1})
    if clashing:
        raise LookError(f"{', '.join(clashing)} would save to the same files; look at them in separate calls")
    if args.persona is not None:
        if args.auth != "real":
            raise LookError(
                "--as needs an instance launched with AGNES_VERIFY_AUTH=real; in dev mode every page is dev@localhost"
            )
        args.persona = args.persona.strip().lower()
        if not EMAIL_PATTERN.fullmatch(args.persona) or args.persona.startswith("."):
            raise LookError(f"--as takes a persona email such as analyst@verify.localhost, not {args.persona!r}")
    return args


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "layout_selftest", Path(__file__).resolve().parent / "layout_selftest.py"
        )
        if spec is None or spec.loader is None:
            print("look: FAILED layout_selftest.py is missing", file=sys.stderr)
            return 1
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        run_selftest = module.run_selftest
        choice = argv[argv.index("--browser") + 1] if "--browser" in argv[:-1] else "auto"
        return run_selftest(launch_browser, layout_findings, LAYOUT_KINDS, choice)
    try:
        args = parse_args(argv)
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright

        out_dir = args.run_dir / "evidence" / "look" / args.label
        out_dir.mkdir(parents=True, exist_ok=True)
        failures = 0
        with sync_playwright() as pw:
            sign_in(pw, args)
            browser, browser_name = launch_browser(pw, args.browser)
            try:
                for index, path in enumerate(args.paths):
                    findings = Findings()
                    try:
                        for width in args.widths:
                            for theme in args.themes:
                                capture_cell(browser, args, path, width, theme, out_dir, findings)
                    except (LookError, PlaywrightError) as exc:
                        failures += 1
                        print(f"look: FAILED {path}: {str(exc).splitlines()[0]}", file=sys.stderr)
                        continue
                    (out_dir / f"{slug_for(path)}.text.txt").write_text(findings.text)
                    (out_dir / f"{slug_for(path)}.layout.json").write_text(json.dumps(findings.layout, indent=1) + "\n")
                    text = report(args, path, out_dir, findings, browser_name)
                    (out_dir / f"{slug_for(path)}.report.txt").write_text(text + "\n")
                    print(("\n" if index else "") + text)
            finally:
                browser.close()
        return 1 if failures else 0
    except LookError as exc:
        print(f"look: FAILED {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
