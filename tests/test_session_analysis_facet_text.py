"""compose_facet_text is the whole input to the vector — what it includes
decides what the clusters can discover, so its exclusions are guarded."""

import pytest

from src.session_analysis.facet_text import (
    EMBEDDING_VERSION,
    compose_facet_text,
    text_sha256,
)


@pytest.mark.parametrize(
    "label,summary,expected",
    [
        ("Fix a failing sync", "The nightly sync errors", "Fix a failing sync. The nightly sync errors"),
        ("Fix a failing sync", None, "Fix a failing sync"),
        (None, "User's sync fails", "User's sync fails"),
        ("  padded  ", "  text  ", "padded. text"),
        ("multi\n\nline", "a  b", "multi line. a b"),
        (None, None, None),
        ("", "   ", None),
    ],
)
def test_compose_normalizes_and_joins(label, summary, expected):
    assert compose_facet_text(label, summary) == expected


def test_compose_excludes_enum_facets_by_construction():
    """task_category / outcome_type must never reach the vector.

    Putting the enum in the embedding pulls clusters toward the enum's own
    boundaries, after which they can only ever confirm it. compose_facet_text
    takes ONLY the two free-text facets, so the exclusion is enforced by the
    signature rather than by discipline — this test pins that signature.
    """
    import inspect

    params = list(inspect.signature(compose_facet_text).parameters)
    assert params == ["task_label", "task_summary"]


def test_sha_is_stable_and_differs_on_content():
    assert text_sha256("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert text_sha256("abc") != text_sha256("abd")
    assert len(text_sha256("abc")) == 64


def test_embedding_version_is_an_int():
    assert isinstance(EMBEDDING_VERSION, int)
    assert EMBEDDING_VERSION >= 1
