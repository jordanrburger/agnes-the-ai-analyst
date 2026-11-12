from __future__ import annotations

import base64
import hashlib
import io
import math
import os
import re
import secrets
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urldefrag, urlsplit

import httpx
import yaml

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._config import RemoteConfig
from tests.remote._seed import CLEANUP_OK_STATUSES, Seeder, SeedError

REPO_ROOT = Path(__file__).resolve().parents[2]
PNPM_LOCK = REPO_ROOT / "web" / "pnpm-lock.yaml"
VENDORED_AXE = REPO_ROOT / "web" / "node_modules" / "axe-core" / "axe.min.js"
AXE_TARBALL_MEMBER = "package/axe.min.js"
SYSTEM_ADMIN_GROUP = "Admin"
UI_ADMIN_PERSONA = "ui_admin"

ENV_BROWSERS = "AGNES_RC_UI_BROWSERS"
ENV_VIEWPORTS = "AGNES_RC_UI_VIEWPORTS"
ENV_NPM_REGISTRY = "AGNES_RC_NPM_REGISTRY"
ENV_AXE_JS = "AGNES_RC_UI_AXE_JS"
ENV_NAV_TIMEOUT_S = "AGNES_RC_UI_NAV_TIMEOUT_S"
ENV_IDLE_TIMEOUT_S = "AGNES_RC_UI_IDLE_TIMEOUT_S"
ENV_SETTLE_TIMEOUT_S = "AGNES_RC_UI_SETTLE_TIMEOUT_S"
DEFAULT_BROWSERS = "chromium,firefox,webkit"
DEFAULT_VIEWPORTS = "768x1024,1440x900"
DEFAULT_NPM_REGISTRY = "https://registry.npmjs.org"
DEFAULT_NAV_TIMEOUT_S = 45.0
DEFAULT_IDLE_TIMEOUT_S = 10.0
DEFAULT_SETTLE_TIMEOUT_S = 10.0
LOGIN_VIEWPORT = {"width": 1440, "height": 900}

AXE_TAGS = ("wcag2a", "wcag2aa", "wcag21a", "wcag21aa")
BLOCKING_IMPACTS = ("serious", "critical")
MESSAGE_LIMIT = 160
AXE_NODES_SHOWN = 5
AXE_NODE_DATA = ("fgColor", "bgColor", "contrastRatio", "expectedContrastRatio", "messageKey")
LOADING_PLACEHOLDERS = "[data-skeleton], [data-page-skeleton]"
RESTART_MIN_COUNT = 2
RESTART_WINDOW_MS = 250
OFFENDER_TEXT_LIMIT = 40

ANON = "anon"
ANALYST = "analyst_a"
ADMIN = UI_ADMIN_PERSONA

PAGES: tuple[tuple[str, str, str], ...] = (
    ("login", "/login", ANON),
    ("login_password", "/login/password", ANON),
    ("password_reset", "/auth/password/reset", ANON),
    ("home", "/home", ANALYST),
    ("library", "/library", ANALYST),
    ("package_detail", "/catalog/p/{package_slug}", ANALYST),
    ("chat", "/chat", ANALYST),
    ("agents", "/agents", ANALYST),
    ("agent_builder", "/agents?open={agent_id}", ANALYST),
    ("profile", "/settings/profile", ANALYST),
    ("whats_new", "/whats-new", ANALYST),
    ("admin_users", "/admin/users", ADMIN),
    ("admin_server_config", "/admin/server-config", ADMIN),
    ("admin_activity", "/admin/activity", ADMIN),
)

KNOWN_AXE: dict[str, dict[str, str]] = {}

AXE_RUN_JS = """async (args) => {
  const r = await axe.run(document, {iframes: false, runOnly: {type: 'tag', values: args.tags},
    resultTypes: ['violations']});
  const nodeData = (n) => {
    const check = [...n.any, ...n.all, ...n.none].find(c => c.data && typeof c.data === 'object');
    const data = {};
    for (const key of args.dataKeys) if (check && check.data[key] != null) data[key] = check.data[key];
    return data;
  };
  return r.violations.map(v => ({id: v.id, impact: v.impact, count: v.nodes.length,
    nodes: v.nodes.map(n => ({target: n.target.map(String).join(' '), data: nodeData(n)}))}));
}"""

