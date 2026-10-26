from __future__ import annotations

import pytest

from connectors.sharepoint.access.acl_delta import effects_from, page_state, plan_acl_page
from connectors.sharepoint.access.drive_sync import next_round, renews_synced_at
from src.sharepoint_access.store_types import AclSetRead, FileMove, Principal

FOLDERS = {"root": None, "a": "root", "b": "a", "c": "root"}
ROOTS = {"root", "b"}


def folder(item_id, parent, **extra):
    return {"id": item_id, "folder": {}, "parentReference": {"id": parent}, **extra}


def file(item_id, parent, **extra):
    return {"id": item_id, "file": {}, "parentReference": {"id": parent}, **extra}


CASES = {
    "shared_row_is_read": ([file("f1", "a", shared={})], {"permission_reads": ("f1",)}),
    "lost_root": ([folder("b", "a")], {"lost_roots": ("b",)}),
    "moved_folder": (
        [folder("a", "c")],
        {"moved_folders": ("a",), "folder_upserts": [("a", "c")]},
    ),
    "resent_unmoved_ancestor": ([folder("a", "root"), folder("c", "root")], {"moved_folders": ()}),
    "moved_file": ([file("f1", "c")], {"files": [("f1", "c")]}),
    "deleted_root": (
        [{"id": "b", "deleted": {}}],
        {"deleted_roots": ("b",), "folder_deletes": ("b",)},
    ),
    "new_folder": ([folder("n", "a")], {"new_folders": ("n",), "moved_folders": ()}),
}


@pytest.mark.parametrize("name", CASES)
def test_plan_acl_page(name):
    rows, expected = CASES[name]
    plan = plan_acl_page(rows, ROOTS, FOLDERS)
    for field, want in expected.items():
        got = getattr(plan, field)
        if field in ("folder_upserts", "files"):
            got = [(x.item_id, x.parent_item_id) for x in got]
        assert got == want, field


def test_effects_turn_reads_into_sets_and_removed_roots():
    rows = [folder("n", "a", shared={}), folder("b", "a", shared={}), folder("a", "c")]
    plan = plan_acl_page(rows, ROOTS, FOLDERS)
    reads = {"n": AclSetRead("n", None, frozenset({Principal("entra_user", "u")}))}
    state = page_state(plan, reads, ROOTS, FOLDERS)
    effects = effects_from(plan, reads, state, {})
    assert state.removed_roots == ("b",)
    assert [(s.root_item_id, s.parent_root_item_id) for s in effects.sets] == [("n", "root")]
    assert effects.subtree_rebinds == ("a", "n")
    assert effects.file_moves == ()
    moved = effects_from(plan_acl_page([file("f1", "c")], ROOTS, FOLDERS), {}, state, {"f1": "root"})
    assert moved.file_moves == (FileMove("f1", "c", "root"),)


def test_drive_sync_predicates():
    assert next_round(3, 3) is None and next_round(2, 3) is None and next_round(4, 3) == 4
    assert renews_synced_at(True, False, 0)
    assert not renews_synced_at(False, False, 0)
    assert not renews_synced_at(True, True, 0)
    assert not renews_synced_at(True, False, 1)


def test_a_page_whose_drive_root_lacks_shared_is_refused():
    from connectors.sharepoint.access.enumerate import EnumerationInvalid

    with pytest.raises(EnumerationInvalid):
        plan_acl_page([{"id": "root", "root": {}, "folder": {}}, folder("b", "a")], ROOTS, FOLDERS)
