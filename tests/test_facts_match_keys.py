from __future__ import annotations

import json

import pytest

from src.facts.match_keys import (
    IDENT,
    INITIAL_FORM,
    INITIAL_INDEX,
    NAME,
    PERSON,
    WORDS,
    identity_from_mapping,
    identity_from_models,
    match_keys,
    tokens,
)
from src.repositories.graph_resolution_pg import _merge_components

IDENTITY = identity_from_mapping(
    {"product": {"sku": True}, "supplier": {"former_name": "alias"}, "person": {"name": "person_name"}}
)


def _values(natural_key: str, attrs: dict | None = None, kind: str = NAME, word_order: bool = False) -> set[str]:
    type_ = natural_key.split(":")[0]
    keys = match_keys(natural_key, type_, attrs, IDENTITY.get(type_), word_order=word_order)
    return {k.value for k in keys if k.kind == kind}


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


def test_products_with_different_skus_never_share_a_node():
    assert not _values("product:sku-strs-5562332", {"sku": "STRS-5562332"}) & _values(
        "product:sku-tcrs-8060040", {"sku": "TCRS-8060040"}
    )
    first = _values("product:tarnside-rain-shell-rs-100", {"sku": "RS-100"})
    second = _values("product:tarnside-rain-shell-rs-200", {"sku": "RS-200"})
    assert first & second & _values("product:tarnside-rain-shell")
    held = {
        "a": {"sku": frozenset({"rs-100"})},
        "b": {"sku": frozenset({"rs-200"})},
        "a2": {"sku": frozenset({"rs-100"})},
    }
    components = _merge_components(["bare", "a", "b", "a2"], set(), {}, True, held)
    assert sorted(map(sorted, components)) == [["a", "a2"], ["b"], ["bare"]]


def test_names_whose_words_turn_around_share_a_word_order_key_and_other_orders_do_not():
    rotated = _values("material:grade-b-ripstop-polyester", kind=WORDS, word_order=True)
    assert rotated and rotated == _values("material:ripstop-polyester-grade-b", kind=WORDS, word_order=True)
    assert not rotated & _values("material:ripstop-grade-b-polyester", kind=WORDS, word_order=True)
    assert not _values("supplier:pacific-union", kind=WORDS, word_order=True)
    assert not _values("person:ellis-morgan-hale", {"name": "Ellis Morgan Hale"}, kind=WORDS, word_order=True)
    assert not _values("material:grade-b-ripstop-polyester", kind=WORDS)
    assert not _values("material:grade-b-ripstop-polyester") & _values("material:ripstop-polyester-grade-b")
    store = _values("store:west-orchard-garden-store", kind=WORDS, word_order=True)
    assert store & _values("store:garden-store-west-orchard", kind=WORDS, word_order=True)
    assert not _values("product:zx-1234-xl", kind=WORDS, word_order=True)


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


def test_middle_names_and_holding_companies_never_share_an_automatic_key():
    assert not _values("person:john-a-smith", {"name": "John A Smith"}, kind=PERSON) & _values(
        "person:john-b-smith", {"name": "John B Smith"}, kind=PERSON
    )
    assert _values("person:smith-john-a", {"name": "Smith, John A"}, kind=PERSON) == {"john-a-smith"}
    assert not _values("person:j-a-smith", {"name": "J. A. Smith"}, kind=INITIAL_FORM) & _values(
        "person:john-b-smith", {"name": "John B Smith"}, kind=INITIAL_INDEX
    )
    assert _values("person:j-b-smith", {"name": "J. B. Smith"}, kind=INITIAL_FORM) == _values(
        "person:john-b-smith", {"name": "John B Smith"}, kind=INITIAL_INDEX
    )
    assert not _values("client:acme-group") & _values("client:acme")
    assert not _values("client:acme-holdings") & _values("client:acme")


def test_an_identity_override_keeps_the_types_other_roles():
    from scripts.facts_resolution_plan import merge_overrides

    merged = merge_overrides(IDENTITY, ["product.sku=true", "supplier.former_name=true"])
    assert merged["product"].identifiers == frozenset({"sku"})
    assert merged["supplier"].identifiers == frozenset({"former_name"})
    assert merged["supplier"].aliases == frozenset()
    assert merged["person"].person_names == frozenset({"name"})


