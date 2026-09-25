"""One-time backfill: reconstruct legacy chat-upload visibility (TEAG-212).

``chat_uploads`` (migration ``0164_chat_upload_visibility``) started scoping
delivery of a chat upload to the chat(s) it is visible in going forward.
Every upload written BEFORE this table existed has no row at all, so it is
invisible everywhere until this script gives it one.

The composer's own message names every attachment it sends — *"[Attached
file: uploads/<name> ...]"* / *"[Attached image: uploads/<name> ...]"*
(``app/web/static/js/chat.js::composeText``) — and that text is permanently
retained in ``chat_messages.content``. This script scans it for that pattern,
groups the matches by ``session_id``, and for each ``(owner_email, filename)``
records the set of chat ids that ever referenced it as
``visible_chat_ids`` — reconstructing exactly the scope the file would have
had if this table had existed from the start.

A file with ZERO references in message history gets an empty
``visible_chat_ids`` (delivered nowhere, but the row is still written — not
skipped, not deleted) so a later manual attach still has something to widen.

Postgres only. Run it once, from inside the app container, where the
database URL resolves exactly as the app resolves it::

    python scripts/backfill_chat_upload_visibility.py [--batch-size 500] [--dry-run]

Idempotent: ``chat_uploads_repo().backfill_visibility`` upserts on
``(owner_email, filename)``, so re-running only ever recomputes the same
answer from the same message history (unless the operator uploaded more in
between, which simply widens or narrows the same row consistently, never
duplicates it). Every uploaded file that was NEVER re-uploaded after the
table shipped is covered; a file uploaded through the new endpoint always
already has its own row and is left untouched (the endpoint's own
``record_upload`` wrote it, this script's SELECT excludes it by construction
of the message-history scan finding no NEW information — see ``--dry-run``
before writing on an instance you are not sure about).
"""

from __future__ import annotations

import argparse
import logging
import re
import sys

import sqlalchemy as sa
from sqlalchemy.engine import Engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 500

# Matches both "[Attached file: uploads/<name> ..." and "[Attached image:
# uploads/<name> ...", the two lines `composeText` in chat.js emits — see its
# docstring. The filename is whatever `_SAFE_FILENAME_RE`
# (app/api/chat_uploads.py) already allowed onto disk: no path separators, no
# spaces, so stopping at the first space or "]" is exact, not a heuristic.
_ATTACHED_RE = re.compile(r"\[Attached (?:file|image): uploads/([^\s\]]+)")

_SCAN_SQL = sa.text(
    """
    SELECT m.session_id, m.content, s.user_email
      FROM chat_messages m
      JOIN chat_sessions s ON s.id = m.session_id
     WHERE m.role = 'user'
       AND m.content LIKE '%Attached %uploads/%'
    """
)


def _references(engine: Engine) -> dict[tuple[str, str], set[str]]:
    """``(owner_email, filename) -> {chat_id, ...}`` from message history.

    Known scope limitation (#2869, round 2): a filename that was re-uploaded
    (superseding an earlier file of the same name — ``record_upload``'s own
    behavior) groups ALL of its historical references into one set, whether
    they were sent before or after the reused name's latest upload. The
    backfilled visibility can therefore be broader than the CURRENT file's
    true history — every chat that ever saw ANY upload under that name, not
    just the one now on disk. This mirrors ``chat_uploads``'s own
    ``(owner_email, filename)`` uniqueness (one row per name, not per upload
    event), which this one-time reconstruction cannot do better than without
    also correlating each reference's message TIMESTAMP against
    ``chat_uploads.created_at`` — out of scope for a script whose only job is
    to give a legacy file SOME row rather than none.
    """
    refs: dict[tuple[str, str], set[str]] = {}
    with engine.connect() as conn:
        rows = conn.execute(_SCAN_SQL).all()
    for session_id, content, user_email in rows:
        if not content or not user_email:
            continue
        for filename in _ATTACHED_RE.findall(content):
            refs.setdefault((user_email, filename), set()).add(session_id)
    return refs


