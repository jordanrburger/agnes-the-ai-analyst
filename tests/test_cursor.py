"""app.cursor — opaque offset cursors for paged reads (task-2-review Minor 11:
this module was previously exercised only indirectly)."""

import pytest

from app.cursor import decode_cursor, encode_cursor


def test_round_trip():
    for n in (0, 1, 2, 50, 12345):
        assert decode_cursor(encode_cursor(n)) == n


def test_none_or_empty_decodes_to_zero():
    assert decode_cursor(None) == 0
    assert decode_cursor("") == 0


def test_negative_offset_on_encode_raises():
    with pytest.raises(ValueError):
        encode_cursor(-1)


def test_garbage_input_raises():
    with pytest.raises(ValueError):
        decode_cursor("not-a-cursor")


def test_unpadded_base64_is_accepted():
    # encode_cursor strips '=' padding on purpose (a shorter, URL-clean
    # value) — the decoder must re-pad and still succeed, not merely
    # tolerate padded input.
    cursor = encode_cursor(7)
    assert "=" not in cursor
    assert decode_cursor(cursor) == 7


def test_wrong_prefix_raises():
    import base64

    junk = base64.urlsafe_b64encode(b"x:7").decode().rstrip("=")
    with pytest.raises(ValueError):
        decode_cursor(junk)


def test_a_corrupted_cursor_is_rejected_not_silently_repaired():
    """Devin #2529: the permissive base64 decoder DISCARDS out-of-alphabet
    characters, so `bzox!!` decoded to `o:1` and was accepted as a valid
    page-two cursor. A cursor is opaque server-issued state — corruption
    must surface as `invalid_cursor`, not as a different page."""
    with pytest.raises(ValueError):
        decode_cursor("bzox!!")


def test_urlsafe_alphabet_still_round_trips():
    """`-`/`_` are the URL-safe alphabet's own characters — strict decoding
    must keep accepting them, which is why the decoder passes `altchars`
    rather than dropping to the standard alphabet."""
    for offset in (0, 1, 62, 63, 1000, 987654321):
        assert decode_cursor(encode_cursor(offset)) == offset


def test_id_cursor_round_trips_and_is_not_an_offset_cursor():
    """Keyset cursors carry a row id under their own prefix — an offset
    cursor must not decode as one, or a page would resume at the wrong
    kind of position instead of answering `invalid_cursor`."""
    from app.cursor import decode_id_cursor, encode_id_cursor

    cursor = encode_id_cursor("msg_abc123")
    assert decode_id_cursor(cursor) == "msg_abc123"
    assert decode_id_cursor(None) is None
    with pytest.raises(ValueError):
        decode_id_cursor(encode_cursor(7))
    with pytest.raises(ValueError):
        decode_cursor(cursor)
    with pytest.raises(ValueError):
        decode_id_cursor("bzox!!")


def test_an_id_cursor_is_bound_to_its_scope():
    """A keyset cursor names a position in ONE collection — replaying it
    against another must be refused, not resolved there (Devin #2529 r5)."""
    from app.cursor import decode_id_cursor, encode_id_cursor

    cursor = encode_id_cursor("msg_1", scope="chat_a")
    assert decode_id_cursor(cursor, scope="chat_a") == "msg_1"
    with pytest.raises(ValueError):
        decode_id_cursor(cursor, scope="chat_b")
    with pytest.raises(ValueError):
        decode_id_cursor(cursor)  # the unscoped reading is a different position


def test_key_cursor_round_trips_and_rejects_the_other_kinds():
    from app.cursor import decode_key_cursor, encode_id_cursor, encode_key_cursor

    key = ("2026-01-01T00:00:00", "", "2025-12-31T00:00:00", "chat_1")
    cursor = encode_key_cursor(key)
    assert decode_key_cursor(cursor, parts=4) == key
    assert decode_key_cursor(None, parts=4) is None
    # A key of a different width belongs to a different ordering.
    with pytest.raises(ValueError):
        decode_key_cursor(cursor, parts=3)
    for foreign in (encode_cursor(2), encode_id_cursor("x", scope="s")):
        with pytest.raises(ValueError):
            decode_key_cursor(foreign, parts=4)
    with pytest.raises(ValueError):
        decode_cursor(cursor)


def test_a_cursor_part_containing_the_separator_is_refused_at_encode_time():
    from app.cursor import encode_id_cursor, encode_key_cursor

    with pytest.raises(ValueError):
        encode_key_cursor(("a\x1fb", "c"))
    with pytest.raises(ValueError):
        encode_id_cursor("a\x1fb", scope="s")
