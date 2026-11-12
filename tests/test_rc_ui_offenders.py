from __future__ import annotations

import os

import pytest

from tests.remote import _config
from tests.remote._ui import (
    HSCROLL_OFFENDERS_JS,
    OFFENDER_TEXT_LIMIT,
    PageAudit,
    describe_offender,
    hscroll_message,
    widest_offenders,
)

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PlaywrightError = Exception
    sync_playwright = None
    PLAYWRIGHT_AVAILABLE = False

TABLET = {"width": 768, "height": 1024}
OVERFLOWING_PAGE = """<!doctype html><html><head><style>
body{margin:0;padding:0 16px}
.lib-table{width:933px}
.scroller{overflow-x:auto}.scroller table{width:1400px}
.clip{overflow:hidden}.clip div{width:1200px}
.drawer{position:fixed;top:0;left:100%;width:600px;height:40px}
.narrow{width:100px}.narrow p{width:850px}
</style></head><body>
<div class="lib-tablewrap"><table id="lib" class="data-table lib-table"><tr><td>Name</td><td>Rows</td></tr></table></div>
<div class="scroller"><table class="wide-ok"><tr><td>scrolls inside its wrapper</td></tr></table></div>
<div class="clip"><div class="clipped">clipped</div></div>
<div class="drawer">off-canvas drawer</div>
<section class="outer" style="width:900px"><div class="narrow"><p class="inner">nested</p></div></section>
<article class="host" style="position:relative;width:820px"><div><span class="far" style="position:absolute;left:0;width:1100px">far</span></div></article>
</body></html>"""

UI_ENV = ("AGNES_RC_UI_HSCROLL_TOLERANCE_PX", "AGNES_RC_UI_HSCROLL_OFFENDERS")


def _record(
    tag: str, width: float, right: float, *, id: str = "", classes: tuple[str, ...] = (), text: str = ""
) -> dict:
    return {"tag": tag, "id": id, "classes": list(classes), "text": text, "right": right, "width": width}


TABLE = _record("table", 900.4, 933.2, classes=("data-table", "lib-table"), text="Name Rows Updated")
ROW = _record("tr", 900.0, 933.0, classes=("lib-row",), text="orders 12 today")
CELL = _record("td", 120.0, 933.0, text="today")
BADGE = _record("span", 40.0, 387.0, id="ver", classes=("badge",))


@pytest.fixture
def config(monkeypatch: pytest.MonkeyPatch):
    def load(**env: str) -> _config.RemoteConfig:
        monkeypatch.setattr(_config, "_CONFIG", None)
        for name in UI_ENV:
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return _config.get_config()

    return load


def test_widest_offenders_are_ranked_by_width_then_right_edge() -> None:
    assert widest_offenders([CELL, BADGE, ROW, TABLE], 3) == [TABLE, ROW, CELL]
    assert widest_offenders([CELL, BADGE], 3) == [CELL, BADGE]
    assert widest_offenders([], 3) == []


def test_an_offender_is_described_by_selector_text_and_geometry() -> None:
    assert describe_offender(TABLE) == "table.data-table.lib-table 'Name Rows Updated' right=933 width=900"
    assert describe_offender(BADGE) == "span#ver.badge right=387 width=40"


def test_the_message_names_the_configured_number_of_widest_offenders() -> None:
    audit = PageAudit(hscroll=12, hscroll_offenders=[CELL, BADGE, ROW, TABLE])
    message = hscroll_message(audit, 2)
    assert message == (
        "UI: the page scrolls 12px sideways; widest offenders: "
        "table.data-table.lib-table 'Name Rows Updated' right=933 width=900; "
        "tr.lib-row 'orders 12 today' right=933 width=900"
    )


def test_the_message_says_when_no_element_was_found_or_collection_failed() -> None:
    assert hscroll_message(PageAudit(hscroll=5), 3) == (
        "UI: the page scrolls 5px sideways; no element extends past the viewport's right edge"
    )
    failed = PageAudit(hscroll=5, hscroll_offenders_error="Error: page closed")
    assert (
        hscroll_message(failed, 3) == "UI: the page scrolls 5px sideways; offenders not collected: Error: page closed"
    )


def test_ui_hscroll_config_has_defaults_and_env_overrides(config) -> None:
    defaults = config()
    assert defaults.ui_hscroll_tolerance_px == _config.NUMERIC_DEFAULTS["AGNES_RC_UI_HSCROLL_TOLERANCE_PX"]
    assert defaults.ui_hscroll_offenders == _config.NUMERIC_DEFAULTS["AGNES_RC_UI_HSCROLL_OFFENDERS"]
    tuned = config(AGNES_RC_UI_HSCROLL_TOLERANCE_PX="4", AGNES_RC_UI_HSCROLL_OFFENDERS="5")
    assert (tuned.ui_hscroll_tolerance_px, tuned.ui_hscroll_offenders) == (4, 5)
    with pytest.raises(ValueError, match="AGNES_RC_UI_HSCROLL_OFFENDERS must be a whole number"):
        config(AGNES_RC_UI_HSCROLL_OFFENDERS="1.5")


def _no_browser(reason: str) -> None:
    if os.environ.get("AGNES_REQUIRE_BROWSER"):
        pytest.fail(f"{reason} (AGNES_REQUIRE_BROWSER is set)")
    pytest.skip(reason)


@pytest.fixture(scope="module")
def chromium():
    if not PLAYWRIGHT_AVAILABLE:
        _no_browser("playwright not installed")
    pw = sync_playwright().start()
    try:
        launched = pw.chromium.launch(executable_path=os.environ.get("AGNES_E2E_UI_CHROMIUM") or None)
    except PlaywrightError as exc:
        pw.stop()
        _no_browser(f"chromium not available: {exc}")
    yield launched
    launched.close()
    pw.stop()


def test_the_browser_probe_reports_unclipped_offenders_and_descendants_reaching_further(chromium) -> None:
    context = chromium.new_context(viewport=TABLET)
    try:
        page = context.new_page()
        page.set_content(OVERFLOWING_PAGE)
        records = page.evaluate(HSCROLL_OFFENDERS_JS, {"textLimit": OFFENDER_TEXT_LIMIT})
    finally:
        context.close()
    assert [(r["tag"], r["id"], r["classes"], r["text"]) for r in records] == [
        ("table", "lib", ["data-table", "lib-table"], "Name Rows"),
        ("section", "", ["outer"], "nested"),
        ("article", "", ["host"], "far"),
        ("span", "", ["far"], "far"),
    ]
    geometry = [(round(r["right"]), round(r["width"])) for r in records]
    assert geometry == [(949, 933), (916, 900), (836, 820), (1116, 1100)]
