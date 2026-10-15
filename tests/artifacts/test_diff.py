"""Tests for src.artifacts.diff: comparable-text selection and the three
renderings.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact) tests/test_diff.py.
``Envelope`` (a store-layer record this port never carries -- see the plan's
Task 4) is replaced by the storage-independent ``VersionText``, and the
side-by-side HTML title drops the artifact id it no longer has.
"""

import json

import pytest

from src.artifacts.diff import DiffError, VersionText, compute_diff

MAX_BYTES = 2 * 1024 * 1024
MATCHER_REGION_CELLS_CEILING = 40_000
DIFF_WORK_CEILING = 50_000_000


def _v(number: int, html: str = "", markdown: str | None = None) -> VersionText:
    return VersionText(number=number, html=html, markdown=markdown)


# --------------------------------------------------------------------------
# Which text gets compared
# --------------------------------------------------------------------------


class TestKindSelection:
    def test_markdown_when_both_sides_have_it(self):
        a = _v(1, html="<p>one</p>", markdown="one")
        b = _v(2, html="<p>two</p>", markdown="two")
        _, body = compute_diff(a, b, "json", MAX_BYTES)
        payload = json.loads(body)
        assert payload["kind"] == "markdown"
        assert "+two" in payload["unified"]
        assert "<p>" not in payload["unified"]

    def test_html_when_only_one_side_has_markdown(self):
        a = _v(1, html="<p>one</p>", markdown="one")
        b = _v(2, html="<p>two</p>")
        payload = json.loads(compute_diff(a, b, "json", MAX_BYTES)[1])
        assert payload["kind"] == "html"
        assert "<p>two</p>" in payload["unified"]


# --------------------------------------------------------------------------
# Unified
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# JSON
# --------------------------------------------------------------------------


class TestJson:
    def test_shape_and_stats(self):
        a = _v(1, markdown="keep\nold one\nold two\ndrop")
        b = _v(2, markdown="keep\nnew one\nnew two\nnew three")
        content_type, body = compute_diff(a, b, "json", MAX_BYTES)
        assert content_type == "application/json"
        payload = json.loads(body)
        assert payload["from"] == 1
        assert payload["to"] == 2
        assert payload["kind"] == "markdown"
        assert payload["stats"] == {"added": 3, "removed": 3}
        assert payload["unified"].startswith("--- v1")


# --------------------------------------------------------------------------
# Side-by-side HTML
# --------------------------------------------------------------------------


class TestHtml:
    def test_escapes_content(self):
        a = _v(1, markdown='<img src=x onerror="alert(1)">')
        b = _v(2, markdown="<b>safe</b>")
        body = compute_diff(a, b, "html", MAX_BYTES)[1]
        assert "onerror" in body  # the text is shown …
        assert "<img src=x" not in body  # … but never as live markup
        assert "&lt;img src=x" in body
        assert "&lt;b&gt;safe&lt;/b&gt;" in body


# --------------------------------------------------------------------------
# Guards
# --------------------------------------------------------------------------


class TestGuards:
    @pytest.mark.parametrize("fmt", ["html", "unified", "json"])
    def test_too_large_raises_for_every_format(self, fmt):
        big = "x" * 100
        a = _v(1, html=big)
        b = _v(2, html="y")
        with pytest.raises(DiffError):
            compute_diff(a, b, fmt, max_bytes=10)

    def test_markdown_side_is_the_one_measured(self):
        # HTML is huge but Markdown is tiny: the Markdown pair is compared, so
        # the guard must not trip.
        a = _v(1, html="x" * 1000, markdown="a")
        b = _v(2, html="y" * 1000, markdown="b")
        _, body = compute_diff(a, b, "unified", max_bytes=100)
        assert "+b" in body


# --------------------------------------------------------------------------
# Bounded work (review #8): repetitive input must not go quadratic
# --------------------------------------------------------------------------


