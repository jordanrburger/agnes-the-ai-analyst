from __future__ import annotations

import json

from src.facts.match_keys import (
    IDENT,
    INITIAL_FORM,
    INITIAL_INDEX,
    NAME,
    PERSON,
    identity_from_mapping,
    identity_from_models,
    match_keys,
)

IDENTITY = identity_from_mapping(
    {"product": {"sku": True}, "supplier": {"former_name": "alias"}, "person": {"name": "person_name"}}
)


def _values(natural_key: str, attrs: dict | None = None, kind: str = NAME) -> set[str]:
    type_ = natural_key.split(":")[0]
    return {k.value for k in match_keys(natural_key, type_, attrs, IDENTITY.get(type_)) if k.kind == kind}


def test_names_that_differ_only_in_legal_form_or_type_word_share_a_key():
    assert _values("supplier:rowanby-alloys-ltd") == _values("supplier:rowanby-alloys-limited")
    assert _values("supplier:vetchley-mills-gmbh") == _values("supplier:vetchley-mills-gesellschaft")
    assert _values("store:lindenhurst-orchard") == _values("store:lindenhurst-orchard-store")


def test_different_entities_that_share_words_stay_apart():
    assert not _values("client:acme-east") & _values("client:acme-west")
    assert not _values("material:carbon-composite-70d") & _values("material:carbon-composite-140d")
    assert not _values("material:carbon-composite", {"name": "Carbon Composite", "variant": "70D"}) & _values(
        "material:carbon-composite-140d"
    )


def test_identifier_and_qualifier_and_stated_alias_keys():
    assert _values("product:omtp-6952106", kind=IDENT) & _values(
        "product:orchard-pack", {"sku": "OMTP-6952106"}, kind=IDENT
    )
    assert _values("material:70d-carbon-composite", {"variant": "70D"}) & _values("material:carbon-composite-70d")
    assert _values("supplier:ashgrove-leatherworks-co", {"former_name": "Ashgrove Leatherworks Partners"}) & _values(
        "supplier:ashgrove-leatherworks-partners"
    )
    assert not _values("customer:acme-ltd", {"customer_id": "c-1"}, kind=IDENT)


def test_person_names_reorder_and_index_initials():
    assert _values("person:nakamura-quinn", {"name": "Nakamura, Quinn"}, kind=PERSON) == {"quinn-nakamura"}
    assert _values("person:quinn-nakamura", {"name": "Quinn Nakamura"}, kind=INITIAL_INDEX) == {"q-nakamura"}
    assert _values("person:q-nakamura", {"name": "Q. Nakamura"}, kind=INITIAL_FORM) == {"q-nakamura"}


def test_identity_flags_are_read_from_the_stored_ontology():
    field = {
        "name": "sku",
        "custom_extensions": [{"vendor_name": "AGNES", "data": json.dumps({"identity": "identifier"})}],
    }
    model = {"datasets": [{"name": "product", "source": "ontology_node_type:product", "fields": [field]}]}
    assert identity_from_models([{"model": model}])["product"].identifiers == frozenset({"sku"})
