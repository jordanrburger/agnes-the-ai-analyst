from src.brain_pages.assign import is_procedure
from src.brain_pages.place import fold_small


def test_topic_with_two_items_folds_into_largest_sibling():
    logical = {
        "a": ("finance", "mrr"),
        "b": ("finance", "mrr"),
        "c": ("finance", "rev"),
        "d": ("finance", "rev"),
        "e": ("finance", "rev"),
    }
    out, rows = fold_small(logical, {})
    assert set(out.values()) == {("finance", "rev")}
    assert rows[0]["kind"] == "merge"
    assert rows[0]["from"] == ["finance/mrr"] and rows[0]["to"] == ["finance/rev"]


def test_tie_goes_to_lowest_slug():
    logical = {f"x{i}": ("finance", "zeta") for i in range(3)}
    logical.update({f"y{i}": ("finance", "alpha") for i in range(3)})
    logical["z"] = ("finance", "lone")
    out, _ = fold_small(logical, {})
    assert out["z"] == ("finance", "alpha")


def test_area_with_two_items_moves_to_general():
    logical = {
        "a": ("finance", "mrr"),
        "b": ("finance", "mrr"),
        "c": ("general", "other"),
        "d": ("general", "other"),
        "e": ("general", "other"),
    }
    out, rows = fold_small(logical, {})
    assert out == {key: ("general", "other") for key in logical}
    assert [(r["kind"], r["from"], r["to"]) for r in rows] == [
        ("move", ["finance/mrr"], ["general/mrr"]),
        ("merge", ["general/mrr"], ["general/other"]),
    ]


def test_reach_with_two_items_folds_nothing():
    logical = {"a": ("finance", "mrr"), "b": ("support", "tickets")}
    out, rows = fold_small(logical, {})
    assert out == logical and rows == []


def test_fold_is_stable_on_second_run():
    logical = {
        "a": ("finance", "mrr"),
        "b": ("finance", "mrr"),
        "c": ("finance", "rev"),
        "d": ("finance", "rev"),
        "e": ("finance", "rev"),
        "f": ("support", "tickets"),
    }
    first, rows = fold_small(logical, {})
    assert rows
    second, again = fold_small(first, {})
    assert again == [] and second == first


def test_single_procedure_item_keeps_its_page():
    steps = "Close the books:\n1. Freeze entries\n2. Reconcile\n3. Sign off"
    logical = {f"x{i}": ("finance", "rev") for i in range(3)}
    logical["p"] = ("finance", "close")
    out, rows = fold_small(logical, {}, frozenset({"p"}))
    assert out["p"] == ("finance", "close")
    assert rows == []
    assert is_procedure({"statement": steps})
    assert is_procedure({"statement": "x" * 600})
    assert not is_procedure({"statement": "1. one\n2. two"})


def test_two_short_items_still_fold():
    logical = {f"x{i}": ("finance", "rev") for i in range(3)}
    logical.update({"a": ("finance", "mrr"), "b": ("finance", "mrr")})
    out, rows = fold_small(logical, {}, frozenset())
    assert set(out.values()) == {("finance", "rev")}
    assert rows


def test_one_subject_folds_only_within_the_area():
    logical = {f"k{i}": ("finance", "kpis") for i in range(3)}
    logical.update({"w": ("product", "warranty"), "b": ("brand", "guidelines")})
    logical.update({"m": ("finance", "dso")})
    out, _ = fold_small(logical, {}, same_area=True)
    assert out["m"] == ("finance", "kpis")
    assert out["w"] == ("product", "warranty") and out["b"] == ("brand", "guidelines")