class TestBoundedWork:
    """``SequenceMatcher(autojunk=False)`` is quadratic (and worse, through
    its recursion) on repetitive lines: 8 000 identical lines took ~5 s, and a
    10 000-line document of ~100 values each repeated just under the autojunk
    threshold took ~15 s even WITH autojunk. Both are far inside the 2 MiB
    byte cap, so the byte cap alone never bounded the work."""

    @pytest.mark.parametrize(
        "a_lines,b_lines",
        [
            (["x"] * 20_000, ["x"] * 19_999 + ["y"]),
            (["x", "y"] * 10_000, ["y", "x"] * 10_000),
            ([str(i % 101) for i in range(20_000)], [str((i * 7) % 101) for i in range(20_000)]),
            # Many small repetitive regions between unique anchor lines: each
            # is small enough for SequenceMatcher, together they are not.
            (
                [x for k in range(500) for x in [f"u{k}", *(str(i % 3) for i in range(198))]],
                [x for k in range(500) for x in [f"u{k}", *(str((i * 2) % 3) for i in range(198))]],
            ),
        ],
        ids=["identical-lines", "alternating", "just-under-autojunk", "many-small-regions"],
    )
    @pytest.mark.parametrize("fmt", ["unified", "json", "html"])
    @pytest.mark.timeout(30)
    def test_repetitive_documents_diff_in_bounded_work(self, a_lines, b_lines, fmt, monkeypatch):
        import collections
        import difflib

        from src.artifacts import diff as diff_module

        regions: list[tuple[int, int]] = []
        counted: list[int] = []

        class RecordingMatcher(difflib.SequenceMatcher):
            def __init__(self, isjunk, a, b, autojunk=True):
                regions.append((len(a), len(b)))
                super().__init__(isjunk, a, b, autojunk=autojunk)

        def recording_counter(lines):
            counted.append(len(lines))
            return collections.Counter(lines)

        monkeypatch.setattr(difflib, "SequenceMatcher", RecordingMatcher)
        monkeypatch.setattr(diff_module, "Counter", recording_counter)
        a = _v(1, markdown="\n".join(a_lines))
        b = _v(2, markdown="\n".join(b_lines))
        compute_diff(a, b, fmt, MAX_BYTES)
        matcher_work = sum(n * m * min(n, m) for n, m in regions)
        assert all(n * m <= MATCHER_REGION_CELLS_CEILING for n, m in regions)
        assert matcher_work + sum(counted) <= DIFF_WORK_CEILING

    @pytest.mark.parametrize("seed", range(6))
    def test_bounded_diff_is_still_a_correct_diff(self, seed):
        # Whatever alignment the bounded path picks, the opcodes must tile
        # both sides in order, and applying them must turn old into new.
        import random

        from src.artifacts.diff import _opcodes

        rng = random.Random(seed)
        vocabulary = [f"w{k}" for k in range(rng.choice([3, 50, 5_000]))]
        a = [rng.choice(vocabulary) for _ in range(rng.randint(300, 3_000))]
        b = list(a)
        for _ in range(rng.randint(1, 200)):
            pos = rng.randrange(len(b) + 1)
            if rng.random() < 0.5 and pos < len(b):
                del b[pos]
            else:
                b.insert(pos, rng.choice(vocabulary + ["new"]))
        rebuilt: list[str] = []
        pos_a = pos_b = 0
        for tag, i1, i2, j1, j2 in _opcodes(a, b):
            assert (i1, j1) == (pos_a, pos_b)
            pos_a, pos_b = i2, j2
            if tag == "equal":
                assert a[i1:i2] == b[j1:j2]
            rebuilt.extend(b[j1:j2])
        assert (pos_a, pos_b) == (len(a), len(b))
        assert rebuilt == b

    def test_small_inputs_keep_the_exact_difflib_alignment(self):
        import difflib

        from src.artifacts.diff import _opcodes

        a = "keep\nold one\nold two\ndrop\nsame\nsame\nend".splitlines()
        b = "keep\nnew one\nsame\nold two\nsame\nend\nextra".splitlines()
        assert _opcodes(a, b) == difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        expected = "\n".join(difflib.unified_diff(a, b, fromfile="v1", tofile="v2", n=3, lineterm=""))
        body = compute_diff(_v(1, markdown="\n".join(a)), _v(2, markdown="\n".join(b)), "unified", MAX_BYTES)[1]
        assert body == expected

    def test_large_document_with_a_small_edit_keeps_a_tight_hunk(self):
        lines = [f"line {i}" for i in range(20_000)]
        edited = list(lines)
        edited[10_000] = "line EDITED"
        payload = json.loads(
            compute_diff(_v(1, markdown="\n".join(lines)), _v(2, markdown="\n".join(edited)), "json", MAX_BYTES)[1]
        )
        assert payload["stats"] == {"added": 1, "removed": 1}

    def test_too_many_lines_is_refused(self):
        from src.artifacts.diff import MAX_DIFF_LINES

        with pytest.raises(DiffError, match="too many lines"):
            compute_diff(_v(1, markdown="\n" * (MAX_DIFF_LINES + 1)), _v(2, markdown="x"), "json", MAX_BYTES)


# --------------------------------------------------------------------------
# queries.json in the diff (review #17): SQL is Editor-only
# --------------------------------------------------------------------------


def _q(*queries: tuple[str, str]) -> str:
    return json.dumps({"schema": 1, "queries": [{"name": n, "sql": s, "max_rows": 100} for n, s in queries]})


class TestQueriesDiff:
    def _payload(self, a_q, b_q, **kw):
        a = VersionText(number=1, html="", markdown="a", queries=a_q)
        b = VersionText(number=2, html="", markdown="a", queries=b_q)
        return json.loads(compute_diff(a, b, "json", MAX_BYTES, **kw)[1])

    def test_default_carries_names_but_no_sql(self):
        a_q = _q(("revenue", "SELECT secret_col FROM t WHERE region = 'EMEA'"), ("gone", "SELECT 1"))
        b_q = _q(("revenue", "SELECT secret_col FROM t WHERE region = 'APAC'"), ("fresh", "SELECT 2"))
        payload = self._payload(a_q, b_q)
        section = payload["queries_diff"]
        assert section["changed"] is True
        assert section["queries"] == {"added": ["fresh"], "removed": ["gone"], "changed": ["revenue"]}
        assert "unified" not in section
        assert "secret_col" not in json.dumps(payload)
        assert "SELECT" not in json.dumps(payload)

    def test_editor_gets_the_sql_diff(self):
        a_q = _q(("revenue", "SELECT secret_col FROM t"))
        b_q = _q(("revenue", "SELECT other_col FROM t"))
        section = self._payload(a_q, b_q, include_query_sql=True)["queries_diff"]
        assert "secret_col" in section["unified"] and "other_col" in section["unified"]
        assert section["queries"]["changed"] == ["revenue"]

    def test_manifest_added_from_nothing(self):
        section = self._payload(None, _q(("q1", "SELECT hidden FROM t")))["queries_diff"]
        assert section == {"changed": True, "queries": {"added": ["q1"], "removed": [], "changed": []}}

    def test_no_manifest_on_either_side(self):
        assert self._payload(None, None)["queries_diff"] is None
