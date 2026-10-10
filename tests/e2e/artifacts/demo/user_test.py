#!/usr/bin/env python3
"""Automated run of the product owner's hands-on Artifacts user test.

Drives the real UI with Playwright (Chromium, headless) the way a person
would: the main origin (http://localhost:8010, LOCAL_DEV_MODE = always the
admin dev@localhost), admin view-as for the demo people, and the reader host
(https://hub.localhost, self-signed). Every check id of the plan (0.1 ... X.5)
is one function below; each asserts what the plan says the tester should see.
Where the plan's expectation is purely visual, the check asserts the DOM state
behind it and saves a screenshot.

The plan is the checklist HTML the seed publishes as "User test plan"
(AGNES_DEMO_PLAN); its embedded `plan-data` JSON supplies the step and
expected texts copied into the results, so the output is exactly the
checklist's own export format.

    AGNES_DEMO_PLAN=<scratchpad>/uzivatelsky-test-checklist.html \\
      .venv/bin/python tests/e2e/artifacts/demo/user_test.py

Options: --no-seed (skip seed.py), --only 1,5.4,X (sections or ids),
--out DIR, --headed. Output (default <plan dir>/auto-user-test/<timestamp>/):
results.json, summary.txt, screenshots/.

State: seed.py runs first (a fresh baseline). Checks that change state undo it
or are undone by the next seed: demo data is reset to the baseline before
section 1, the comment added in 5.4 and the webhook added in 8.3 are deleted
afterwards, Test 14 goes back to the trash after X.2, Test 10 back to Final,
Test 15's check is re-run by the admin after 14.5/14.6 (the scan flags it
again) and Alice leaves "Artifact live-data authors" after 15.3.
Two plan steps are adapted on purpose: 8.2/8.3 never call webhook.site (the
webhook goes to https://example.com/agnes-test), and 7.6 accepts "chat is
turned off" as the agent channel's status on a stack without a model.

Never run this against a real instance: it resets demo data and edits test
artifacts. Nothing here ships: tests/ is excluded from the Docker image.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import demo_common as dc
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

MAIN = dc.MAIN
PY = sys.executable

# Numbers and texts the plan quotes (baseline demo data, seed state).
PLAN_TOTAL_REVENUE = "$612,643"
PLAN_DEALS_CLOSED = "222"
PASSWORD = "partner-2027"
WEBHOOK_URL = "https://example.com/agnes-test"
LOCAL_WEBHOOK_URL = "http://localhost:8765/hook"
COMMENT_MARKER = "Automated user test comment"
AUTHORS_GROUP = "Artifact live-data authors"
SEED_APPROVAL_REASON = "Local demo stack: no LLM configured, approved by the seed"
UT_APPROVAL_REASON = "Automated user test: approved anyway to see the override work"
UT_REVOKE_REASON = "Automated user test: approval revoked again"
WATCH_POLL_S = 300

T = {
    "01": "Test 01 — Finance dashboard",
    "02": "Test 02 — Sales rep view",
    "03": "Test 03 — Public report",
    "04": "Test 04 — Password-protected public link",
    "05": "Test 05 — Review with comments",
    "06": "Test 06 — Editors-only comments",
    "07": "Test 07 — Shared with me (watch)",
    "08": "Test 08 — Webhook and access analytics",
    "09": "Test 09 — Over-sharing guard",
    "10": "Test 10 — Company knowledge (Final)",
    "11": "Test 11 — Long history",
    "12": "Test 12 — Agent exchange",
    "13": "Test 13 — Draft in progress",
    "14": "Test 14 — In the trash",
    "15": "Test 15 — Held by the security check",
    "16": "Test 16 — Author not approved",
    "guide": "Artifacts — user test guide",
    "plan": "User test plan",
}


class Nok(AssertionError):
    """The product (or the plan) deviates from what the plan expects."""


class Skip(Exception):
    """The check could not be judged here, by design (note says why)."""


def need(cond: object, msg: str) -> None:
    if not cond:
        raise Nok(msg)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u2019", "'").replace("\xa0", " ")).strip()


def money(s: str) -> float:
    return float(s.replace("$", "").replace(",", ""))


# ---------------------------------------------------------------------------
# plan + output
# ---------------------------------------------------------------------------


def load_plan(path: Path) -> dict:
    html = path.read_text(encoding="utf-8")
    m = re.search(r'<script type="application/json" id="plan-data">(.*?)</script>', html, re.DOTALL)
    if not m:
        raise SystemExit(f"{path}: no plan-data island (expected the checklist HTML the seed publishes)")
    return json.loads(m.group(1).replace("<\\/", "</"))


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------


class Run:
    def __init__(self, browser: Browser, out: Path):
        self.browser = browser
        self.out = out
        self.shots = out / "screenshots"
        self.shots.mkdir(parents=True, exist_ok=True)
        self.api = dc.api()
        self.arts = self._resolve_artifacts()
        # One persistent admin browser for the whole run, like the tester's
        # normal window. View-as people and anonymous visitors get their own
        # (private) windows.
        self.admin_ctx = self._new_context()
        self.page: Page = self.admin_ctx.new_page()
        self.extra: list[BrowserContext] = []
        self.state: dict = {}
        self.section_notes: dict[str, list[str]] = {}

    # -- setup -------------------------------------------------------------

    def _resolve_artifacts(self) -> dict[str, dict]:
        rows = dc.expect(self.api.get("/api/artifacts", params={"view": "instance", "limit": 200}), 200)["data"]
        out = {}
        for key, title in T.items():
            match = [a for a in rows if a.get("title") == title]
            if key == "14":
                match = [a for a in match if a["status"] == "trashed"] or match
            else:
                match = [a for a in match if a["status"] != "trashed"]
            if match:
                out[key] = dc.expect(self.api.get(f"/api/artifacts/{match[0]['id']}"), 200)
        missing = [T[k] for k in T if k not in out]
        if missing:
            raise SystemExit(f"artifacts missing (run seed.py): {missing}")
        return out

    def _new_context(self) -> BrowserContext:
        ctx = self.browser.new_context(ignore_https_errors=True, viewport={"width": 1400, "height": 1000})
        ctx.set_default_timeout(15_000)
        return ctx

    def detail_url(self, key: str) -> str:
        return f"{MAIN}/artifacts/{self.arts[key]['id']}"

    def reader_url(self, key: str) -> str:
        return self.arts[key]["url"]

    def review_url(self, key: str) -> str:
        return self.arts[key]["review_url"]

    def note(self, section: str, text: str) -> None:
        self.section_notes.setdefault(section, []).append(text)

    def shot(self, name: str, page: Page | None = None) -> str:
        path = self.shots / f"{name}.png"
        try:
            (page or self.page).screenshot(path=str(path), full_page=True)
        except Exception:  # noqa: BLE001 - a screenshot must never mask the result
            return ""
        return str(path)

    def close_extra(self) -> None:
        for ctx in self.extra:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
        self.extra = []

    # -- people --------------------------------------------------------------

    def view_as(self, email: str) -> Page:
        """A private window, Admin -> Access -> By person -> View a page as them."""
        ctx = self._new_context()
        self.extra.append(ctx)
        page = ctx.new_page()
        self.page = page
        page.goto(f"{MAIN}/admin/access?lens=simulate")
        page.get_by_role("tab", name=re.compile(r"^By person")).click()
        page.get_by_role("button", name=re.compile(re.escape(email))).click()
        page.get_by_role("button", name=re.compile(r"^View a page as them")).click()
        page.wait_for_load_state("networkidle")
        page.get_by_text(f"Viewing as {email}").first.wait_for(timeout=10_000)
        return page

    def anonymous(self) -> Page:
        """A private window signed out of the reader host: open a reader
        link (the sign-in handoff signs it in), then navigate straight to
        the reader host's own `/_signout` page and confirm. The reader menu
        no longer carries a sign-out row (spec §8.5 v2 redesign, product
        decision) -- `/_signout` itself remains reachable directly."""
        ctx = self._new_context()
        self.extra.append(ctx)
        page = ctx.new_page()
        self.page = page
        goto(page, self.reader_url("01"))
        host_base = self.reader_url("01").split("/p/")[0]
        goto(page, host_base + "/_signout")
        page.get_by_role("button", name="Sign out").click()
        page.get_by_role("heading", name="You are signed out here").wait_for()
        return page

    def admin(self, url: str | None = None) -> Page:
        self.page = self.admin_ctx.pages[0] if self.admin_ctx.pages else self.admin_ctx.new_page()
        if url:
            goto(self.page, url)
        return self.page

    # -- helpers that change data ------------------------------------------

    def simulate(self, *args: str) -> str:
        proc = subprocess.run(
            [PY, str(HERE / "simulate.py"), *args], capture_output=True, text=True, timeout=300, check=False
        )
        if proc.returncode != 0:
            raise Nok(f"simulate.py {' '.join(args)} failed: {proc.stderr.strip()[-400:]}")
        return proc.stdout

    def region_revenue(self) -> dict[str, float]:
        """Current revenue by region straight from the demo data."""
        out = self.simulate("show")
        return {
            m.group(1): float(m.group(2).replace(",", ""))
            for m in re.finditer(r"^\s+(\w+)\s+([\d,\.]+)\s*$", out, re.MULTILINE)
        }

    def data_state(self, key: str) -> dict:
        return dc.expect(self.api.get(f"/api/artifacts/{self.arts[key]['id']}/data"), 200)

    def wait_refresh_allowed(self, key: str, timeout_s: int = 120) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.data_state(key).get("can_refresh"):
                return
            time.sleep(2)
        raise Nok(f"{T[key]}: refresh window did not open within {timeout_s}s")

    def api_refresh(self, key: str) -> None:
        before = self.data_state(key).get("generation", 0)
        self.wait_refresh_allowed(key)
        dc.expect(self.api.post(f"/api/artifacts/{self.arts[key]['id']}/data/refresh"), 200, 202)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self.data_state(key).get("generation", 0) > before:
                return
            time.sleep(1.5)
        raise Nok(f"{T[key]}: shared refresh did not land")


# ---------------------------------------------------------------------------
# page helpers
# ---------------------------------------------------------------------------


def goto(page: Page, url: str) -> None:
    page.goto(url)
    page.wait_for_load_state("networkidle")


def text(page: Page) -> str:
    return norm(page.locator("body").inner_text())


def open_reader_menu(page: Page):
    """Spec §8.5 v2 redesign: the trigger is a hamburger labelled "Open
    document menu" (was a "?" labelled "What can I do with this
    document?"), and the panel's own label is "Document menu"."""
    page.get_by_role("button", name="Open document menu").click()
    dialog = page.get_by_role("dialog", name="Document menu")
    dialog.wait_for()
    return dialog


