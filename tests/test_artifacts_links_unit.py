from __future__ import annotations

from src.artifacts.links import SNIPPET_START, SNIPPET_STOP, referenced_artifact_ids, snippet_html


class _Repo:
    def __init__(self, ids: set[str], shares: dict[str, str]):
        self.ids = ids
        self.shares = shares
        self.lookups = 0

    def get(self, artifact_id):
        self.lookups += 1
        return {"id": artifact_id} if artifact_id in self.ids else None

    def get_by_share_id(self, share_id):
        self.lookups += 1
        return {"id": self.shares[share_id]} if share_id in self.shares else None


def test_snippet_is_escaped_with_marks():
    raw = f"a <script>x</script> {SNIPPET_START}hit{SNIPPET_STOP} & b"
    assert snippet_html(raw) == "a &lt;script&gt;x&lt;/script&gt; <mark>hit</mark> &amp; b"
    assert snippet_html(None) is None and snippet_html("") is None


def test_references_from_html_markdown_and_relative_links():
    repo = _Repo({"AAA", "BBB"}, {"shareC": "CCC"})
    html = '<a href="https://hub.example.com/artifacts/AAA">a</a> <a href="/artifacts/BBB">b</a>'
    markdown = "see [c](https://reader.example.com/p/shareC/v/2) and https://hub.example.com/artifacts/AAA."
    assert referenced_artifact_ids(repo, html, markdown) == ["AAA", "BBB", "CCC"]


def test_unknown_ids_foreign_paths_and_bare_tokens_are_ignored():
    repo = _Repo({"AAA"}, {})
    text = (
        "https://example.com/page https://hub.example.com/artifacts/NOPE https://hub.example.com/artifacts/handoff AAA"
    )
    assert referenced_artifact_ids(repo, text) == []


def test_candidate_count_is_bounded():
    repo = _Repo(set(), {})
    text = " ".join(f"https://hub.example.com/artifacts/x{i}" for i in range(1000))
    referenced_artifact_ids(repo, text)
    assert repo.lookups <= 200


def test_highlight_terms_escapes_before_wrapping_and_ignores_case():
    from src.artifacts.links import highlight_terms

    out = highlight_terms("Quokka <b>& co</b>", "quo b")
    assert out == "<mark>Quo</mark>kka &lt;<mark>b</mark>&gt;&amp; co&lt;/<mark>b</mark>&gt;"
    assert "<b>" not in out


def test_highlight_terms_matches_raw_text_not_entities():
    from src.artifacts.links import highlight_terms

    assert highlight_terms("R&D", "&") == "R<mark>&amp;</mark>D"
    assert "<mark>" not in highlight_terms("R&D", "amp")


def test_highlight_terms_keeps_operator_words_and_whole_query():
    from src.artifacts.links import highlight_terms

    assert highlight_terms("Handbook", "and") == "H<mark>and</mark>book"
    assert highlight_terms("a -x b", "-x") == "a <mark>-x</mark> b"
    assert highlight_terms("big cats", "big cats") == "<mark>big cats</mark>"
    assert highlight_terms("a <i>", "") == "a &lt;i&gt;"
    assert highlight_terms("", "x") is None
