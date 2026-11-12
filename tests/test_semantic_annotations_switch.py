from app.switches import get_switch


def test_the_switch_is_declared_off_live_and_editable():
    switch = get_switch("semantic_annotations")
    assert switch.config_keys == ("semantic_layer", "annotations_enabled")
    assert switch.default is False
    assert switch.effect == "live"
    assert switch.editable is True
    assert switch.env_var == ""


def test_the_semantic_layer_section_is_classified_and_declared():
    from app.api import admin

    assert admin._SECTION_BASELINE_EFFECT["semantic_layer"] == "live"
    assert admin._KNOWN_FIELDS["semantic_layer"]["annotations_enabled"]["kind"] == "bool"