def _h2(page: Page, title: str):
    return page.locator("h2").filter(has_text=re.compile(r"^\s*" + re.escape(title)))


def open_section(page: Page, title: str) -> None:
    """Expand a collapsible section of the artifact page (h2 > button)."""
    btn = _h2(page, title).get_by_role("button").first
    btn.wait_for()
    if btn.get_attribute("aria-expanded") != "true":
        btn.click()
        page.wait_for_timeout(300)


def section_title(page: Page, title: str) -> str:
    return norm(_h2(page, title).first.inner_text())


def list_items(page: Page):
    main = page.get_by_role("main")
    return main.get_by_role("article").or_(main.get_by_role("row").filter(has=page.get_by_role("cell")))


def list_item(page: Page, title: str):
    return list_items(page).filter(has=page.get_by_role("link", name=title, exact=True))


def list_titles(page: Page) -> list[str]:
    """Titles of the artifacts in the list (cards or list rows), in order."""
    page.wait_for_load_state("networkidle")
    page.get_by_role("main").get_by_role("heading", level=1).wait_for()
    more = page.get_by_role("button", name="Load more")
    previous = None
    for _ in range(20):
        while more.count() and more.is_visible():
            more.click()
            page.wait_for_load_state("networkidle")
        titles = [norm(item.get_by_role("link").first.inner_text()) for item in list_items(page).all()]
        if titles == previous:
            return titles
        previous = titles
        page.wait_for_timeout(500)
    return previous


def list_filter(page: Page, name: str) -> None:
    """Switch the artifacts list to one of its views (My work, Sent to me, Trash, ...)."""
    href = page.get_by_role("navigation", name="Views").get_by_role("link", name=name, exact=True).get_attribute("href")
    goto(page, MAIN + href)


def list_facet(page: Page, category: str, value: str) -> None:
    page.get_by_role("button", name=re.compile(r"^Filter\s*\d*$")).first.click()
    menu = page.get_by_role("menu", name="Filter artifacts")
    menu.get_by_role("button", name=category, exact=True).click()
    menu.get_by_role("checkbox", name=re.compile(r"^" + re.escape(value) + r"\s*\d*$")).click()
    menu.get_by_role("button", name="Done").click()
    page.wait_for_load_state("networkidle")


def list_layout(page: Page, layout: str) -> None:
    page.get_by_role("button", name="Display", exact=True).click()
    page.get_by_role("radiogroup", name="Layout").get_by_role("radio", name=layout, exact=True).click()
    page.keyboard.press("Escape")


def list_cell(page: Page, title: str, header: str) -> str:
    headers = [norm(h.inner_text()) for h in page.get_by_role("columnheader").all()]
    return norm(list_item(page, title).get_by_role("cell").nth(headers.index(header)).inner_text())


def comment_items(page: Page):
    return page.locator("#pd-comments-list > li.pd-comments__item")


def show_comments(page: Page, which: str) -> list[str]:
    """Comments section, filter `which` (Open/Addressed/Dismissed/All)."""
    open_section(page, "Comments")
    page.get_by_role("combobox", name="Show").select_option(which)
    page.wait_for_load_state("networkidle")
    page.wait_for_function(
        "() => { const l = document.getElementById('pd-comments-list'); return l && !/Loading/.test(l.textContent); }"
    )
    page.wait_for_timeout(300)
    return [norm(i.inner_text()) for i in comment_items(page).all()]


def doc_numbers(page: Page, label: str) -> str | None:
    # Card labels are upper-cased by CSS, and inner_text() reports them so.
    m = re.search(re.escape(label) + r" (\$?[\d,]+)", text(page), re.IGNORECASE)
    return m.group(1) if m else None


def wait_live(page: Page, needle: str = "Data as of", timeout_ms: int = 20_000) -> None:
    page.wait_for_function(
        "(n) => ((document.getElementById('asof')||{}).textContent||'').includes(n)",
        arg=needle,
        timeout=timeout_ms,
    )


def region_bars(page: Page) -> dict[str, float]:
    img = page.get_by_role("img", name=re.compile("^bar chart")).first
    # The SVG is labelled "bar chart"; its values are its <text> nodes.
    label = norm(" ".join(img.locator("text").all_text_contents()))
    return {m.group(1): money(m.group(2)) for m in re.finditer(r"(LATAM|EU|NA|APAC) (\$[\d,]+)", label)}


def asof(page: Page) -> str:
    return norm(page.locator("#asof").inner_text())


def table_column(page: Page, header: str) -> list[str]:
    """Values of one column of the first table that has that header."""
    table = page.locator("table").filter(has=page.get_by_role("columnheader", name=header, exact=True)).first
    headers = [norm(h.inner_text()) for h in table.locator("th").all()]
    idx = headers.index(header)
    return [
        norm(r.locator("td").nth(idx).inner_text())
        for r in table.locator("tbody tr").all()
        if r.locator("td").count() > idx
    ]


def review_page(r: Run, page: Page, key: str) -> list[str]:
    """Open the review page by the /review link the plan gives. Returns
    observations (e.g. a sign-in handoff that dropped /review)."""
    obs = []
    goto(page, r.review_url(key))
    if not page.url.rstrip("/").endswith("/review"):
        obs.append(
            f"the /review link landed on {page.url.split('hub.localhost')[-1]} after the sign-in handoff; opened it again"
        )
        goto(page, r.review_url(key))
    page.locator("#rv-frame").wait_for()
    page.wait_for_function("() => /\\d+ thread/.test((document.getElementById('rv-count')||{}).textContent||'')")
    return obs


def select_in_review_frame(page: Page, sentence: str) -> None:
    """Select a passage in the review frame by triple-click (a real selection)."""
    frame = page.frame_locator("#rv-frame")
    frame.get_by_text(sentence, exact=False).first.click(click_count=3)
    page.wait_for_timeout(800)


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------

CHECKS: dict[str, Callable[[Run], str | None]] = {}
SETUP: dict[str, Callable[[Run], None]] = {}
TEARDOWN: dict[str, Callable[[Run], None]] = {}


def check(cid: str):
    def deco(fn):
        CHECKS[cid] = fn
        return fn

    return deco


def setup(section: str):
    def deco(fn):
        SETUP[section] = fn
        return fn

    return deco


def teardown(section: str):
    def deco(fn):
        TEARDOWN[section] = fn
        return fn

    return deco


# -- 0 Preparation ------------------------------------------------------------


@check("0.1")
def c0_1(r: Run) -> str:
    page = r.admin(f"{MAIN}/artifacts")
    list_filter(page, "All I can see")
    titles = list_titles(page)
    # Test 16 is Alice's and shared with Sales only: not "All I can see" for
    # the admin, who finds it under the admin-only "All on instance".
    expected = {T[k] for k in T if k not in ("14", "16")}
    extra = sorted(set(titles) - expected)
    missing = sorted(expected - set(titles))
    need(not missing, f"missing from All I can see: {missing}")
    need(not extra, f"unexpected rows: {extra}")
    list_filter(page, "All on instance")
    need(T["16"] in list_titles(page), "Test 16 is not in All on instance")
    return f"{len(titles)} rows: Test 01-13, 15, the guide and the plan; Test 16 under All on instance"


@check("0.2")
def c0_2(r: Run) -> str:
    page = r.admin(r.reader_url("01").split("/p/")[0] + "/llms.txt")
    body = page.locator("body").inner_text().lstrip()
    need(body.startswith("# Artifacts on hub.localhost"), f"llms.txt starts with {body[:60]!r}")
    return "starts with '# Artifacts on hub.localhost'"


# -- 1 Finance dashboard (shared data) ----------------------------------------


@setup("1")
def s1(r: Run) -> None:
    """Baseline data in the snapshot, and an open refresh window, so 1.1
    shows the plan's numbers and 1.2's first Refresh is allowed."""
    r.simulate("reset")
    eu = r.region_revenue()["EU"]
    snap = r.data_state("01")["snapshots"]["revenue_by_region"]["rows"]
    if dict(snap).get("EU") != eu:
        r.api_refresh("01")
        r.note("1", "setup: demo data reset to the seed baseline and the dashboard refreshed")
    else:
        r.note("1", "setup: demo data reset to the seed baseline")
    r.wait_refresh_allowed("01")


@check("1.1")
def c1_1(r: Run) -> str:
    page = r.admin(r.reader_url("01"))
    wait_live(page)
    t = text(page).lower()
    need(f"total revenue {PLAN_TOTAL_REVENUE}" in t, f"Total revenue card: {doc_numbers(page, 'Total revenue')}")
    need(f"deals closed {PLAN_DEALS_CLOSED}" in t, f"Deals closed card: {doc_numbers(page, 'Deals closed')}")
    need("last 7 days $" in t and "average deal $" in t, "Last 7 days / Average deal cards missing")
    need(page.get_by_role("heading", name="Revenue by region").count() == 1, "no 'Revenue by region' chart")
    bars = region_bars(page)
    need(set(bars) == {"EU", "LATAM", "NA", "APAC"}, f"regions in the chart: {sorted(bars)}")
    need(t.index("data as of") < t.index("total revenue"), "'Data as of' is not above the cards")
    r.state["asof_1"] = asof(page)
    return f"{PLAN_TOTAL_REVENUE}, 222 deals, EU/LATAM/NA/APAC; {r.state['asof_1']}"


def _on_reader(r: Run, key: str) -> Page:
    page = r.admin()
    if page.url != r.reader_url(key):
        goto(page, r.reader_url(key))
        wait_live(page)
    return page


@check("1.2")
def c1_2(r: Run) -> str:
    page = _on_reader(r, "01")
    before = asof(page)
    btn = page.locator("#refresh")
    need(btn.is_enabled(), f"first Refresh not possible: {norm(page.locator('#note').inner_text())}")
    btn.click()
    page.wait_for_function("(b) => document.getElementById('asof').textContent !== b", arg=before, timeout=60_000)
    page.wait_for_timeout(500)
    need(btn.is_disabled(), "second Refresh is still possible right after the first")
    note = norm(page.locator("#note").inner_text())
    need(note.startswith("Next refresh possible at"), f"next to the button: {note!r}")
    r.state["asof_1"] = asof(page)
    return f"refreshed ({asof(page)}); then disabled, '{note}'"


