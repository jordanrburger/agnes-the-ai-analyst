import pytest

from connectors.sharepoint import drive_paths


def test_item_request_is_one_shape_for_every_transport():
    assert drive_paths.item_rel_path_endpoint("b!d1", "I1") == "/drives/b!d1/items/I1"
    assert drive_paths.ITEM_REL_PATH_SELECT == "id,name,parentReference,root"


def test_item_body_derives_the_drive_relative_path():
    body = {"id": "I1", "name": "Client", "parentReference": {"path": "/drives/b!d1/root:/Team"}}

    assert drive_paths.item_rel_path_from_body(body) == "Team/Client"


def test_item_body_at_the_drive_root_is_just_the_name():
    body = {"id": "I1", "name": "Client", "parentReference": {"path": "/drives/b!d1/root:"}}

    assert drive_paths.item_rel_path_from_body(body) == "Client"


def test_item_body_without_a_parent_path_fails_closed():
    for body in (
        {"id": "I1", "name": "Client"},
        {"id": "I1", "name": "Client", "parentReference": {}},
        {"id": "I1", "name": "Client", "parentReference": {"driveId": "b!d1"}},
    ):
        with pytest.raises(drive_paths.ItemPathUnavailable):
            drive_paths.item_rel_path_from_body(body)


def test_the_drive_root_item_is_not_a_folder_scope_target():
    body = {"id": "R", "name": "root", "root": {}, "parentReference": {"path": "/drives/b!d1/root:"}}

    with pytest.raises(drive_paths.ItemPathUnavailable):
        drive_paths.item_rel_path_from_body(body)
