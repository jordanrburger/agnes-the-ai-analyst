from __future__ import annotations

import pytest

from app import documentation
from tests.helpers.bigquery_mode import set_bigquery_connection_mode

SLUG = "connect-bigquery-account"


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize("on", [True, False])
def test_the_bigquery_passthrough_gate_reads_the_mode_on_every_call(data_dir, on):
    set_bigquery_connection_mode("passthrough" if on else "service")

    assert documentation.FEATURE_GATES["bigquery_passthrough"]() is on
    set_bigquery_connection_mode("service" if on else "passthrough")
    assert documentation.FEATURE_GATES["bigquery_passthrough"]() is (not on)


def test_the_gate_opens_for_a_single_passthrough_table(data_dir):
    set_bigquery_connection_mode("service")
    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)

    assert documentation.FEATURE_GATES["bigquery_passthrough"]() is True


def test_the_connect_page_follows_the_mode_live(data_dir):
    set_bigquery_connection_mode("service")

    assert documentation.get_page(SLUG) is None
    assert SLUG not in [p.slug for p in documentation.visible_pages()]

    set_bigquery_connection_mode("passthrough")

    page = documentation.get_page(SLUG)
    assert page is not None
    assert page.requires == "bigquery_passthrough"
    assert SLUG in [p.slug for p in documentation.visible_pages()]


def test_connect_your_tools_links_the_bigquery_page():
    page = next(p for p in documentation.all_pages() if p.slug == "connect-your-tools")
    assert f"(/documentation/{SLUG})" in page.body