@check("1.3")
def c1_3(r: Run) -> str:
    page = _on_reader(r, "01")
    before_bars = region_bars(page)
    before_asof = asof(page)
    r.simulate("bump", "--region", "EU", "--pct", "15")
    r.state["bumped"] = True
    r.wait_refresh_allowed("01")
    obs = []
    btn = page.locator("#refresh")
    if btn.is_disabled():
        # The demo page computes the button state once per render: after the
        # cadence window it takes a reload to enable it again.
        goto(page, r.reader_url("01"))
        wait_live(page)
        obs.append("the Refresh button enabled again only after reloading the document")
    need(btn.is_enabled(), "Refresh still not possible after the cadence window")
    btn.click()
    page.wait_for_function("(b) => document.getElementById('asof').textContent !== b", arg=asof(page), timeout=60_000)
    page.wait_for_timeout(800)
    after = region_bars(page)
    need(
        after.get("EU", 0) > before_bars.get("EU", 0), f"EU did not grow: {before_bars.get('EU')} -> {after.get('EU')}"
    )
    need(asof(page) != before_asof, "'Data as of' did not move")
    r.state["asof_1"] = asof(page)
    r.state["bars_1"] = after
    return "; ".join([f"EU ${before_bars['EU']:,.0f} -> ${after['EU']:,.0f}; {asof(page)}", *obs])


@check("1.4")
def c1_4(r: Run) -> str:
    page = r.view_as("dan@example.com")
    goto(page, r.reader_url("01"))
    wait_live(page)
    problems, obs = [], []
    if r.state.get("asof_1"):
        need(asof(page) == r.state["asof_1"], f"Dan sees {asof(page)!r}, admin saw {r.state['asof_1']!r}")
    if r.state.get("bars_1"):
        need(region_bars(page) == r.state["bars_1"], f"Dan's numbers differ: {region_bars(page)}")
    obs.append(f"same numbers and time ({asof(page)})")
    menu = open_reader_menu(page)
    if menu.get_by_role("link", name=re.compile(r"^Comment")).count():
        problems.append("the reader menu offers 'Comment on this document' to Dan (Reader)")
    page.keyboard.press("Escape")
    obs += review_page(r, page, "01")
    select_in_review_frame(page, "Sales performance for the Finance and Leadership teams")
    if page.locator("#rv-composer").is_visible():
        problems.append("the review page offers Dan a comment composer after selecting text")
    else:
        obs.append(
            "review page: no composer after selecting text ('" + norm(page.locator("#rv-closed").inner_text()) + "')"
        )
    if problems:
        raise Nok("; ".join(problems + obs))
    return "; ".join(obs)


@check("1.5")
def c1_5(r: Run) -> str:
    page = r.view_as("bob@example.com")
    goto(page, r.reader_url("01"))
    t = text(page)
    need("This page doesn't exist" in t, f"Bob sees: {t[:120]!r}")
    need("Weekly finance review" not in t, "Bob sees the document")
    return "'This page doesn't exist'"


@check("1.6")
def c1_6(r: Run) -> str:
    page = r.admin(r.detail_url("01"))
    open_section(page, "People & access")
    fin = norm(page.get_by_role("combobox", name="Role for Finance").locator("option:checked").inner_text())
    lead = norm(page.get_by_role("combobox", name="Role for Leadership").locator("option:checked").inner_text())
    need((fin, lead) == ("Commenter", "Reader"), f"Finance={fin}, Leadership={lead}")
    open_section(page, "Data")
    need(
        page.get_by_role("radio", name=re.compile(r"^Same data for everyone")).is_checked(),
        "'Same data for everyone' not selected",
    )
    account = norm(page.get_by_role("combobox", name="Technical account").locator("option:checked").inner_text())
    need(account == "Artifacts demo", f"technical account: {account!r}")
    row = page.locator("#pd-data-queries-tbody tr").filter(
        has=page.locator("button.pd-sql-toggle", has_text="revenue_by_region")
    )
    row.get_by_role("button").click()
    sql = row.locator("xpath=following-sibling::tr[1]").locator("pre")
    sql.wait_for(timeout=5000)
    need(
        re.match(r"\s*SELECT\b.*region", sql.inner_text(), re.IGNORECASE | re.DOTALL),
        f"SQL shown: {sql.inner_text()[:80]!r}",
    )
    return "Finance=Commenter, Leadership=Reader; Same data for everyone, Artifacts demo; SQL expands"


# -- 2 Sales rep view (each reader's own data) --------------------------------


def _wait_rep_view(page: Page) -> None:
    page.wait_for_function("() => /deals\\s+\\d+/i.test(document.body.innerText)", timeout=30_000)
    page.wait_for_timeout(500)


def _rep_view(r: Run, page: Page, email: str, region: str, deals: str) -> str:
    goto(page, r.reader_url("02"))
    _wait_rep_view(page)
    got_deals, got_rev = doc_numbers(page, "Deals"), doc_numbers(page, "Revenue")
    want_rev = r.region_revenue()[region]
    need(got_deals == deals, f"Deals {got_deals}, plan says {deals}")
    need(got_rev and abs(money(got_rev) - want_rev) < 1, f"Revenue {got_rev}, the data says ${want_rev:,.0f}")
    reps, regions = set(table_column(page, "Rep")), set(table_column(page, "Region"))
    need(reps == {email}, f"Latest deals reps: {sorted(reps)}")
    need(regions == {region}, f"Latest deals regions: {sorted(regions)}")
    return f"Deals {got_deals}, Revenue {got_rev}; only {email}, {region}"


@check("2.1")
def c2_1(r: Run) -> str:
    obs = _rep_view(r, r.view_as("bob@example.com"), "bob@example.com", "EU", "57")
    if r.state.get("bumped"):
        obs += " (EU +15 % from 1.3; $167,419 before)"
    return obs


@check("2.2")
def c2_2(r: Run) -> str:
    return _rep_view(r, r.view_as("carol@example.com"), "carol@example.com", "NA", "52")


@check("2.3")
def c2_3(r: Run) -> str:
    page = r.admin(r.reader_url("02"))
    _wait_rep_view(page)
    reps, regions = set(table_column(page, "Rep")), set(table_column(page, "Region"))
    need(len(reps) == 4, f"reps in Latest deals: {sorted(reps)}")
    need(regions == {"EU", "NA", "APAC", "LATAM"}, f"regions in Latest deals: {sorted(regions)}")
    return f"Deals {doc_numbers(page, 'Deals')}; 4 reps, 4 regions"


def review_panel(page: Page) -> dict[str, str]:
    """The Data section's security-check panel, once it has loaded."""
    open_section(page, "Data")
    page.wait_for_function(
        "() => { const e = document.getElementById('pd-review-summary');"
        " return e && e.textContent.trim() && !/^Loading/.test(e.textContent.trim()); }"
    )
    page.wait_for_timeout(300)

    def txt(sel: str) -> str:
        loc = page.locator(sel)
        return norm(loc.inner_text()) if loc.count() and loc.is_visible() else ""

    return {
        "summary": txt("#pd-review-summary"),
        "author": txt("#pd-review-author"),
        "note": txt("#pd-review-note"),
        "findings": txt("#pd-review-findings"),
        "header": section_title(page, "Data"),
    }


@check("2.4")
def c2_4(r: Run) -> str:
    page = r.admin(r.detail_url("02"))
    panel = review_panel(page)
    need(panel["summary"].startswith("Approved — readers see their own data."), f"check state: {panel['summary']!r}")
    need(
        "approved for per-reader data" in panel["author"] and "not approved" not in panel["author"],
        f"author: {panel['author']!r}",
    )
    need(
        panel["note"].startswith("Checked by ") and "admin:" not in panel["note"],
        f"who checked (should be a name/email, not an internal id): {panel['note']!r}",
    )
    need(SEED_APPROVAL_REASON in panel["note"], f"the admin's reason is not shown: {panel['note']!r}")
    need(panel["header"].endswith("data released"), f"Data header: {panel['header']!r}")
    r.shot("2.4-review-panel", page)
    return f"'Approved — readers see their own data.'; {panel['note'][:40]}… — reason '{SEED_APPROVAL_REASON}'; data released"


# -- 3 Public report ------------------------------------------------------------


@check("3.1")
def c3_1(r: Run) -> str:
    page = r.anonymous()
    goto(page, r.reader_url("03"))
    page.wait_for_timeout(1000)
    t = text(page)
    need(page.get_by_role("heading", name="Q3 market update").count() == 1, "the text 'Q3 market update' is not shown")
    need("Live data is shown to signed-in readers only." in t, "no 'Live data is shown to signed-in readers only.'")
    need("Sign in to see the data." in t, "no 'Sign in to see the data.'")
    need(page.get_by_role("button", name="Refresh").filter(visible=True).count() == 0, "a Refresh button is shown")
    return "text readable; 'signed-in readers only' + 'Sign in to see the data.'; no Refresh"


@check("3.2")
def c3_2(r: Run) -> str:
    page = r.admin(r.reader_url("03"))
    wait_live(page)
    page.wait_for_timeout(500)
    bars = region_bars(page)
    need(set(bars) == {"EU", "LATAM", "NA", "APAC"}, f"regions in the panel: {sorted(bars)}")
    return "panel shows EU, LATAM, NA, APAC"


# -- 4 Password-protected public link ----------------------------------------


@check("4.1")
def c4_1(r: Run) -> str:
    page = r.anonymous()
    r.state["anon4"] = page
    goto(page, r.reader_url("04"))
    need(
        page.get_by_role("heading", name="Password required").count() == 1, f"no password prompt: {text(page)[:100]!r}"
    )
    return "'Password required' prompt"


@check("4.2")
def c4_2(r: Run) -> str:
    page = r.state.get("anon4") or r.anonymous()
    r.page = page
    if page.get_by_role("heading", name="Password required").count() == 0:
        goto(page, r.reader_url("04"))
    page.get_by_role("textbox", name="Password").fill("wrong-password")
    page.get_by_role("button", name="Unlock").click()
    page.wait_for_load_state("networkidle")
    need("That password was not accepted." in text(page), "the wrong password was not refused")
    page.get_by_role("textbox", name="Password").fill(PASSWORD)
    page.get_by_role("button", name="Unlock").click()
    page.wait_for_load_state("networkidle")
    need(page.get_by_role("heading", name="Partner price sheet 2027").count() == 1, "the price sheet did not open")
    rows = page.locator("table tbody tr").count()
    need(rows >= 3, f"price table has {rows} rows")
    return f"wrong password refused; the right one opens the price sheet ({rows} price rows)"