SETTLE_JS = """async (args) => {
  const deadline = performance.now() + args.timeoutMs;
  const left = () => deadline - performance.now();
  const within = (promise) => new Promise(resolve => {
    const timer = setTimeout(() => resolve(false), Math.max(0, left()));
    const done = () => { clearTimeout(timer); resolve(true); };
    promise.then(done, done);
  });
  const frame = () => within(new Promise(resolve => requestAnimationFrame(() => resolve())));
  const rendered = (el) => el.checkVisibility ? el.checkVisibility({visibilityProperty: true})
    : el.getClientRects().length > 0;
  const loading = () => Array.from(document.querySelectorAll(args.placeholders)).some(rendered);
  const lastSeen = new WeakMap();
  let check = 0;
  const nameOf = (a) => `${a.effect.pseudoElement || ''}|${a.animationName || a.transitionProperty || a.id || ''}`;
  const isRestarted = (a) => {
    const target = a.effect.target;
    if (!target) return false;
    const name = nameOf(a);
    const seen = lastSeen.get(target) || new Map();
    lastSeen.set(target, seen);
    const before = seen.get(name);
    const now = performance.now();
    const unbroken = Boolean(before) && before.check >= check - 1;
    const replaced = unbroken && before.animation !== a;
    const restarts = unbroken ? before.restarts + (replaced ? 1 : 0) : 0;
    const changedAt = unbroken && !replaced ? before.changedAt : now;
    seen.set(name, {animation: a, check, restarts, changedAt});
    return restarts >= args.restartMinCount && now - changedAt <= args.restartWindowMs;
  };
  const animating = () => {
    check += 1;
    return document.getAnimations().filter(a => a.playState === 'running' && a.effect
      && Number.isFinite(a.effect.getComputedTiming().endTime)).filter(a => !isRestarted(a));
  };
  for (;;) {
    if (!(await within(document.fonts.ready))) return 'web fonts still loading';
    while (loading()) {
      if (left() <= 0 || !(await frame())) return 'loading placeholders still shown';
    }
    if (animating().length) {
      while (animating().length) {
        if (left() <= 0 || !(await frame())) return 'animations still running';
      }
      continue;
    }
    if (!(await frame()) || !(await frame())) return 'no animation frame rendered';
    if (document.fonts.status === 'loaded' && !loading() && !animating().length) return null;
    if (left() <= 0) return 'page kept changing';
  }
}"""

HSCROLL_JS = """() => {
  const de = document.documentElement, b = document.body;
  return Math.max(de.scrollWidth, b ? b.scrollWidth : 0) - de.clientWidth;
}"""

HSCROLL_OFFENDERS_JS = """(args) => {
  const edge = document.documentElement.clientWidth;
  const contained = new Map();
  const isContained = (el) => {
    if (!el || el === document.body || el === document.documentElement) return false;
    if (contained.has(el)) return contained.get(el);
    const style = getComputedStyle(el);
    const result = style.position === 'fixed' || style.overflowX !== 'visible' || isContained(el.parentElement);
    contained.set(el, result);
    return result;
  };
  const reach = new Map();
  const records = [];
  for (const el of document.body ? document.body.querySelectorAll('*') : []) {
    const bound = reach.get(el.parentElement);
    if (bound !== undefined) reach.set(el, bound);
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.right <= edge || isContained(el.parentElement)) continue;
    if (getComputedStyle(el).position === 'fixed') continue;
    if (bound !== undefined && rect.right <= bound) continue;
    reach.set(el, rect.right);
    records.push({
      tag: el.tagName.toLowerCase(),
      id: el.id || '',
      classes: Array.from(el.classList),
      text: (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, args.textLimit),
      right: rect.right,
      width: rect.width,
    });
  }
  return records;
}"""

_CSS_HEX_ESCAPE = re.compile(r"\\([0-9a-fA-F]{1,6})(?:\r\n|[ \t\n\r\f])?")
_CSS_CHAR_ESCAPE = re.compile(r"\\(.)")
_SECRET_QUERY = re.compile(r"(token|code|jwt|session|sig|key|password)=[^&\s\"']+", re.IGNORECASE)


_SIGN_IN_FORM = "form:has(input[type=password])"
_SIGN_IN_EMAIL = f"#email-signin, {_SIGN_IN_FORM} input[type=email]"
_SIGN_IN_PASSWORD = f"{_SIGN_IN_FORM} input[type=password]"
_SIGN_IN_SUBMIT = f"#signin-tab button[type=submit], {_SIGN_IN_FORM} button[type=submit]"


