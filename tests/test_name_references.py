import re

from hypothesis import given, settings
from hypothesis import strategies as st

from src.remote_engines import NameReferences, name_reference_re

_WORDS = st.sampled_from(["by", "order", "orders", "group", "t", "t1", "_x", "café", "a_b", "by_x", "xby", "ORDER"])
_SEPARATORS = st.sampled_from([" ", "  ", "\n", "\t", ".", ",", "(", ")", '"', "`", "-", "*", "", " by ", "\u00a0"])
_TEXT = st.lists(st.one_of(_WORDS, _SEPARATORS), max_size=40).map("".join)
_NAMES = st.sampled_from(["by", "order", "a-b", "a.b", "my table", "t1 ", "-x", "é", "café"])


def _substrings(text: str):
    bounds = st.tuples(st.integers(0, len(text)), st.integers(0, len(text)))
    spans = bounds.map(lambda b: text[min(b) : max(b)]).filter(bool)
    words = re.findall(r"\w+", text)
    if not words:
        return spans
    word = st.sampled_from(words)
    prefixes = st.tuples(word, st.integers(1, 8)).map(lambda w: w[0][: w[1]])
    return st.one_of(spans, word, prefixes)


@settings(max_examples=3000, deadline=None)
@given(text=_TEXT, data=st.data())
def test_name_references_agree_with_the_per_name_pattern(text, data):
    references = NameReferences(text)
    names = data.draw(st.lists(st.one_of(_NAMES, _substrings(text)) if text else _NAMES, min_size=1, max_size=8))
    for name in names:
        assert (name in references) == (name_reference_re(name).search(text) is not None), (text, name)