@check("4.3")
def c4_3(r: Run) -> str:
    page = r.admin(r.reader_url("04"))
    need(page.get_by_role("heading", name="Password required").count() == 0, "the owner is asked for the password")
    need(page.get_by_role("heading", name="Partner price sheet 2027").count() == 1, "the price sheet is not shown")
    return "the owner reads it without a password"


# -- 5 Review with comments ---------------------------------------------------


def _drop_marker_comments(r: Run, key: str) -> int:
    rows = dc.expect(r.api.get(f"/api/artifacts/{r.arts[key]['id']}/comments"), 200).get("data", [])
    n = 0
    for c in rows:
        if COMMENT_MARKER in (c.get("body") or ""):
            dc.expect(r.api.delete(f"/api/artifacts/{r.arts[key]['id']}/comments/{c['id']}"), 204)
            n += 1
    return n


@setup("5")
def s5(r: Run) -> None:
    if _drop_marker_comments(r, "05"):
        r.note("5", "setup: removed a comment left by an earlier run")


@teardown("5")
def t5(r: Run) -> None:
    if _drop_marker_comments(r, "05"):
        r.note("5", "cleanup: the 5.4 comment was deleted again")
    # 5.5 must leave the assistant's comment open.
    for c in dc.expect(r.api.get(f"/api/artifacts/{r.arts['05']['id']}/comments"), 200).get("data", []):
        if (c.get("title") or "").startswith("Suggested rewrite") and c.get("status") != "open":
            r.api.patch(f"/api/artifacts/{r.arts['05']['id']}/comments/{c['id']}", json={"status": "open"})
            r.note("5", "cleanup: reopened the assistant's comment")


@check("5.1")
def c5_1(r: Run) -> str:
    page = r.admin(r.detail_url("05"))
    items = show_comments(page, "Open")
    counts = norm(page.locator("#pd-comments-counts").inner_text())
    need(counts == "2 open · 1 addressed · 1 dismissed", f"counts: {counts!r}")
    need(len(items) == 2, f"{len(items)} open comments")
    need(
        any("Is two working days still true" in i and "Alice Finance" in i for i in items),
        "Alice's question is not open",
    )
    need(
        any("Suggested rewrite of section 3 (Support)" in i and "document" in i for i in items),
        "the assistant's document comment is not open",
    )
    return counts + "; open: Alice's question + the assistant's document comment"


@check("5.2")
def c5_2(r: Run) -> str:
    page = r.admin(r.detail_url("05"))
    show_comments(page, "Open")
    item = comment_items(page).filter(has_text="Suggested rewrite of section 3 (Support)")
    item.get_by_role("button", name="Show full comment").click()
    body = item.locator(".pd-comments__body")
    body.wait_for()
    table = body.locator("table")
    need(table.count() >= 1, "no table in the full comment")
    t = norm(table.first.inner_text())
    need(all(p in t for p in ("P1", "P2", "P3")), f"priority table: {t[:80]!r}")
    need(body.locator("h2, h3, h4").count() >= 1, "Markdown headings are not rendered")
    r.shot("5.2-full-comment", page)
    return "full Markdown with the P1-P3 priority table"


@check("5.3")
def c5_3(r: Run) -> str:
    page = r.admin(r.detail_url("05"))
    addressed = show_comments(page, "Addressed")
    need(
        len(addressed) == 1 and "five working days" in addressed[0] and "Bob Sales" in addressed[0],
        f"Addressed: {addressed}",
    )
    need("addressed in v2" in addressed[0], f"Addressed item: {addressed[0][:120]!r}")
    dismissed = show_comments(page, "Dismissed")
    need(
        len(dismissed) == 1 and "Should the NDA" in dismissed[0] and "Bob Sales" in dismissed[0],
        f"Dismissed: {dismissed}",
    )
    need("Note: Legal requires the NDA" in dismissed[0], "the dismissal note is not shown")
    every = show_comments(page, "All")
    need(len(every) == 4, f"All: {len(every)} comments")
    return "Addressed: Bob's 'five working days' (v2); Dismissed: Bob's NDA question + Alice's note; All: 4"


@check("5.4")
def c5_4(r: Run) -> str:
    page = r.admin()
    obs = review_page(r, page, "05")
    sentence = "We run a 60-minute walkthrough together."
    select_in_review_frame(page, sentence)
    need(page.locator("#rv-composer").is_visible(), "no comment composer after selecting a sentence")
    quote = norm(page.locator("#rv-quote").inner_text())
    need(sentence.rstrip(".") in quote, f"the composer quotes {quote!r}")
    page.locator("#rv-comment").fill(f"{COMMENT_MARKER}: please say how long the walkthrough takes to book.")
    page.locator("#rv-post").click()
    page.locator("#rv-threads > li").filter(has_text=COMMENT_MARKER).wait_for(timeout=10_000)
    marks = page.frame_locator("#rv-frame").locator("mark[data-pub-tid]").filter(has_text="60-minute walkthrough")
    marks.first.wait_for(timeout=10_000)
    r.shot("5.4-review-comment", page)
    return "; ".join(["the comment shows in the panel and is highlighted at the passage", *obs])


@check("5.5")
def c5_5(r: Run) -> str:
    page = r.admin(r.detail_url("05"))
    show_comments(page, "Open")
    item = comment_items(page).filter(has_text="Suggested rewrite of section 3 (Support)")
    item.get_by_role("combobox", name="Version that addressed it").select_option(label="v2")
    item.get_by_role("button", name="Mark addressed in").click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(800)
    show_comments(page, "All")
    head = comment_items(page).filter(has_text="Suggested rewrite of section 3 (Support)").locator(".pd-comments__head")
    status = norm(head.inner_text())
    need("addressed in v2" in status, f"after marking: {status!r}")
    comment_items(page).filter(has_text="Suggested rewrite of section 3 (Support)").get_by_role(
        "button", name="Reopen"
    ).click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(800)
    show_comments(page, "All")
    status = norm(head.inner_text())
    need(" open " in f" {status} " and "addressed" not in status, f"after Reopen: {status!r}")
    return "addressed in v2, then open again"


@check("5.6")
def c5_6(r: Run) -> str:
    page = r.view_as("dan@example.com")
    goto(page, r.detail_url("05"))
    items = [i for i in show_comments(page, "All") if COMMENT_MARKER not in i]
    need(len(items) == 4, f"Dan sees {len(items)} seeded comments")
    need(
        page.get_by_role("textbox", name="Comment (Markdown)").filter(visible=True).count() == 0,
        "Dan has a comment field",
    )
    need(page.get_by_role("button", name="Post comment").filter(visible=True).count() == 0, "Dan has 'Post comment'")
    for name in ("Mark addressed in", "Dismiss", "Reopen", "Withdraw"):
        need(comment_items(page).get_by_role("button", name=name).count() == 0, f"Dan has a '{name}' button")
    return "Dan sees all 4 comments; no comment field, no status buttons"


# -- 6 Editors-only comments --------------------------------------------------


def _comments_as(r: Run, email: str | None) -> tuple[Page, list[str]]:
    page = r.view_as(email) if email else r.admin()
    goto(page, r.detail_url("06"))
    return page, show_comments(page, "All")


@check("6.1")
def c6_1(r: Run) -> str:
    _, items = _comments_as(r, None)
    authors = [a for a in ("Bob Sales", "Carol Sales", "Review assistant") if any(a in i for i in items)]
    need(len(items) == 3 and len(authors) == 3, f"{len(items)} comments, authors {authors}")
    return "3 comments: Bob, Carol, Review assistant"


@check("6.2")
def c6_2(r: Run) -> str:
    page, items = _comments_as(r, "bob@example.com")
    need(len(items) == 1 and "Could the Sales roles open in December?" in items[0], f"Bob sees: {items}")
    if "You see only your own comments." in text(page):
        return "only his own comment; 'You see only your own comments.'"
    hint = (
        page.locator("#pd-comments p")
        .filter(has_text=re.compile(r"you see (only )?your own", re.IGNORECASE))
        .filter(visible=True)
    )
    need(hint.count(), "no hint that he sees only his own comments")
    return f"only his own comment; the hint's wording differs from the plan: '{norm(hint.first.inner_text())}'"


@check("6.3")
def c6_3(r: Run) -> str:
    _, items = _comments_as(r, "carol@example.com")
    need(len(items) == 1 and "Is the $610,000" in items[0], f"Carol sees: {items}")
    return "only her own ('Is the $610,000…')"


@check("6.4")
def c6_4(r: Run) -> str:
    page, items = _comments_as(r, "dan@example.com")
    need(not items, f"Dan sees {len(items)} comments")
    return "no comment ('" + norm(page.locator("#pd-comments-list").inner_text())[:80] + "')"


@check("6.5")
def c6_5(r: Run) -> str:
    _, items = _comments_as(r, "alice@example.com")
    need(len(items) == 3, f"Alice sees {len(items)} comments")
    return "all three"


# -- 7 Watch a shared artifact -------------------------------------------------


@setup("7")
def s7(r: Run) -> None:
    import seed

    dev = next(u for u in dc.expect(r.api.get("/api/users"), 200) if u["email"].lower() == "dev@localhost")
    if seed.reset_watch_prerequisites(r.api, dev["id"]):
        r.note("7", "setup: removed the watches/channels/watcher agent of an earlier run")


@check("7.1")
def c7_1(r: Run) -> str:
    page = r.admin(f"{MAIN}/artifacts")
    list_filter(page, "All I can see")
    list_facet(page, "Owner", "Alice Finance")
    titles = list_titles(page)
    need(titles == [T["07"]], f"All I can see, owner Alice Finance: {titles}")
    list_layout(page, "List")
    owner = list_cell(page, T["07"], "Made by")
    need(owner == "Alice Finance", f"owner shown as {owner!r}")
    list_filter(page, "My work")
    need(T["07"] not in list_titles(page), "Test 07 is under My work")
    return "owner Alice Finance: only the travel policy; not under My work"


