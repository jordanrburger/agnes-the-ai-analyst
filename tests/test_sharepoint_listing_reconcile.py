from __future__ import annotations

from connectors.sharepoint.listing_reconcile import (
    FeedingScope,
    Ownership,
    feeding_scope,
    resolve_ownership,
    stable_ids_to_remove,
)

DRIVE = "b!drive1"


def _ownership(**overrides):
    params = {
        "drive_id": DRIVE,
        "root_path": "",
        "is_folder_target": False,
        "own_excluded_prefixes": (),
        "other_feeds": (),
    }
    params.update(overrides)
    return resolve_ownership(**params)


def test_a_drive_target_owns_every_path():
    ownership = _ownership()
    assert ownership.owns("a.docx")
    assert ownership.owns("Deep/er/a.docx")


def test_a_folder_target_owns_only_its_prefix_by_whole_segments():
    ownership = _ownership(root_path="Projects/Aurora", is_folder_target=True)
    assert ownership.owns("Projects/Aurora/a.docx")
    assert not ownership.owns("Projects/Aurora2/a.docx")
    assert not ownership.owns("Projects/a.docx")


def test_a_folder_target_without_a_known_root_owns_nothing_to_decide_on():
    assert _ownership(root_path="", is_folder_target=True) is None


def test_a_drive_target_gives_up_the_roots_of_other_scopes_on_the_same_drive():
    ownership = _ownership(other_feeds=[FeedingScope(drive_id=DRIVE, root_path="HR")])
    assert ownership.owns("Finance/a.docx")
    assert not ownership.owns("HR/a.docx")
    assert not ownership.owns("HR/Deep/a.docx")


def test_a_remainder_shard_gives_up_its_sibling_shard_roots():
    ownership = _ownership(own_excluded_prefixes=("Finance", "HR"))
    assert ownership.owns("loose.docx")
    assert not ownership.owns("Finance/a.docx")


def test_another_drive_feeding_the_same_collection_makes_ownership_ambiguous():
    assert _ownership(other_feeds=[FeedingScope(drive_id="b!drive2", root_path="")]) is None


def test_a_site_scope_feeding_the_same_collection_makes_ownership_ambiguous():
    assert _ownership(other_feeds=[FeedingScope(drive_id=None, root_path="")]) is None


def test_a_whole_drive_scope_on_the_same_drive_makes_ownership_ambiguous():
    assert _ownership(other_feeds=[FeedingScope(drive_id=DRIVE, root_path="")]) is None


def test_unseen_owned_documents_are_removed():
    owned = [("graph:a", "x/a.docx"), ("graph:b", "x/b.docx")]
    assert stable_ids_to_remove(owned_documents=owned, seen_item_ids={"a"}, ownership=Ownership("", ())) == ["graph:b"]


def test_documents_outside_ownership_are_kept():
    owned = [("graph:a", "HR/a.docx"), ("graph:b", "Finance/b.docx")]
    ownership = Ownership("", ("HR",))
    assert stable_ids_to_remove(owned_documents=owned, seen_item_ids={"zzz"}, ownership=ownership) == ["graph:b"]


def test_documents_without_a_graph_stable_id_are_kept():
    owned = [("upload:1", "x/a.docx")]
    assert stable_ids_to_remove(owned_documents=owned, seen_item_ids={"zzz"}, ownership=Ownership("", ())) == []


def test_an_empty_listing_makes_every_owned_document_a_candidate():
    owned = [("graph:a", "x/a.docx")]
    assert stable_ids_to_remove(owned_documents=owned, seen_item_ids=set(), ownership=Ownership("", ())) == ["graph:a"]


def test_a_drive_scope_feeds_its_whole_drive():
    assert feeding_scope({"source_scope_id": DRIVE}) == FeedingScope(drive_id=DRIVE, root_path="")


def test_a_folder_scope_feeds_its_stored_root():
    scope = {"source_scope_id": "01HR", "drive_id": DRIVE, "rel_root": "HR"}
    assert feeding_scope(scope) == FeedingScope(drive_id=DRIVE, root_path="HR")


def test_a_folder_scope_without_a_stored_root_makes_ownership_ambiguous():
    feed = feeding_scope({"source_scope_id": "01HR", "drive_id": DRIVE})
    assert feed == FeedingScope(drive_id=DRIVE, root_path=None)
    assert _ownership(other_feeds=[feed]) is None


def test_a_folder_scope_without_a_drive_id_makes_ownership_ambiguous():
    assert _ownership(other_feeds=[feeding_scope({"source_scope_id": "01HR", "rel_root": "HR"})]) is None


def test_a_site_scope_feeds_unknown_drives():
    assert feeding_scope({"source_scope_id": "host,site,web"}) == FeedingScope(drive_id=None, root_path=None)
