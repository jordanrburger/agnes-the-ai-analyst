from __future__ import annotations

import pytest

from app.api.server_config_layout import FIELDS, setting_label, setting_path
from app.services import admin_queue_notify
from app.services import sharepoint_crawl_watch as watch


def _crawl_watch_copy() -> list[str]:
    cases = [("", "", None), ("whenever", "whenever", None), ("every 1h", "nonsense", "SCHEDULER_EXTRACTION_SCHEDULE")]
    return [watch.schedule_problem(*case) or "" for case in cases] + [watch.SCHEDULE_LABEL]


def _queue_copy() -> list[str]:
    nouns = [word for pair in admin_queue_notify._QUEUE_NOUNS.values() for word in pair]
    titles = [queue.title(count) for queue in admin_queue_notify.ROLLED_UP_QUEUES.values() for count in (1, 2)]
    return nouns + titles


@pytest.mark.parametrize("text", _crawl_watch_copy() + _queue_copy())
def test_no_admin_notifier_text_contains_a_dotted_config_key(text: str) -> None:
    assert text
    assert [key for key in FIELDS if key in text] == []


def test_the_crawl_schedule_deep_link_lands_on_the_anchor_the_settings_page_draws() -> None:
    assert setting_label("extraction.schedule").lower() in (watch.schedule_problem("", "", None) or "")
    assert setting_path("extraction.schedule") == "/admin/server-config/knowledge#setting-extraction-schedule"
    assert watch.SCHEDULE_URL == setting_path("extraction.schedule")