@check("7.2")
def c7_2(r: Run) -> str:
    page = r.admin(f"{MAIN}/artifacts")
    list_item(page, T["07"]).get_by_role("link", name=T["07"], exact=True).click()
    page.get_by_role("link", name=re.compile(r"^Open details")).click()
    page.wait_for_load_state("networkidle")
    need(_h2(page, "Webhooks").count() == 0, "the admin sees Webhooks")
    open_section(page, "Watch this artifact")
    need(page.get_by_role("combobox", name="Where changes go").is_visible(), "the watch form is not shown")
    return "no Webhooks; Watch this artifact form shown"


@check("7.3")
def c7_3(r: Run) -> str:
    page = r.admin(r.detail_url("07"))
    open_section(page, "Watch this artifact")
    page.get_by_role("button", name="Create a watcher agent").click()
    agent = page.get_by_role("combobox", name="Agent")
    agent.wait_for(timeout=10_000)
    chosen = norm(agent.locator("option:checked").inner_text())
    need(chosen == "Artifact watcher", f"agent selected: {chosen!r}")
    instr = page.get_by_role("textbox", name="What your agent does with each change").input_value()
    need(len(instr.strip()) > 20, "the instruction is empty")
    need(
        page.get_by_role("link", name=re.compile(r"Review it in the agent builder")).is_visible(),
        "no 'Review it in the agent builder' link",
    )
    page.locator("[data-aw-submit]").click()
    stop = page.get_by_role("button", name="Stop watching")
    stop.wait_for(timeout=10_000)
    watch = norm(stop.locator("xpath=ancestor::li[1]").inner_text())
    need(watch.startswith("Artifact watcher"), f"saved watch: {watch!r}")
    return (
        f"'Artifact watcher' created with its instruction, selected, builder link shown; watch saved ('{watch[:50]}')"
    )


@check("7.4")
def c7_4(r: Run) -> str:
    page = r.admin(f"{MAIN}/artifacts")
    list_filter(page, "Watching")
    titles = list_titles(page)
    need(T["07"] in titles, f"Watching: {titles}")
    return f"Watching: {', '.join(titles)}"


@check("7.5")
def c7_5(r: Run) -> str:
    out = r.simulate("new-version")
    m = re.search(r"version (\d+) published \(daily allowance (\d+) EUR\)", out)
    need(m, f"unexpected output: {out.strip()[:120]}")
    return f"version {m.group(1)} published ({m.group(2)} EUR)"


@check("7.6")
def c7_6(r: Run) -> str:
    page = r.admin(r.detail_url("07"))
    open_section(page, "Watch this artifact")
    page.get_by_role("link", name="All my watches").click()
    page.wait_for_load_state("networkidle")
    need(page.get_by_role("heading", name="My watches").count() == 1, f"landed on {page.url}")
    deadline = time.monotonic() + WATCH_POLL_S
    while True:
        channel = _h2(page, "Channels").locator("xpath=following::li[1]")
        t = norm(channel.inner_text()) if channel.count() else ""
        if "Open the agent's answer" in t:
            return "agent channel: 'Open the agent's answer'"
        if "cannot run here: chat is turned off" in t:
            status = re.search(r"Your agent cannot run here[^.]*\.", t)
            return f"agent channel: '{status.group(0) if status else t[:80]}' (no model on this stack)"
        if time.monotonic() > deadline:
            raise Nok(f"no run status on the agent channel after {WATCH_POLL_S}s: {t[:160]!r}")
        page.wait_for_timeout(15_000)
        page.reload()
        page.wait_for_load_state("networkidle")


# -- 8 Readership and webhooks -------------------------------------------------


def _drop_webhooks(r: Run) -> int:
    hooks = dc.expect(r.api.get(f"/api/artifacts/{r.arts['08']['id']}/webhooks"), 200).get("data", [])
    for h in hooks:
        dc.expect(r.api.delete(f"/api/artifacts/{r.arts['08']['id']}/webhooks/{h['id']}"), 204)
    return len(hooks)


@setup("8")
def s8(r: Run) -> None:
    if _drop_webhooks(r):
        r.note("8", "setup: removed webhooks of an earlier run")


@teardown("8")
def t8(r: Run) -> None:
    if _drop_webhooks(r):
        r.note("8", "cleanup: the 8.3 webhook was removed again")


@check("8.1")
def c8_1(r: Run) -> str:
    page = r.admin(r.detail_url("08"))
    open_section(page, "Access analytics")
    head = section_title(page, "Access analytics")
    m = re.search(r"recording on · (\d+) opens?", head)
    need(m, f"the section says {head!r}")
    page.locator("#pd-readers-tbody tr").first.wait_for()
    readers = [norm(x.inner_text()) for x in page.locator("#pd-readers-tbody tr").all()]
    need(len(readers) == 2, f"readers: {readers}")
    need(
        any(x.startswith("Bob Sales") for x in readers) and any(x.startswith("Carol Sales") for x in readers),
        f"readers: {readers}",
    )
    need(all(" v1 " in f" {x} " for x in readers), f"versions: {readers}")
    opens = int(m.group(1))
    if opens != 2:
        # seed.py records one read per reader on every run (at most once per
        # 15-minute window), so re-seeding later adds opens.
        return f"recording on · {opens} opens (plan: 2; the seed re-reads on every run); Bob + Carol, both v1"
    return "recording on · 2 opens; Bob Sales + Carol Sales, both v1"


@check("8.2")
def c8_2(r: Run) -> str:
    raise Skip(f"by design no external service: {WEBHOOK_URL} is used instead of a webhook.site address")


@check("8.3")
def c8_3(r: Run) -> str:
    page = r.admin(r.detail_url("08"))
    open_section(page, "Webhooks")
    page.get_by_role("textbox", name="Receiver URL").fill(WEBHOOK_URL)
    page.locator("#pd-webhook-form").get_by_role("button", name="Send test").click()
    page.wait_for_function(
        "() => { const t = (document.getElementById('pd-webhook-test-result').textContent||'').trim();"
        " return t && !/^(Sending|Testing)/i.test(t); }",
        timeout=30_000,
    )
    test_result = norm(page.locator("#pd-webhook-test-result").inner_text())
    page.get_by_role("button", name="Add webhook").click()
    page.wait_for_load_state("networkidle")
    guide = page.locator("#aw-guide.is-open")
    try:
        guide.wait_for(timeout=3000)  # the "How to verify" guide opens after adding
    except Exception:  # noqa: BLE001 - no guide is fine
        pass
    if guide.count():
        guide.get_by_role("button", name="Close").click()
    page.locator("#pd-webhooks-tbody tr").filter(has_text=WEBHOOK_URL).wait_for(timeout=10_000)
    goto(page, f"{MAIN}/artifacts")
    list_filter(page, "My work")
    need(T["08"] in list_titles(page), "Test 08 is not under My work")
    obs = f"listed; Test 08 under My work; Send test: '{test_result}'"
    if not re.search(r"answered HTTP \d+|succeeded|delivered", test_result, re.IGNORECASE):
        raise Skip(obs + " (no answer from the receiver: egress)")
    return obs + " (the test POST reached example.com, which is not a webhook receiver)"


@check("8.4")
def c8_4(r: Run) -> str:
    page = r.admin(r.detail_url("08"))
    open_section(page, "Webhooks")
    before = page.locator("#pd-webhooks-tbody tr").count()
    page.get_by_role("textbox", name="Receiver URL").fill(LOCAL_WEBHOOK_URL)
    page.get_by_role("button", name="Add webhook").click()
    err = page.locator("#pd-webhook-err")
    err.wait_for(state="visible", timeout=10_000)
    msg = norm(err.inner_text())
    need("https" in msg.lower() or "public" in msg.lower(), f"the refusal does not explain the rule: {msg!r}")
    need(
        page.locator("#pd-webhooks-tbody tr").filter(has_text=LOCAL_WEBHOOK_URL).count() == 0,
        "the local webhook was added",
    )
    need(page.locator("#pd-webhooks-tbody tr").count() == before, "the webhook list changed")
    return f"refused: '{msg}'"


# -- 9 Over-sharing guard ------------------------------------------------------


def _access_groups(page: Page) -> list[str]:
    return [
        norm(tr.locator("td").first.inner_text()).split(" ")[0]
        for tr in page.locator("#pd-access-tbody tr[data-access-group]").all()
    ]


@check("9.1")
def c9_1(r: Run) -> str:
    page = r.admin(r.reader_url("09"))
    wait_live(page)
    page.wait_for_timeout(500)
    t = text(page)
    nums = re.findall(r"\$[\d,]{4,}", t)
    need(len(nums) >= 3, f"the board pack shows {len(nums)} amounts")
    need("No data yet" not in t and "Data unavailable" not in t, "a panel has no data")
    return f"board pack with numbers ({len(nums)} amounts; {asof(page)})"


def _refused_change(r: Run, change: Callable[[Page], None]) -> str:
    page = r.admin(r.detail_url("09"))
    open_section(page, "People & access")
    change(page)
    page.get_by_role("button", name="Save access").click()
    err = page.locator("#pd-access-err")
    err.wait_for(state="visible", timeout=10_000)
    msg = norm(err.inner_text())
    need("technical account" in msg.lower() or "audience" in msg.lower(), f"refusal: {msg!r}")
    goto(page, r.detail_url("09"))
    open_section(page, "People & access")
    groups = sorted(_access_groups(page))
    need(groups == ["Finance", "Leadership"], f"sharing after the refusal: {groups}")
    need(
        page.get_by_role("radio", name=re.compile(r"^Only the people and groups above")).is_checked(),
        "the link is no longer groups-only",
    )
    art = dc.expect(r.api.get(f"/api/artifacts/{r.arts['09']['id']}"), 200)
    need(art.get("visibility") != "public", "the artifact became public")
    return f"refused: '{msg}'; still Finance + Leadership, not public"


@check("9.2")
def c9_2(r: Run) -> str:
    def add_sales(page: Page) -> None:
        page.get_by_role("combobox", name="Group to add").fill("Sales")
        page.get_by_role("button", name="Add group").click()
        page.locator("#pd-access-tbody tr").filter(has_text="Sales").wait_for()

    return _refused_change(r, add_sales)


@check("9.3")
def c9_3(r: Run) -> str:
    return _refused_change(r, lambda page: page.get_by_role("radio", name=re.compile(r"^Public link")).check())


# -- 10 Company knowledge (Final) ----------------------------------------------


