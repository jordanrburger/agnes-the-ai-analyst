"""Unit tests for `app.api.admin._unescape_shell_quoting`.

Pinning the contract: descriptions arriving with bash-style backslash
escapes (`Don\\'t`, `\\n`, `\\t`, `\\"`, etc.) are normalized at register /
update time so the row in `table_registry` carries the resolved text and
the UI doesn't have to render the literal escape bytes.

The JS mirror (`unescapeShellQuoting` in
`app/web/templates/admin_tables.html`) uses the same NUL-byte sentinel
to protect real backslashes during the unescape pass — these tests
indirectly pin the symmetry by anchoring the Python end of it.
"""

from __future__ import annotations

import pytest

from app.api.admin import _unescape_shell_quoting


@pytest.mark.parametrize(
    ("src", "expected"),
    [
        pytest.param(None, None, id="passes_through-none"),
        pytest.param("", "", id="passes_through-empty"),
        pytest.param("hello world", "hello world", id="plain_text_unchanged"),
        pytest.param("Don't worry", "Don't worry", id="real_apostrophes_unchanged"),
        pytest.param("line1\nline2", "line1\nline2", id="real_newline_unchanged"),
        pytest.param(r"Don\'t", "Don't", id="backslash_apostrophe"),
        pytest.param(r"a\nb", "a\nb", id="backslash_n_to_real_newline"),
        pytest.param(r"a\tb", "a\tb", id="backslash_t_to_real_tab"),
        pytest.param(r"a\rb", "a\rb", id="backslash_r_to_real_cr"),
        pytest.param(r"say \"hi\"", 'say "hi"', id="backslash_double_quote"),
        pytest.param(r"Don\'t do this:\nfoo\tbar", "Don't do this:\nfoo\tbar", id="multiple_in_one_string"),
        pytest.param("\\\\", "\\", id="nul_sentinel-double_backslash_becomes_single"),
        pytest.param(r"\\n", r"\n", id="nul_sentinel-real_backslash_followed_by_n_is_preserved"),
        pytest.param(r"\\'", r"\'", id="nul_sentinel-real_backslash_followed_by_apostrophe_is_preserved"),
    ],
)
def test_unescape(src, expected):
    assert _unescape_shell_quoting(src) == expected


class TestIdempotency:
    """After one pass, the well-known escape *digraphs* (``\\n``, ``\\t``,
    ``\\'``, ``\\"``) are gone. A second pass on **canonical** output must
    be a no-op — that's what the migration script relies on so re-runs are
    safe.

    Caveat: a raw single backslash followed by ``n`` / ``r`` / ``t`` / ``'``
    / ``"`` is ambiguous with the digraph form, so an input shaped like
    ``\\not`` (single backslash + `not`) is NOT idempotent under repeated
    application — the second pass would unescape ``\\n`` to a newline.
    Documented as a known limitation; the migration script's `--dry-run`
    surface lets operators preview before committing.
    """

    @pytest.mark.parametrize(
        "src",
        [
            r"Don\'t do this",
            r"a\nb\tc",
            r"mix \'ed \\ stuff \n here",
            "plain text",
            "real\nnewline",
            "Don't worry — apostrophes are fine",
        ],
    )
    def test_second_pass_is_no_op_on_canonical(self, src):
        once = _unescape_shell_quoting(src)
        twice = _unescape_shell_quoting(once)
        assert once == twice

    def test_documented_non_idempotent_case(self):
        """Anchor the known-limitation behavior so a refactor can't silently
        change it. ``\\\\not`` (4 chars: two backslashes + `not`) collapses
        to ``\\not`` (4 chars: backslash + `not`) on the first pass; a
        second pass would then read ``\\n`` as a newline escape. Operators
        running the migration script with `--dry-run` see this preview
        before committing."""
        first = _unescape_shell_quoting(r"\\not")
        assert first == r"\not"
        second = _unescape_shell_quoting(first)
        # Second pass DOES change the value — because `\not` reads as
        # `\n` + `ot` to the unescape logic.
        assert second != first
        assert second == "\not"  # newline + 'ot'
