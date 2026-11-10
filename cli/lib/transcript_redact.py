"""Redact JWT-shaped tokens from Claude Code transcripts before upload.

Issue #753: analyst bootstrap pastes the raw PAT into a heredoc
(``cat > ~/.agnes/token <<EOF ... EOF``); Claude Code's transcript captures
that command verbatim, and `agnes push` used to upload the ``*.jsonl``
transcript (and ``CLAUDE.local.md``) byte-for-byte, landing the PAT
server-side. `cli/commands/init.py` deletes the on-disk ``~/.agnes/token``
file once consumed (#580), but the transcript copy survives on disk and in
the upload stream until now.

This module is the client-side scrub applied just before upload (see
`cli/commands/push.py`). It is deliberately narrow: Agnes PATs are HS256
JWTs minted by `app/auth/jwt.py`, so every real token has the
``eyJ<header>.<payload>.<signature>`` three-segment shape. Matching on that
shape (rather than a generic "long token" heuristic) avoids false positives
on git SHAs, plain base64 blobs, and ordinary prose — see
`tests/test_transcript_redact.py`.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from src.secret_redact import redact_text

__all__ = ["redact_bytes", "redact_lines", "redact_text"]


def redact_bytes(data: bytes, encoding: str = "utf-8") -> bytes:
    """Decode, redact, and re-encode a byte string (e.g. a full file read)."""
    return redact_text(data.decode(encoding, errors="replace")).encode(encoding)


def redact_lines(lines: Iterable[str]) -> Iterator[str]:
    """Lazily redact an iterable of text lines (e.g. streaming a JSONL file)."""
    for line in lines:
        yield redact_text(line)
