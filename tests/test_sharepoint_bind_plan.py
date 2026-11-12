from __future__ import annotations

from connectors.sharepoint.access.bind_plan import plan_bindings
from connectors.sharepoint.access.enumerate import DriveInventory
from src.sharepoint_access.store_types import FileBinding


def test_files_bind_to_their_nearest_acl_root_and_roots_nest():
    inventory = DriveInventory(
        drive_id="d",
        root_id="root",
        parents={
            "root": None,
            "inherit": "root",
            "unique": "root",
            "deep": "unique",
            "f_inherit": "inherit",
            "f_unique_file": "inherit",
            "f_deep": "deep",
            "f_orphan": "missing-folder",
        },
        files_seen={"f_inherit", "f_unique_file", "f_deep", "f_orphan"},
    )
    plan = plan_bindings(
        inventory,
        {"root", "unique", "f_unique_file"},
        {"f_inherit": ["c1"], "f_unique_file": ["c2", "c2_copy"], "f_deep": ["c3"], "f_orphan": ["c4"]},
    )
    assert plan.parent_root == {"root": None, "unique": "root", "f_unique_file": "root"}
    assert set(plan.bindings) == {
        FileBinding("c1", "f_inherit", "root", "inherit"),
        FileBinding("c2", "f_unique_file", "f_unique_file", "inherit"),
        FileBinding("c2_copy", "f_unique_file", "f_unique_file", "inherit"),
        FileBinding("c3", "f_deep", "unique", "deep"),
    }
    assert plan.unresolved_items == ("f_orphan",)