class UiSetupError(RuntimeError):
    pass


def _env_list(name: str, default: str) -> list[str]:
    raw = os.environ.get(name, "").strip() or default
    return [item.strip() for item in raw.split(",") if item.strip()]


def _env_seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number, got {raw!r}")
    return value


def browsers() -> list[str]:
    return _env_list(ENV_BROWSERS, DEFAULT_BROWSERS)


def viewports() -> list[tuple[int, int]]:
    parsed = []
    for item in _env_list(ENV_VIEWPORTS, DEFAULT_VIEWPORTS):
        width, _, height = item.partition("x")
        if not (width.isdigit() and height.isdigit()):
            raise ValueError(f"{ENV_VIEWPORTS} entries must look like 1440x900, got {item!r}")
        parsed.append((int(width), int(height)))
    return parsed


def nav_timeout_ms() -> float:
    return _env_seconds(ENV_NAV_TIMEOUT_S, DEFAULT_NAV_TIMEOUT_S) * 1000


def idle_timeout_ms() -> float:
    return _env_seconds(ENV_IDLE_TIMEOUT_S, DEFAULT_IDLE_TIMEOUT_S) * 1000


def settle_timeout_ms() -> float:
    return _env_seconds(ENV_SETTLE_TIMEOUT_S, DEFAULT_SETTLE_TIMEOUT_S) * 1000


def page_matrix() -> list[tuple[str, int, int, str]]:
    return [(b, w, h, key) for b in browsers() for (w, h) in viewports() for key, _, _ in PAGES]


def matrix_id(browser: str, width: int, height: int, key: str) -> str:
    return f"{browser}-{width}-{key}"


def _pinned_axe() -> tuple[str, str]:
    lock = yaml.safe_load(PNPM_LOCK.read_text())
    version = str(lock["importers"]["."]["devDependencies"]["axe-core"]["version"])
    integrity = str(lock["packages"][f"axe-core@{version}"]["resolution"]["integrity"])
    return version, integrity


