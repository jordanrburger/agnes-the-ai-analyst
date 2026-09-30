from connectors.sharepoint import drive_paths


def test_item_request_is_one_shape_for_every_transport():
    assert drive_paths.item_rel_path_endpoint("b!d1", "I1") == "/drives/b!d1/items/I1"
    assert drive_paths.ITEM_REL_PATH_SELECT == "id,name,parentReference"


def test_item_body_derives_the_drive_relative_path():
    body = {"id": "I1", "name": "Client", "parentReference": {"path": "/drives/b!d1/root:/Team"}}

    assert drive_paths.item_rel_path_from_body(body) == "Team/Client"


def test_item_body_at_the_drive_root_is_just_the_name():
    body = {"id": "I1", "name": "Client", "parentReference": {"path": "/drives/b!d1/root:"}}

    assert drive_paths.item_rel_path_from_body(body) == "Client"


def test_item_body_without_a_parent_reference_is_the_name():
    assert drive_paths.item_rel_path_from_body({"name": "Client"}) == "Client"