def test_suggestions_pick_the_role_that_closes_splits():
    from src.facts.merge_plan import identity_suggestions

    nodes: dict[str, dict] = {}
    for i, name in enumerate(
        ["alpine-harness", "ridge-tent", "summit-pack", "delta-stove", "fjord-shell", "tarn-boot"]
    ):
        sku = f"AB-{5126001 + i}"
        nodes[f"product:{name}"] = {"sku": sku, "category": "gear"}
        nodes[f"product:{sku.lower()}"] = {"sku": sku, "category": "gear"}
    nodes["product:alpine-harness"]["category"] = "climbing"
    for given, last in [("asha", "abara"), ("bruno", "costa"), ("chen", "dalby"), ("dara", "evans"), ("emil", "frost")]:
        nodes[f"person:{given}-{last}"] = {"name": f"{given.title()} {last.title()}"}
        nodes[f"person:{last}-{given}"] = {"name": f"{last.title()}, {given.title()}"}
    nodes["person:greta-hale"] = {"name": "Greta Hale"}
    nodes["person:g-hale"] = {"name": "G. Hale"}
    nodes["person:emil-frost"]["employee_id"] = "E-1"
    nodes["person:frost-emil"]["employee_id"] = "E-2"
    for old, new in [
        ("northgate", "hallam"),
        ("orwell", "ibbet"),
        ("pellow", "jarrow"),
        ("quarry", "kestle"),
        ("rook", "lumb"),
    ]:
        nodes[f"supplier:{old}-textiles-ltd"] = {}
        nodes[f"supplier:{new}-weaving"] = {"former_name": f"{old.title()} Textiles"}
    for i, name in enumerate(["alder-review", "birch-trial", "cedar-refresh", "dune-study", "elm-audit"]):
        code = f"P-010{i}"
        nodes[f"project:{name}"] = {"project_code": code}
        nodes[f"project:{name}-{code.lower()}"] = {"project_code": code}
    facts = {f"f{i}": nk for i, nk in enumerate(sorted(nodes))}

    found = identity_suggestions(
        {f: [nk] for f, nk in facts.items()},
        {f: nodes[nk] for f, nk in facts.items()},
        {f: nk.split(":")[0] for f, nk in facts.items()},
        identity_from_mapping({"person": {"employee_id": True}}),
    )

    assert [(s["type"], s["attr"], s["role"], s["joins"]) for s in found] == [
        ("person", "name", "person_name", 5),
        ("product", "sku", "identifier", 6),
        ("project", "project_code", "identifier", 5),
        ("supplier", "former_name", "alias", 5),
    ]
    assert found[1]["examples"][0] == ["product:ab-5126001", "product:alpine-harness"]
    assert [s["conflicts"] for s in found] == [1, 0, 0, 0]
    assert found[0]["initial_only_joins"] == 1
    assert found[0]["conflict_examples"] == [
        {"attr": "employee_id", "pair": ["person:emil-frost", "person:frost-emil"]}
    ]


def test_person_shape_accepts_names_in_any_script():
    from src.facts.merge_plan import _person_shaped

    for name in [
        "Petr Šimeček",
        "Jean-Luc Picard",
        "Siobhan O'Brien",
        "Gabriel García Márquez",
        "Иван Петров",
        "王 小明",
        "Nakamura, Quinn",
        "A. Fontaine",
        "Dara O’Neill",
        "asha-abara",
    ]:
        assert _person_shaped(name), name
    for name in ["AACH-5126001", "Project P-0622", "Alpine", "Grade A Merino Blend Extra Soft", "-x Smith"]:
        assert not _person_shaped(name), name


def _suggest(nodes: dict[str, dict]) -> list[tuple[str, str, int, int | None]]:
    from src.facts.merge_plan import identity_suggestions

    facts = {f"f{i}": nk for i, nk in enumerate(sorted(nodes))}
    found = identity_suggestions(
        {f: [nk] for f, nk in facts.items()},
        {f: nodes[nk] for f, nk in facts.items()},
        {f: nk.split(":")[0] for f, nk in facts.items()},
        {},
    )
    return [(s["attr"], s["role"], s["joins"], s.get("initial_only_joins")) for s in found]