@teardown("10")
def t10(r: Run) -> None:
    art = dc.expect(r.api.get(f"/api/artifacts/{r.arts['10']['id']}"), 200)
    if art.get("status") != "final":
        dc.expect(r.api.patch(f"/api/artifacts/{r.arts['10']['id']}", json={"status": "final"}), 200)
        r.note("10", "cleanup: Test 10 set back to Final")


@check("10.1")
def c10_1(r: Run) -> str:
    page = r.admin(r.detail_url("10"))
    open_section(page, "Summary")
    summary = norm(page.locator("#pd-summary-text").inner_text())
    need(summary.startswith("The company-wide definition of an active customer"), f"summary: {summary[:80]!r}")
    for kw in ("active-customer", "definitions", "churn"):
        need(page.get_by_role("link", name=kw, exact=True).count() >= 1, f"keyword {kw!r} missing")
    open_section(page, "Lifecycle")
    need(section_title(page, "Lifecycle").endswith("Final"), f"lifecycle: {section_title(page, 'Lifecycle')!r}")
    status = norm(page.get_by_role("combobox", name="Status").locator("option:checked").inner_text())
    need(status == "Final", f"status: {status!r}")
    teaser = norm(page.locator("#pd-library-teaser").inner_text())
    need(teaser.startswith("Coming soon: add a Final artifact to the Library"), f"teaser: {teaser[:80]!r}")
    page.get_by_role("link", name="Tell us what you would need →").click()
    body = page.locator("#issue-body")
    body.wait_for(state="visible", timeout=5000)
    prefilled = body.input_value()
    need(prefilled.strip(), "Report a problem opened empty")
    r.shot("10.1-report-a-problem", page)
    page.keyboard.press("Escape")
    return f"Final; summary + active-customer/definitions/churn; the teaser link opens Report a problem prefilled ('{prefilled[:45]}…')"


@check("10.2")
def c10_2(r: Run) -> str:
    page = r.admin(r.reader_url("10"))
    menu = open_reader_menu(page)
    # Final artifact: the reader menu must not offer commenting at all.
    need(menu.get_by_role("link", name=re.compile(r"^Comment")).count() == 0, "the reader menu offers 'Comment'")
    goto(page, r.reader_url("10").rstrip("/") + "/review")
    page.wait_for_load_state("networkidle")
    page.locator("#rv-frame").wait_for()
    page.wait_for_function("() => /\\d+ thread/.test((document.getElementById('rv-count')||{}).textContent||'')")
    select_in_review_frame(page, "active customer")
    need(not page.locator("#rv-composer").is_visible(), "a comment composer opened")
    need(not page.locator("#rv-doc-composer").is_visible(), "the document comment box is offered")
    need(page.locator("#rv-closed").is_visible(), "no explanation that commenting is closed")
    return f"no Comment in the menu; review page: no composer; '{norm(page.locator('#rv-closed').inner_text())}'"


@check("10.3")
def c10_3(r: Run) -> str:
    page = r.admin(r.detail_url("10"))
    seen = []
    for target in ("Draft", "Final"):
        open_section(page, "Lifecycle")
        page.get_by_role("combobox", name="Status").select_option(target)
        _h2(page, "Lifecycle").locator("xpath=following::button[normalize-space()='Save'][1]").click()
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(800)
        goto(page, r.detail_url("10"))
        got = section_title(page, "Lifecycle")
        need(got.endswith(target), f"after saving {target}: {got!r}")
        seen.append(got)
    return " -> ".join(seen)


# -- 11 Long history -------------------------------------------------------------


@check("11.1")
def c11_1(r: Run) -> str:
    page = r.admin(r.detail_url("11"))
    open_section(page, "Versions")
    rows = page.locator("#pd-versions-tbody tr[data-version]")
    need(rows.count() == 7, f"{rows.count()} versions")
    notes = {int(row.get_attribute("data-version")): norm(row.locator("td").nth(2).inner_text()) for row in rows.all()}
    blank = [v for v in range(2, 8) if notes.get(v) in ("", "—", None)]
    need(not blank, f"versions without a note: {blank}")
    need("Faster acknowledgement: 5 minutes instead of 15" in notes.get(2, ""), f"v2 note: {notes.get(2)!r}")
    return "7 versions; v2-v7 have notes (v2: 'Faster acknowledgement: 5 minutes instead of 15')"


def _open_compare(page: Page, version: int) -> None:
    open_section(page, "Versions")
    page.locator(f'#pd-versions-tbody tr[data-version="{version}"]').get_by_role(
        "button", name="Compare with head"
    ).click()
    page.locator("#pd-compare-modal.is-open").wait_for()
    page.wait_for_function("() => /comparing/.test(document.getElementById('pd-compare-kind').textContent)")


def _frame(page: Page, version: int):
    for _ in range(60):
        for f in page.frames:
            if f"/v/{version}/embed" in f.url:
                return f
        page.wait_for_timeout(250)
    raise Nok(f"the v{version} side-by-side frame did not load")


@check("11.2")
def c11_2(r: Run) -> str:
    page = r.admin(r.detail_url("11"))
    _open_compare(page, 1)
    page.get_by_role("tab", name="Side by side").click()
    old, new = _frame(page, 1), _frame(page, 7)
    old.wait_for_load_state()
    new.wait_for_load_state()
    need(page.locator("#pd-compare-gate").is_hidden(), "gate: " + norm(page.locator("#pd-compare-gate").inner_text()))
    old.wait_for_function("() => document.querySelectorAll('.agnes-diff-mark-old').length > 0", timeout=10_000)
    new.wait_for_function("() => document.querySelectorAll('.agnes-diff-mark-new').length > 0", timeout=10_000)
    n_old = old.evaluate("document.querySelectorAll('.agnes-diff-mark-old').length")
    n_new = new.evaluate("document.querySelectorAll('.agnes-diff-mark-new').length")
    r.shot("11.2-side-by-side", page)
    top = "document.scrollingElement.scrollTop"
    box = page.locator("#pd-compare-frame-from").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.wheel(0, 600)
    page.wait_for_timeout(1200)
    need(old.evaluate(top) > 0, "the older side did not scroll (nothing to scroll?)")
    followed = new.evaluate(top)
    need(followed > 0, "the newer side did not follow the scroll")
    page.get_by_label("Scroll both versions together").uncheck()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.wheel(0, -2000)
    page.wait_for_timeout(1200)
    need(old.evaluate(top) == 0, "the older side did not scroll back")
    need(new.evaluate(top) == followed, "the newer side still follows with the checkbox off")
    page.get_by_label("Scroll both versions together").check()
    return f"{n_old} old (red) + {n_new} new (green) highlighted blocks; the other side follows the scroll, the checkbox turns it off"


def _diff(page: Page) -> tuple[int, int, str, str]:
    stats = norm(page.locator("#pd-compare-stats").inner_text())
    m = re.search(r"\+(\d+) −(\d+)", stats)
    need(m, f"stats: {stats!r}")
    added = " ".join(norm(x.inner_text()) for x in page.locator("#pd-compare-diff .pd-diff__row.is-add").all())
    removed = " ".join(norm(x.inner_text()) for x in page.locator("#pd-compare-diff .pd-diff__row.is-del").all())
    return int(m.group(1)), int(m.group(2)), added, removed


@check("11.3")
def c11_3(r: Run) -> str:
    page = r.admin(r.detail_url("11"))
    _open_compare(page, 1)
    a1, d1, _, _ = _diff(page)
    page.locator("#pd-compare-from").select_option("5")
    page.wait_for_function("() => /v5 → v7/.test(document.getElementById('pd-compare-kind').textContent)")
    page.wait_for_timeout(500)
    a5, d5, added, removed = _diff(page)
    need(a5 + d5 < a1 + d1, f"v5→v7 +{a5}/−{d5} is not fewer than v1→v7 +{a1}/−{d1}")
    changed = (added + " " + removed).lower()
    need("hour" in changed, "the hourly status updates are not among the changes")
    need("post-mortem" in changed or "postmortem" in changed, "the post-mortem deadline is not among the changes")
    return f"v5→v7 +{a5}/−{d5} (v1→v7 +{a1}/−{d1}): hourly updates, post-mortem deadline"


# -- 12 Agent exchange ---------------------------------------------------------


@check("12.1")
def c12_1(r: Run) -> str:
    page = r.admin(r.detail_url("12"))
    items = show_comments(page, "Addressed")
    need(len(items) == 1, f"Addressed: {items}")
    it = items[0]
    need("Review assistant" in it and "document" in it and "addressed in v2" in it, f"item: {it[:140]!r}")
    need("Cohort check: the rise starts with July sign-ups" in it, f"title: {it[:80]!r}")
    return "the Review assistant's document comment, addressed in v2"


@check("12.2")
def c12_2(r: Run) -> str:
    page = r.admin(r.detail_url("12"))
    show_comments(page, "Addressed")
    item = comment_items(page).filter(has_text="Cohort check: the rise starts with July sign-ups")
    item.get_by_role("button", name="Show full comment").click()
    body = item.locator(".pd-comments__body")
    body.wait_for()
    need(body.locator("table").count() >= 1, "no cohort table in the full comment")
    t = norm(body.locator("table").first.inner_text())
    need(re.search(r"cohort|july|jul", t, re.IGNORECASE), f"table: {t[:80]!r}")
    r.shot("12.2-full-comment", page)
    return "full comment with the cohort table"


@check("12.3")
def c12_3(r: Run) -> str:
    page = r.admin(r.detail_url("12"))
    _open_compare(page, 1)
    _, _, added, _ = _diff(page)
    need(re.search(r"8 July|July 8", added), "no cohort finding from July 8 among the added lines")
    rows = [
        (x.get_attribute("class") or "", norm(x.inner_text()))
        for x in page.locator("#pd-compare-diff .pd-diff__row").all()
    ]
    at = next((i for i, (_, t) in enumerate(rows) if "Next step" in t), None)
    need(at is not None and any("is-add" in c for c, _ in rows[at + 1 :]), "the 'Next step' section has no new text")
    return "v2 adds the July 8 cohort finding and a new 'Next step'"


# -- 13 Private draft ----------------------------------------------------------


@check("13.1")
def c13_1(r: Run) -> str:
    page = r.admin(r.detail_url("13"))
    open_section(page, "People & access")
    empty = page.locator("#pd-access-empty")
    need(empty.is_visible() and "Not shared with any group yet." in norm(empty.inner_text()), "groups are listed")
    who = norm(
        page.get_by_role("complementary")
        .locator("dt", has_text="Who can open it")
        .locator("xpath=following-sibling::dd[1]")
        .inner_text()
    )
    need(who.startswith("Only you"), f"Who sees what: {who!r}")
    need(section_title(page, "Lifecycle").endswith("Draft"), f"lifecycle: {section_title(page, 'Lifecycle')!r}")
    return "Not shared with any group yet; Who sees what: Only you; Draft"