def _unreferenced_uploads(engine: Engine, refs: dict[tuple[str, str], set[str]]) -> dict[tuple[str, str], set[str]]:
    """Legacy uploads that message history has NO record of at all — a file
    the composer saved to disk (``POST /api/chat/uploads``) but whose chat
    never sent, so ``_references`` (which only reads sent messages) never
    sees it, and it got no row at all: not even the zero-``visible_chat_ids``
    one this module's docstring promises. The picker's own ``GET /api/chat/
    uploads`` lists rows, not disk files, so without one this file could
    never be listed or manually attached again (#2869).

    Enumerates every uploads directory this instance actually has (`users``
    is the source of truth for which emails to look under, since directory
    names are a lossy slug of the email, not reversible back to it) and adds
    an empty-``chat_ids`` entry for any filename ``refs`` did not already
    cover.
    """
    from app.chat.workdir import user_uploads_dir

    with engine.connect() as conn:
        emails = [row[0] for row in conn.execute(sa.text("SELECT email FROM users")).all()]

    referenced_names = {filename for (_owner, filename) in refs}
    found: dict[tuple[str, str], set[str]] = {}
    for email in emails:
        uploads_dir = user_uploads_dir(email)
        if not uploads_dir.is_dir():
            continue
        for path in uploads_dir.iterdir():
            if not path.is_file() or path.name in referenced_names:
                continue
            found[(email, path.name)] = set()
    return found


def _drop_missing_files(
    refs: dict[tuple[str, str], set[str]],
) -> dict[tuple[str, str], set[str]]:
    """A message can outlive the file it once named: `uploads/<name>` on
    disk is a flat, mutable directory (workspace cleanup, an operator's
    manual delete), so a reference found in history is not proof the bytes
    still exist. A row for a file that is gone offers the picker something
    neither delivery channel can actually send (#2869)."""
    from app.chat.workdir import user_uploads_dir

    kept = {}
    dropped = 0
    for (owner_email, filename), chat_ids in refs.items():
        if (user_uploads_dir(owner_email) / filename).is_file():
            kept[(owner_email, filename)] = chat_ids
        else:
            dropped += 1
    if dropped:
        log.info(
            "chat_upload_visibility backfill: %d reference(s) to a file no longer on disk — skipped, not backfilled",
            dropped,
        )
    return kept


def backfill(engine: Engine, *, dry_run: bool = False) -> int:
    """Write reconstructed visibility for every legacy upload. Returns the
    count of ``(owner_email, filename)`` rows written (or that would be)."""
    from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

    refs = _drop_missing_files(_references(engine))
    log.info("chat_upload_visibility backfill: %d (owner, filename) pair(s) found in message history", len(refs))
    unreferenced = _unreferenced_uploads(engine, refs)
    if unreferenced:
        log.info(
            "chat_upload_visibility backfill: %d upload(s) on disk with no message reference at all "
            "(never sent) — backfilling with empty visibility so a manual attach still has a row to widen",
            len(unreferenced),
        )
    refs = {**refs, **unreferenced}

    # Not `chat_uploads_repo()`: that factory resolves the APP's configured
    # backend from its own environment, but this script is handed its OWN
    # `engine` (by `main()`, or a test's), which the caller may deliberately
    # point elsewhere. Constructing the PG repo directly against the engine
    # actually supplied is correct here, not a factory bypass to fix.
    repo = ChatUploadsPgRepository(engine)
    written = 0
    for (owner_email, filename), chat_ids in sorted(refs.items()):
        existing = repo.get_by_filename(owner_email, filename)
        if existing is not None:
            continue  # a live row (record_upload) or an already-backfilled one — never overwritten, see backfill_visibility
        if dry_run:
            log.info("[dry-run] would set visible_chat_ids=%s for %s / %s", sorted(chat_ids), owner_email, filename)
        else:
            repo.backfill_visibility(owner_email=owner_email, filename=filename, chat_ids=sorted(chat_ids))
        written += 1

    log.info("chat_upload_visibility backfill: %d row(s) %s", written, "would be written" if dry_run else "written")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="unused, kept for CLI parity")
    parser.add_argument("--dry-run", action="store_true", help="report what would be written, write nothing")
    args = parser.parse_args(argv)

    from src.db_pg import get_engine

    try:
        engine = get_engine()
    except RuntimeError as exc:
        log.error("%s — chat_uploads is a Postgres-only table, so this backfill needs the PG backend", exc)
        return 2

    backfill(engine, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