def load_axe_source(cache_dir: Path) -> str:
    override = os.environ.get(ENV_AXE_JS, "").strip()
    if override:
        return Path(override).read_text()
    if VENDORED_AXE.is_file():
        return VENDORED_AXE.read_text()
    version, integrity = _pinned_axe()
    algorithm, _, expected_b64 = integrity.partition("-")
    target = cache_dir / f"axe-core-{version}.min.js"
    if target.is_file():
        return target.read_text()
    registry = (os.environ.get(ENV_NPM_REGISTRY, "").strip() or DEFAULT_NPM_REGISTRY).rstrip("/")
    url = f"{registry}/axe-core/-/axe-core-{version}.tgz"
    try:
        response = httpx.get(url, timeout=60, follow_redirects=True)
    except httpx.HTTPError as exc:
        raise UiSetupError(f"axe-core {version} download failed: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise UiSetupError(f"axe-core {version} download failed: status={response.status_code}")
    digest = base64.b64encode(hashlib.new(algorithm, response.content).digest()).decode()
    if digest != expected_b64:
        raise UiSetupError(f"axe-core {version} tarball does not match the web/pnpm-lock.yaml integrity")
    with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as archive:
        member = archive.extractfile(AXE_TARBALL_MEMBER)
        if member is None:
            raise UiSetupError(f"axe-core {version} tarball has no {AXE_TARBALL_MEMBER}")
        source = member.read().decode()
    cache_dir.mkdir(parents=True, exist_ok=True)
    target.write_text(source)
    return source


def widest_offenders(records: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    return sorted(records, key=lambda r: (-r["width"], -r["right"]))[:count]


def describe_offender(record: dict[str, Any]) -> str:
    selector = record["tag"] + (f"#{record['id']}" if record["id"] else "")
    selector += "".join(f".{name}" for name in record["classes"])
    text = f" {record['text']!r}" if record["text"] else ""
    return f"{selector}{text} right={round(record['right'])} width={round(record['width'])}"


def hscroll_message(audit: PageAudit, count: int) -> str:
    message = f"UI: the page scrolls {audit.hscroll}px sideways"
    if audit.hscroll_offenders_error:
        return f"{message}; offenders not collected: {audit.hscroll_offenders_error}"
    if not audit.hscroll_offenders:
        return f"{message}; no element extends past the viewport's right edge"
    offenders = widest_offenders(audit.hscroll_offenders, count)
    return f"{message}; widest offenders: " + "; ".join(describe_offender(r) for r in offenders)


def scrub(text: str, base_url: str) -> str:
    cleaned = _SECRET_QUERY.sub(lambda m: m.group(1) + "=REDACTED", text or "")
    return cleaned.replace(base_url, "")[:MESSAGE_LIMIT]


def redact_selector(selector: str) -> str:
    out: list[str] = []
    operators = 0
    i = 0
    while i < len(selector):
        char = selector[i]
        if char == "\\":
            out.append(selector[i : i + 2])
            i += 2
        elif char in "\"'":
            end = i + 1
            while end < len(selector) and selector[end] != char:
                end += 2 if selector[end] == "\\" else 1
            out.append('"REDACTED"')
            i = end + 1
        else:
            operators += char == "="
            out.append(char)
            i += 1
    redacted = "".join(out)
    return "REDACTED" if unescape_css(redacted).count("=") > operators else redacted


def unescape_css(selector: str) -> str:
    hex_decoded = _CSS_HEX_ESCAPE.sub(lambda m: chr(min(int(m.group(1), 16), 0x10FFFF) or 0xFFFD), selector)
    return _CSS_CHAR_ESCAPE.sub(r"\1", hex_decoded)


def describe_axe_node(node: dict[str, Any]) -> str:
    data = node.get("data") or {}
    details = " ".join(f"{key}={data[key]}" for key in AXE_NODE_DATA if key in data)
    return f"{node['target']}" + (f" [{details}]" if details else "")


def axe_message(blocking: list[dict[str, Any]], unsettled: list[str], network_busy: str | None) -> str:
    parts = []
    for violation in blocking:
        nodes = violation.get("nodes") or []
        shown = "; ".join(describe_axe_node(n) for n in nodes[:AXE_NODES_SHOWN])
        more = f"; +{len(nodes) - AXE_NODES_SHOWN} more" if len(nodes) > AXE_NODES_SHOWN else ""
        parts.append(f"{violation['id']}({violation['impact']} x{violation['count']}): {shown}{more}")
    message = f"UI: axe {'/'.join(BLOCKING_IMPACTS)} violations not in the known list: " + " | ".join(parts)
    notes = [*unsettled, *([network_busy] if network_busy else [])]
    if notes:
        message += f" | page not settled: {', '.join(notes)}"
    return message


@dataclass
class UiCredentials:
    email: str
    password: str = field(repr=False)


def _expect(response: httpx.Response, *statuses: int, what: str) -> dict:
    if response.status_code not in statuses:
        raise SeedError(f"ui seed step '{what}' failed: {brief(response)}")
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


def _delete_action(client: RemoteClient, path: str):
    def run() -> None:
        response = client.delete(path)
        if response.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(response))

    return run


def create_admin_persona(cfg: RemoteConfig, seeder: Seeder, admin: RemoteClient) -> UiCredentials:
    email = cfg.persona_email(UI_ADMIN_PERSONA)
    created = admin.post(
        "/api/users", json={"email": email, "name": f"RC regression {UI_ADMIN_PERSONA}", "send_invite": True}
    )
    body = _expect(created, 201, what="create ui admin user")
    user_id = body["id"]
    seeder.register_cleanup(
        f"user {UI_ADMIN_PERSONA} ({user_id})", _delete_action(admin, f"/api/users/{user_id}?hard=true")
    )
    setup_token = (parse_qs(urlsplit(body.get("invite_url") or "").query).get("token") or [""])[0]
    if not setup_token:
        raise SeedError("POST /api/users returned no usable invite_url for the ui admin persona")
    password = secrets.token_urlsafe(24)
    assert cfg.base_url
    with RemoteClient(cfg.base_url, None, cfg.http_timeout_s) as anonymous:
        redeemed = anonymous.post(
            "/auth/password/setup", json={"email": email, "token": setup_token, "password": password}
        )
    _expect(redeemed, 200, what="password setup of the ui admin persona")
    groups = admin.get("/api/admin/groups")
    if groups.status_code != 200:
        raise SeedError(f"ui seed step 'list groups' failed: {brief(groups)}")
    admin_group = next(
        (g for g in json_or_none(groups) or [] if isinstance(g, dict) and g.get("name") == SYSTEM_ADMIN_GROUP), None
    )
    if not admin_group:
        raise SeedError(f"no {SYSTEM_ADMIN_GROUP!r} group on the instance")
    added = admin.post(f"/api/admin/groups/{admin_group['id']}/members", json={"email": email})
    _expect(added, 201, what="add the ui admin persona to the Admin group")
    seeder.register_cleanup(
        f"Admin membership of {UI_ADMIN_PERSONA}",
        _delete_action(admin, f"/api/admin/groups/{admin_group['id']}/members/{user_id}"),
    )
    return UiCredentials(email=email, password=password)


TEARDOWN_CANCELLATIONS = frozenset({"net::ERR_ABORTED", "Load request cancelled", "NS_BINDING_ABORTED"})
NAVIGATION_CANCELLABLE_BEACONS = frozenset({"/api/telemetry/web-journeys"})


@dataclass
class PageAudit:
    status: int | None = None
    final_path: str = ""
    error: str | None = None
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    failed_requests: list[str] = field(default_factory=list)
    hscroll: int | None = None
    hscroll_offenders: list[dict[str, Any]] = field(default_factory=list)
    hscroll_offenders_error: str | None = None
    axe: list[dict[str, Any]] | None = None
    axe_error: str | None = None
    unsettled: list[str] = field(default_factory=list)
    network_busy: str | None = None


class UiRunner:
    def __init__(self, cfg: RemoteConfig, axe_source: str | None, axe_unavailable: str | None) -> None:
        from playwright.sync_api import sync_playwright

        assert cfg.base_url
        self.base_url = cfg.base_url
        self.hscroll_tolerance_px = cfg.ui_hscroll_tolerance_px
        self.axe_source = axe_source
        self.axe_unavailable = axe_unavailable
        self._pw_cm = sync_playwright()
        self._pw = self._pw_cm.start()
        self._browsers: dict[str, Any] = {}
        self._unavailable: dict[str, str] = {}
        self._states: dict[tuple[str, str], dict] = {}
        self._audits: dict[tuple[str, int, int, str], PageAudit] = {}

    def close(self) -> None:
        for browser in self._browsers.values():
            browser.close()
        self._browsers.clear()
        self._pw_cm.__exit__(None, None, None)

    def browser_unavailable(self, name: str) -> str | None:
        self._browser(name)
        return self._unavailable.get(name)

    def _browser(self, name: str):
        if name in self._browsers or name in self._unavailable:
            return self._browsers.get(name)
        from playwright.sync_api import Error as PlaywrightError

        launcher = getattr(self._pw, name, None)
        if launcher is None:
            self._unavailable[name] = f"unknown Playwright browser {name!r}"
            return None
        try:
            self._browsers[name] = launcher.launch()
        except PlaywrightError:
            self._unavailable[name] = (
                f"Playwright {name} is not installed; run `playwright install {name}` to enable the UI suite"
            )
            return None
        return self._browsers[name]

    def storage_state(self, browser_name: str, persona: str, creds: UiCredentials) -> dict:
        key = (browser_name, persona)
        if key not in self._states:
            context = self._browser(browser_name).new_context(viewport=LOGIN_VIEWPORT)
            try:
                page = context.new_page()
                page.goto(self.base_url + "/login/password", wait_until="domcontentloaded", timeout=nav_timeout_ms())
                page.locator(_SIGN_IN_EMAIL).fill(creds.email)
                page.locator(_SIGN_IN_PASSWORD).fill(creds.password)
                page.locator(_SIGN_IN_SUBMIT).click()
                page.wait_for_url(lambda url: "/login" not in url, timeout=nav_timeout_ms())
                self._states[key] = context.storage_state()
            finally:
                context.close()
        return self._states[key]

    def audit(self, browser_name: str, width: int, height: int, key: str, path: str, state: dict | None) -> PageAudit:
        cache_key = (browser_name, width, height, key)
        if cache_key not in self._audits:
            self._audits[cache_key] = self._run_audit(browser_name, width, height, path, state)
        return self._audits[cache_key]

    def _run_audit(self, browser_name: str, width: int, height: int, path: str, state: dict | None) -> PageAudit:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeout

        result = PageAudit()
        kwargs: dict[str, Any] = {"viewport": {"width": width, "height": height}}
        if state is not None:
            kwargs["storage_state"] = state
        context = self._browser(browser_name).new_context(**kwargs)
        base = self.base_url
        closing = False
        navigations = 0
        started_at: dict[Any, int] = {}
        leaving: set[Any] = set()
        try:
            page = context.new_page()

            def count_navigation(frame: Any) -> None:
                nonlocal navigations
                if frame == page.main_frame:
                    navigations += 1
                    committed = urldefrag(frame.url).url
                    leaving.difference_update({req for req in leaving if urldefrag(req.url).url == committed})

            def note_request(req: Any) -> None:
                started_at.setdefault(req, navigations)
                if req.is_navigation_request() and req.frame == page.main_frame:
                    leaving.discard(req.redirected_from)
                    leaving.add(req)

            def cancelled_by_navigation(req: Any) -> bool:
                if req.failure not in TEARDOWN_CANCELLATIONS:
                    return False
                if closing:
                    return True
                beacon = urlsplit(req.url).path in NAVIGATION_CANCELLABLE_BEACONS
                return beacon and (bool(leaving) or navigations > started_at.get(req, navigations))

            page.on("framenavigated", count_navigation)
            page.on("request", note_request)
            page.on("requestfailed", lambda req: leaving.discard(req))
            page.on(
                "console",
                lambda msg: result.console_errors.append(scrub(msg.text, base)) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda exc: result.page_errors.append(scrub(str(exc), base)))
            page.on(
                "requestfailed",
                lambda req: (
                    result.failed_requests.append(f"{urlsplit(req.url).path} failed={scrub(req.failure or '', base)}")
                    if not cancelled_by_navigation(req)
                    else None
                ),
            )
            page.on(
                "response",
                lambda resp: (
                    result.failed_requests.append(f"{urlsplit(resp.url).path} status={resp.status}")
                    if resp.status >= 400
                    else None
                ),
            )
            try:
                response = page.goto(base + path, wait_until="load", timeout=nav_timeout_ms())
                result.status = response.status if response else None
                try:
                    page.wait_for_load_state("networkidle", timeout=idle_timeout_ms())
                except PlaywrightTimeout:
                    result.network_busy = f"network not idle after {idle_timeout_ms() / 1000:g}s"
                self._settle(page, result)
                result.final_path = urlsplit(page.url).path
                result.hscroll = int(page.evaluate(HSCROLL_JS))
            except PlaywrightError as exc:
                result.error = f"{type(exc).__name__}: {scrub(str(exc).splitlines()[0], base)}"
                return result
            if result.hscroll > self.hscroll_tolerance_px:
                try:
                    records = page.evaluate(HSCROLL_OFFENDERS_JS, {"textLimit": OFFENDER_TEXT_LIMIT})
                    result.hscroll_offenders = [
                        {
                            **r,
                            "id": scrub(r["id"], base),
                            "classes": [scrub(name, base) for name in r["classes"]],
                            "text": scrub(r["text"], base),
                        }
                        for r in records
                    ]
                except PlaywrightError as exc:
                    result.hscroll_offenders_error = f"{type(exc).__name__}: {scrub(str(exc).splitlines()[0], base)}"
            if self.axe_source is not None:
                try:
                    page.add_script_tag(content=self.axe_source)
                    result.axe = self._axe(page, base)
                    if any(v.get("impact") in BLOCKING_IMPACTS for v in result.axe):
                        self._settle(page, result)
                        result.axe = self._axe(page, base)
                except PlaywrightError as exc:
                    result.axe_error = f"{type(exc).__name__}: {scrub(str(exc).splitlines()[0], base)}"
        finally:
            closing = True
            context.close()
        return result

    @staticmethod
    def _settle(page: Any, result: PageAudit) -> None:
        reason = page.evaluate(
            SETTLE_JS,
            {
                "timeoutMs": settle_timeout_ms(),
                "placeholders": LOADING_PLACEHOLDERS,
                "restartMinCount": RESTART_MIN_COUNT,
                "restartWindowMs": RESTART_WINDOW_MS,
            },
        )
        if reason and reason not in result.unsettled:
            result.unsettled.append(reason)

    @staticmethod
    def _axe(page: Any, base: str) -> list[dict[str, Any]]:
        violations = page.evaluate(AXE_RUN_JS, {"tags": list(AXE_TAGS), "dataKeys": list(AXE_NODE_DATA)})
        for violation in violations:
            for node in violation["nodes"]:
                node["target"] = scrub(unescape_css(redact_selector(node["target"])), base)
        return violations
