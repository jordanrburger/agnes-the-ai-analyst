import pytest

from src.group_refs import AmbiguousGroup, match_group

GROUPS = [
    {"id": "g-local", "name": "Finance", "key": "Finance"},
    {"id": "g-okta", "name": "Finance", "key": "okta:00g1"},
    {"id": "g-sales", "name": "Sales", "key": "okta:00g2"},
]


def test_a_name_two_groups_show_is_refused_even_when_one_stores_it_as_its_key():
    with pytest.raises(AmbiguousGroup) as refused:
        match_group("Finance", GROUPS)
    assert {g["id"] for g in refused.value.matches} == {"g-local", "g-okta"}
    assert "okta:00g1" in str(refused.value)


def test_a_stored_key_an_id_and_a_unique_shown_name_each_pick_their_group():
    assert match_group("okta:00g1", GROUPS) == "g-okta"
    assert match_group("g-local", GROUPS) == "g-local"
    assert match_group(" sales ", GROUPS) == "g-sales"
    assert match_group("Marketing", GROUPS) is None