@check("13.2")
def c13_2(r: Run) -> str:
    page = r.view_as("alice@example.com")
    goto(page, f"{MAIN}/artifacts")
    titles = list_titles(page)
    need(titles, "Alice's list is empty")
    need(T["13"] not in titles, "Test 13 is in Alice's list")
    goto(page, r.reader_url("13"))
    t = text(page)
    need(re.search(r"doesn't exist|not found", t, re.IGNORECASE), f"the reader link for Alice: {t[:100]!r}")
    return f"not in her list ({len(titles)} rows); the link says 'This page doesn't exist'"


# -- 14 Held by the security check (Test 15) ----------------------------------

HELD_FLAGGED = "Live data is held: the security check flagged this version."
HELD_ADMIN = "Live data is held until an admin approves this version."
HELD_AUTHOR = "Live data is held: the author of this version is not approved for per-reader data."


def review_api(r: Run, key: str) -> dict:
    return dc.expect(r.api.get(f"/api/artifacts/{r.arts[key]['id']}/code-review"), 200)


def held_reader(page: Page, url: str, message: str) -> str:
    """The reader page of a held viewer version: the document says why, no
    panel shows data, and the reader menu's Live data row says the same."""
    goto(page, url)
    wait_live(page, needle=message, timeout_ms=20_000)
    t = text(page)
    need("Latest deals" in t, "the document did not render")
    need(not re.search(r"@example\.com", t), "reader rows are shown although the data is held")
    need(page.get_by_role("button", name="Refresh").filter(visible=True).count() == 0, "a Refresh button is shown")
    menu = open_reader_menu(page)
    m = norm(menu.inner_text())
    need("Live data is not shown yet" in m and message in m, f"reader menu Live data: {m[:200]!r}")
    return f"'{message}' in the document and the reader menu; no rows, no Refresh"


def own_rows(page: Page, url: str, email: str, region: str) -> str:
    goto(page, url)
    _wait_rep_view(page)
    reps, regions = set(table_column(page, "Rep")), set(table_column(page, "Region"))
    need(reps == {email}, f"Latest deals reps: {sorted(reps)}")
    need(regions == {region}, f"Latest deals regions: {sorted(regions)}")
    return f"Deals {doc_numbers(page, 'Deals')}; only {email}, {region}"


def admin_decision(page: Page, button: str, reason: str) -> None:
    page.locator("#pd-review-reason").fill(reason)
    page.get_by_role("button", name=button, exact=True).click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(800)


@teardown("14")
def t14(r: Run) -> None:
    st = review_api(r, "15")
    if st.get("state") != "flagged":
        dc.expect(r.api.post(f"/api/artifacts/{r.arts['15']['id']}/code-review/rerun", json={}), 200)
        deadline = time.monotonic() + 90
        while review_api(r, "15").get("state") in (None, "pending") and time.monotonic() < deadline:
            time.sleep(2)
        r.note("14", f"cleanup: Test 15 re-run by the admin, check now {review_api(r, '15').get('state')}")


@check("14.1")
def c14_1(r: Run) -> str:
    return "Bob: " + held_reader(r.view_as("bob@example.com"), r.reader_url("15"), HELD_FLAGGED)


@check("14.2")
def c14_2(r: Run) -> str:
    return "you (Admin): " + held_reader(r.admin(), r.reader_url("15"), HELD_FLAGGED)


@check("14.3")
def c14_3(r: Run) -> str:
    page = r.admin(r.detail_url("15"))
    panel = review_panel(page)
    need(panel["summary"].startswith("Held — the check found a way"), f"check state: {panel['summary']!r}")
    need(panel["note"].startswith("Checked by scan"), f"who checked: {panel['note']!r}")
    need(
        panel["findings"].startswith("[high]") and "location.href" in panel["findings"],
        f"finding: {panel['findings'][:160]!r}",
    )
    need("in code that reads the live-data helper" in panel["findings"], f"finding: {panel['findings'][:200]!r}")
    need(panel["header"].endswith("data held"), f"Data header: {panel['header']!r}")
    r.shot("14.3-flagged", page)
    return f"Held — flagged by the scan; finding {panel['findings'][:70]}…"


@check("14.4")
def c14_4(r: Run) -> str:
    page = r.view_as("alice@example.com")
    goto(page, r.detail_url("15"))
    panel = review_panel(page)
    need(panel["summary"].startswith("Held — the check found a way"), f"Alice sees: {panel['summary']!r}")
    need("location.href" in panel["findings"], "Alice does not see the finding")
    need(not page.locator("#pd-review-rerun").is_visible(), "Re-run check is offered to an Editor on a flagged version")
    need(page.locator("#pd-review-approve").count() == 0, "Approve anyway is offered to a non-admin")
    return "Alice (Editor) sees the finding; no Re-run check, no Approve anyway (the API refuses an Editor's re-run of a flagged check: 403)"


@check("14.5")
def c14_5(r: Run) -> str:
    page = r.admin(r.detail_url("15"))
    review_panel(page)
    admin_decision(page, "Approve anyway", UT_APPROVAL_REASON)
    panel = review_panel(page)
    need(
        panel["summary"].startswith("Approved — readers see their own data."),
        f"after Approve anyway: {panel['summary']!r}",
    )
    need(UT_APPROVAL_REASON in panel["note"], f"reason not shown: {panel['note']!r}")
    need(panel["header"].endswith("data released"), f"Data header: {panel['header']!r}")
    bob = own_rows(r.view_as("bob@example.com"), r.reader_url("15"), "bob@example.com", "EU")
    return f"approved with the reason shown; Bob now: {bob}"


@check("14.6")
def c14_6(r: Run) -> str:
    page = r.admin(r.detail_url("15"))
    review_panel(page)
    admin_decision(page, "Revoke approval", UT_REVOKE_REASON)
    panel = review_panel(page)
    need(
        panel["summary"].startswith("Held until an Admin approves this version."), f"after Revoke: {panel['summary']!r}"
    )
    need(panel["header"].endswith("data held"), f"Data header: {panel['header']!r}")
    bob = held_reader(r.view_as("bob@example.com"), r.reader_url("15"), HELD_ADMIN)
    return f"'Held until an Admin approves this version.'; Bob: {bob}"


# -- 15 Author not approved (Test 16) ------------------------------------------


def _authors_group(r: Run) -> str:
    groups = {g["name"]: g["id"] for g in dc.expect(r.api.get("/api/admin/groups"), 200)}
    return groups[AUTHORS_GROUP]


def _alice(r: Run) -> dict:
    return next(u for u in dc.expect(r.api.get("/api/users"), 200) if u["email"].lower() == "alice@example.com")


def _authors(r: Run) -> set[str]:
    body = dc.expect(r.api.get(f"/api/admin/groups/{_authors_group(r)}/members"), 200)
    rows = body if isinstance(body, list) else body.get("members") or body.get("data") or []
    return {(m.get("email") or "").lower() for m in rows}


@setup("15")
def s15(r: Run) -> None:
    if "alice@example.com" in _authors(r):
        dc.expect(r.api.delete(f"/api/admin/groups/{_authors_group(r)}/members/{_alice(r)['id']}"), 204)
        r.note("15", "setup: Alice removed from the authors group (she was in it)")


@teardown("15")
def t15(r: Run) -> None:
    if "alice@example.com" in _authors(r):
        dc.expect(r.api.delete(f"/api/admin/groups/{_authors_group(r)}/members/{_alice(r)['id']}"), 204)
        r.note("15", f"cleanup: Alice removed from {AUTHORS_GROUP!r} again")


@check("15.1")
def c15_1(r: Run) -> str:
    return "Bob: " + held_reader(r.view_as("bob@example.com"), r.reader_url("16"), HELD_AUTHOR)


@check("15.2")
def c15_2(r: Run) -> str:
    page = r.admin(r.detail_url("16"))
    panel = review_panel(page)
    # The check itself passed (an admin approved it), but the version's own
    # publisher is not an approved live-data author — the combined gate,
    # not just the code review, decides the headline.
    need(
        panel["summary"].startswith("Held — the author of this version is not approved for per-reader data."),
        f"check state: {panel['summary']!r}",
    )
    need(SEED_APPROVAL_REASON in panel["note"], f"the admin's approval note: {panel['note']!r}")
    need(
        panel["author"].startswith("Held: the author of v") and f"“{AUTHORS_GROUP}”" in panel["author"],
        f"author line: {panel['author']!r}",
    )
    need(panel["header"].endswith("data held"), f"Data header: {panel['header']!r}")
    st = review_api(r, "16")
    need(st["author"]["user_id"] == _alice(r)["id"], "the head version was not published by Alice")
    r.shot("15.2-author-held", page)
    return f"code approved by the admin; '{panel['author'][:60]}…'; v{st['version']} published by Alice; data held"


def _group_person(r: Run, button: str) -> Page:
    """Admin -> Access -> the authors group -> People in this group -> find
    alice -> `button` (Add / Remove), the way the tester does it."""
    page = r.admin(f"{MAIN}/admin/access")
    page.get_by_text(AUTHORS_GROUP, exact=True).first.click()
    page.get_by_role("button", name="People in this group").click()
    page.locator("#ax-find").fill("alice")
    target = page.get_by_role("button", name=button, exact=True)
    target.first.wait_for()
    target.first.click()
    confirm = page.get_by_role("dialog").get_by_role("button", name=re.compile(r"^" + button))
    if confirm.count() and confirm.first.is_visible():
        confirm.first.click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(800)
    return page


@check("15.3")
def c15_3(r: Run) -> str:
    page = _group_person(r, "Add")
    need("alice@example.com" in _authors(r), f"Alice is not in {AUTHORS_GROUP!r} after Add")
    r.shot("15.3-alice-added", page)
    return f"Admin → Access → {AUTHORS_GROUP} → People in this group → alice → Add: she is a member"


@check("15.4")
def c15_4(r: Run) -> str:
    need("alice@example.com" in _authors(r), "precondition: Alice is not in the group (15.3 failed)")
    return "Bob: " + own_rows(r.view_as("bob@example.com"), r.reader_url("16"), "bob@example.com", "EU")


