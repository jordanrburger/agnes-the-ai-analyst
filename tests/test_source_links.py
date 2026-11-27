"""Who last changed a source file follows the revision it belongs to."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from connectors.sharepoint.source_link import item_modified_by
from src.source_links import safe_source_person, sync_source_url

OCT = datetime(2026, 10, 6, 14, 30, tzinfo=UTC)
NOV = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


class _Sources:
    def __init__(self, **row: Any) -> None:
        self.row: dict[str, Any] = {"source_url": None, "source_modified_at": None, "source_modified_by": None, **row}

    def get(self, _file_id: str) -> dict[str, Any]:
        return dict(self.row)

    def set_source_url(self, _file_id: str, url: str | None) -> None:
        self.row["source_url"] = url

    def set_source_modified_at(self, _file_id: str, at: datetime | None) -> None:
        self.row["source_modified_at"] = at

    def set_source_modified_by(self, _file_id: str, by: str | None, *, revision: datetime) -> None:
        stored = self.row["source_modified_at"]
        if stored is None or stored <= revision:
            self.row["source_modified_by"] = by


def _sync(sources: _Sources, at: datetime | None, by: str | None) -> bool:
    return sync_source_url(sources, corpus_file_id="f1", source_url=None, modified_at=at, modified_by=by)


def test_the_author_is_backfilled_for_the_revision_already_stored():
    sources = _Sources(source_modified_at=OCT)
    assert _sync(sources, OCT, "Anna Fields")
    assert sources.row["source_modified_by"] == "Anna Fields"
    assert not _sync(sources, OCT, "Anna Fields")


def test_a_newer_revision_replaces_the_previous_editor_even_with_no_name():
    sources = _Sources(source_modified_at=OCT, source_modified_by="Anna Fields")
    assert _sync(sources, NOV, None)
    assert sources.row == {"source_url": None, "source_modified_at": NOV, "source_modified_by": None}


def test_an_older_revision_never_overwrites_the_author():
    sources = _Sources(source_modified_at=NOV, source_modified_by="Petr Novák")
    assert not _sync(sources, OCT, "Anna Fields")
    assert sources.row["source_modified_by"] == "Petr Novák"


def test_an_undated_sync_leaves_the_author_alone():
    sources = _Sources(source_modified_at=OCT, source_modified_by="Anna Fields")
    assert not _sync(sources, None, None)
    assert sources.row["source_modified_by"] == "Anna Fields"


def test_item_modified_by_reads_the_graph_user_and_respects_anonymization():
    item = {"lastModifiedBy": {"user": {"displayName": " Anna\n Fields "}}}
    assert item_modified_by(item, anonymize=False) == "Anna Fields"
    assert item_modified_by(item, anonymize=True) is None
    assert item_modified_by({"lastModifiedBy": {"application": {"displayName": "Flow"}}}, anonymize=False) is None
    assert item_modified_by({}, anonymize=False) is None


def test_a_system_account_is_not_stored_as_the_person_who_changed_the_file():
    for name in ("SharePoint App", "System Account", "system account"):
        assert item_modified_by({"lastModifiedBy": {"user": {"displayName": name}}}, anonymize=False) is None


def test_safe_source_person_drops_control_and_direction_characters():
    assert safe_source_person("Anna\x00 Fields\u202e") == "Anna Fields"


def test_safe_source_person_rejects_blank_and_caps_length():
    assert safe_source_person("   ") is None
    assert safe_source_person(42) is None
    assert safe_source_person("x" * 500) == "x" * 200