def test_a_suggestion_unlocked_by_another_follows_it_and_counts_initials_from_the_rules():
    people = [("william", "will", "brown"), ("robert", "rob", "smith"), ("james", "jim", "white")]
    people += [("michael", "mike", "green"), ("david", "dave", "black")]
    nodes: dict[str, dict] = {}
    for full, nick, last in people:
        nodes[f"person:{full}-{last}"] = {"name": f"{full.title()} {last.title()}"}
        nodes[f"person:{nick}-{last}"] = {"name": f"{nick.title()} {last.title()}", "former_name": f"{full} {last}"}
        nodes[f"person:{full[0]}-{last}"] = {"name": f"{full[0].upper()}. {last.title()}"}
    nodes["person:quinn-nakamura"] = {"name": "Quinn Nakamura"}
    nodes["person:nakamura-quinn"] = {"name": "Nakamura, Quinn"}
    assert _suggest(nodes) == [("former_name", "identifier", 5, None), ("name", "person_name", 6, 5)]

    coded = {}
    for i, (full, _, last) in enumerate(people):
        coded[f"person:employee-{i}-0"] = {"name": f"{full.title()} {last.title()}"}
        coded[f"person:employee-{i}-1"] = {"name": f"{full[0].upper()}. {last.title()}"}
    assert _suggest(coded) == [("name", "person_name", 5, 5)]
    rows = [
        ("william-smith", "William Smith", "William Smith"),
        ("w-smith", "W. Smith", "W. Smith"),
        ("walter-smith", "Walter Smith", "Walter Jones"),
        ("quinn-nakamura", "Quinn Nakamura", "Quinn Oda"),
        ("nakamura-quinn", "Nakamura, Quinn", "Quinn Nakamura"),
        ("lynne-rose", "Lynne Rose", "Lynne Blake"),
        ("rose-lynne", "Rose, Lynne", "Lynne Rose"),
    ]
    from src.facts.merge_plan import identity_suggestions

    found = identity_suggestions(
        {nk: [f"person:{nk}"] for nk, _, _ in rows},
        {nk: {"name": name, "legal_name": legal} for nk, name, legal in rows},
        {nk: "person" for nk, _, _ in rows},
        identity_from_mapping({"person": {"legal_name": "person_name"}}),
    )
    assert [(s["attr"], s["initial_only_joins"]) for s in found] == [("name", 0)]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Petr Šimeček", ["petr", "simecek"]),
        ("Gabriel García Márquez", ["gabriel", "garcia", "marquez"]),
        ("Zürich GmbH", ["zurich", "gmbh"]),
        ("Łukasz Østergaard", ["lukasz", "ostergaard"]),
        ("Иван Петров", ["иван", "петров"]),
        ("Андрей", ["андрей"]),
        ("Ελένη Παπαδοπούλου", ["ελενη", "παπαδοπουλου"]),
        ("王 小明", ["王", "小明"]),
        ("王小明", ["王小明"]),
        ("สวัสดี ครับ", ["สวัสดี", "ครับ"]),
        ("O'Brien", ["o", "brien"]),
        ("Jean-Luc Picard", ["jean", "luc", "picard"]),
        ("AACH-5126001", ["aach", "5126001"]),
    ],
)
def test_names_in_any_script_keep_their_letters_and_fold_accents_only_where_it_is_safe(name, expected):
    assert tokens(name) == expected


def test_an_accented_and_a_plain_spelling_share_a_key_and_distinct_names_no_longer_collide():
    assert _values("person:dvořák-petr") == _values("person:dvorak-petr")
    assert _values("supplier:müller-gmbh").isdisjoint(_values("supplier:möller-gmbh"))
    assert _values("person:иван-петров")
    assert _values("person:иван-петров").isdisjoint(_values("person:пётр-иванов"))


def test_a_dense_script_name_needs_two_characters_for_a_key_where_latin_needs_three():
    assert _values("supplier:王小")
    assert not _values("supplier:王")
    assert not _values("supplier:ab")
    assert _values("supplier:abc")


def test_identifiers_stay_letter_for_letter_while_names_fold_and_symbols_do_not_spell_tm():
    ident = identity_from_mapping({"product": {"sku": True}})["product"]

    def idents(sku: str) -> set[str]:
        return {
            k.value
            for k in match_keys("product:widget", "product", {"sku": sku}, ident)
            if k.kind == IDENT and "123" in k.value
        }

    assert idents("MØ-123").isdisjoint(idents("MO-123"))
    assert idents("MO-123") == idents("mo-123")
    assert _values("supplier:orchard-pack™") == _values("supplier:orchard-pack")
    assert idents("AB™123").isdisjoint(idents("AB123"))


def test_full_names_in_a_dense_script_are_never_read_as_initials():
    keys = match_keys("person:欧-小明", "person", {}, IDENTITY["person"])
    assert {k.kind for k in keys} == {NAME, PERSON}
    assert _values("person:欧-小明", kind=INITIAL_INDEX) == set()
    assert _values("person:欧-小明", kind=INITIAL_FORM) == set()
    assert _values("person:欧阳-小明", kind=INITIAL_INDEX) == set()