@check("15.5")
def c15_5(r: Run) -> str:
    need("alice@example.com" in _authors(r), "precondition: Alice is not in the group (15.3 failed)")
    _group_person(r, "Remove")
    need("alice@example.com" not in _authors(r), f"Alice is still in {AUTHORS_GROUP!r} after Remove")
    return "Alice removed; Bob: " + held_reader(r.view_as("bob@example.com"), r.reader_url("16"), HELD_AUTHOR)


# -- X Trash, search, tags -----------------------------------------------------


@teardown("X")
def tX(r: Run) -> None:
    art = dc.expect(r.api.get(f"/api/artifacts/{r.arts['14']['id']}"), 200)
    if art.get("status") != "trashed":
        dc.expect(r.api.delete(f"/api/artifacts/{r.arts['14']['id']}"), 204)
        r.note("X", "cleanup: Test 14 moved back to the trash")


@check("X.1")
def cX_1(r: Run) -> str:
    page = r.admin(f"{MAIN}/artifacts")
    list_filter(page, "Trash")
    titles = list_titles(page)
    need(titles == [T["14"]], f"Trash: {titles}")
    return "Trash: Test 14"


@check("X.2")
def cX_2(r: Run) -> str:
    page = r.admin(f"{MAIN}/artifacts")
    list_filter(page, "Trash")
    list_item(page, T["14"]).get_by_role("button", name=f"Actions for {T['14']}").click()
    page.get_by_role("menuitem", name="Restore", exact=True).click()
    page.get_by_text("Restored as a draft").wait_for()
    page.wait_for_load_state("networkidle")
    goto(page, r.detail_url("14"))
    need(section_title(page, "Lifecycle").endswith("Draft"), f"restored as {section_title(page, 'Lifecycle')!r}")
    goto(page, r.reader_url("14"))
    t = text(page)
    need("doesn't exist" not in t and "not found" not in t.lower(), f"reader link: {t[:100]!r}")
    r.state["restored_14"] = True
    return "restored as Draft; its reader link works"


@check("X.3")
def cX_3(r: Run) -> str:
    page = r.admin(f"{MAIN}/artifacts")
    list_filter(page, "All I can see")
    box = page.get_by_role("searchbox", name="Search artifacts")
    box.fill("policy")
    box.press("Enter")
    page.wait_for_url(re.compile(r"[?&]q=policy"))
    page.wait_for_load_state("networkidle")
    titles = list_titles(page)
    need(titles == [T["07"]], f"search 'policy': {titles}")
    return "policy -> Test 07"


def _clear_all(page: Page) -> None:
    clear = page.get_by_role("button", name="Clear all", exact=True)
    if clear.count():
        clear.first.click()
        page.wait_for_load_state("networkidle")
    box = page.get_by_role("searchbox", name="Search artifacts")
    if box.count() and box.input_value():
        box.fill("")
        page.wait_for_url(lambda url: "q=" not in url)
        page.wait_for_load_state("networkidle")


@check("X.4")
def cX_4(r: Run) -> str:
    page = r.admin()
    if "/artifacts" not in page.url:
        goto(page, f"{MAIN}/artifacts?q=policy")
    _clear_all(page)
    list_facet(page, "Tags", "live-data")
    tagged = sorted(list_titles(page))
    need(tagged == sorted(T[k] for k in ("01", "02", "09")), f"tag live-data: {tagged}")
    _clear_all(page)
    list_facet(page, "Data", "Live data")
    live = sorted(list_titles(page))
    need(live == sorted(T[k] for k in ("01", "02", "03", "09", "15")), f"Data: Live data: {live}")
    return "tag live-data: Test 01, 02, 09; Data: Live data: Test 01, 02, 03, 09, 15"


@check("X.5")
def cX_5(r: Run) -> str:
    page = r.admin()
    if "/artifacts" not in page.url:
        goto(page, f"{MAIN}/artifacts?data=Live+data")
    _clear_all(page)
    everything = {T[k] for k in T if k != "16" and (k != "14" or r.state.get("restored_14"))}
    got = {}
    for tab, want in (
        ("My work", everything - {T["07"]}),
        ("Sent to me", set()),
        ("All I can see", everything),
    ):
        list_filter(page, tab)
        titles = set(list_titles(page))
        need(titles == want, f"{tab}: extra {sorted(titles - want)}, missing {sorted(want - titles)}")
        got[tab] = len(titles)
    # Active filters show as chips under the bar: set a status and a tag
    # filter and expect a removable chip for each plus "Clear all".
    list_facet(page, "Status", "Draft")
    list_facet(page, "Tags", "finance")
    chips = [norm(x.inner_text()) for x in page.get_by_role("button", name=re.compile(r"^Clear ")).all()]
    need(page.get_by_role("button", name="Clear Status filter").count() == 1, f"no status chip; clear buttons: {chips}")
    need(page.get_by_role("button", name="Clear Tags filter").count() == 1, f"no tag chip; clear buttons: {chips}")
    need(page.get_by_role("button", name="Clear all", exact=True).count() == 1, "no 'Clear all'")
    _clear_all(page)
    return f"My work {got['My work']} (all but Test 07, 16), Sent to me 0 (Test 07 is shared with everyone, not sent), All I can see {got['All I can see']} (all but Test 16); filters shown as chips"


# ---------------------------------------------------------------------------
# driver
# ---------------------------------------------------------------------------


def selected(cid: str, only: list[str] | None) -> bool:
    return not only or cid in only or cid.split(".")[0] in only


def run(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan or os.environ.get("AGNES_DEMO_PLAN", "")).expanduser()
    if not plan_path.is_file():
        raise SystemExit("pass --plan <checklist.html> or set AGNES_DEMO_PLAN")
    plan = load_plan(plan_path)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else plan_path.parent / "auto-user-test" / stamp
    out.mkdir(parents=True, exist_ok=True)
    only = [s.strip() for s in args.only.split(",")] if args.only else None
    started = time.monotonic()

    if not args.no_seed:
        print("seeding (seed.py) ...", flush=True)
        env = {**os.environ, "AGNES_DEMO_PLAN": str(plan_path)}
        proc = subprocess.run([PY, str(HERE / "seed.py")], env=env, capture_output=True, text=True, check=False)
        (out / "seed.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
        if proc.returncode != 0:
            raise SystemExit(f"seed.py failed, see {out / 'seed.log'}")

    items = plan["items"]
    missing = [i["id"] for i in items if i["id"] not in CHECKS]
    if missing:
        raise SystemExit(f"no check function for plan ids: {missing}")
    results: dict[str, tuple[str, str]] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        r = Run(browser, out)
        sections = list(dict.fromkeys(it["section"] for it in items))
        for sec in sections:
            sec_items = [it for it in items if it["section"] == sec]
            todo = [it for it in sec_items if selected(it["id"], only)]
            for it in sec_items:
                if it not in todo:
                    results[it["id"]] = ("skip", "not run (--only)")
            if not todo:
                continue
            r.state = {}
            try:
                if sec in SETUP:
                    SETUP[sec](r)
            except Exception as exc:  # noqa: BLE001
                for it in todo:
                    results[it["id"]] = ("nok", f"section setup failed: {exc}")
                continue
            for it in todo:
                cid = it["id"]
                t0 = time.monotonic()
                try:
                    results[cid] = ("ok", CHECKS[cid](r) or "")
                except Skip as exc:
                    results[cid] = ("skip", str(exc))
                except Exception as exc:  # noqa: BLE001 - every failure is a NOK with its reason
                    if isinstance(exc, Nok):
                        reason = str(exc)
                    else:
                        reason = f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}"
                        (out / f"trace-{cid}.txt").write_text(traceback.format_exc(), encoding="utf-8")
                    shot = r.shot(f"{cid}-NOK")
                    results[cid] = ("nok", reason + (f" [screenshot: {shot}]" if shot else ""))
                print(
                    f"  [{results[cid][0].upper():4}] {cid} ({time.monotonic() - t0:.0f}s) {results[cid][1][:160]}",
                    flush=True,
                )
            try:
                if sec in TEARDOWN:
                    TEARDOWN[sec](r)
            except Exception as exc:  # noqa: BLE001
                r.note(sec, f"cleanup failed: {exc}")
            r.close_extra()
        browser.close()

    now = datetime.now(UTC)
    export = {
        "plan": "artifacts-user-test",
        "version": 1,
        "exported_at": now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z",
        "items": [
            {
                "id": it["id"],
                "section": it["section"],
                "section_title": it["section_title"],
                "step": it["step"],
                "expected": it["expected"],
                "result": results[it["id"]][0],
                "note": results[it["id"]][1],
            }
            for it in items
        ],
        "section_notes": {s["id"]: "; ".join(r.section_notes.get(s["id"], [])) for s in plan["sections"]},
    }
    (out / "results.json").write_text(json.dumps(export, ensure_ascii=False, indent=2), encoding="utf-8")

    duration = time.monotonic() - started
    counts = {k: sum(1 for v in results.values() if v[0] == k) for k in ("ok", "nok", "skip")}
    lines = [
        f"Artifacts user test, automated run {stamp}",
        f"{len(items)} checks: {counts['ok']} OK, {counts['nok']} NOK, {counts['skip']} skip; {duration / 60:.1f} min",
        "",
    ]
    for kind in ("nok", "skip", "ok"):
        for it in items:
            res, note = results[it["id"]]
            if res == kind:
                lines.append(f"[{res.upper()}] {it['id']} {it['step'][:90]}")
                lines.append(f"       {note}")
    notes = [f"section {k}: {v}" for k, v in export["section_notes"].items() if v]
    if notes:
        lines += ["", "Setup / cleanup:", *notes]
    lines += ["", f"results: {out / 'results.json'}"]
    summary = "\n".join(lines)
    (out / "summary.txt").write_text(summary + "\n", encoding="utf-8")
    print("\n" + summary)
    return 1 if counts["nok"] else 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", help="checklist HTML with the plan-data island (default: $AGNES_DEMO_PLAN)")
    ap.add_argument("--out", help="output directory (default: <plan dir>/auto-user-test/<timestamp>)")
    ap.add_argument("--no-seed", action="store_true", help="do not run seed.py first")
    ap.add_argument("--only", help="comma-separated sections or check ids, e.g. 1,5.4,X")
    ap.add_argument("--headed", action="store_true", help="show the browser")
    raise SystemExit(run(ap.parse_args()))


if __name__ == "__main__":
    main()
