from __future__ import annotations

import pytest

from tests.remote import _config
from tests.remote._ui import PageAudit, describe_offender, hscroll_message, widest_offenders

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
