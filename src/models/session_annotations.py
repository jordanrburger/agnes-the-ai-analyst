"""What a HUMAN decided about one collected session.

Everything else the sessions browser shows about a session was measured or
inferred: `usage_session_summary` counts what the session did,
`session_facets` records what a model concluded about how it went. This table
is the only place a person's own judgment lands — a tag, a note, whether
anybody has actually looked at it, and a plain good/bad.

**One row per session, not an event log.** The page answers "what do we think
of this session now"; the history of how that changed is already the audit
log's job, and every write here emits one. Two admins who disagree resolve it
the way they would in any other shared workspace: last write wins, and the
signature says whose it was.

**`rating`, deliberately not `verdict`.** In this codebase a session already
HAS a verdict — the facet pipeline's `task_succeeded`, reconciled by five
ordered rules and surfaced as the Outcome column. Reusing the word for the
human thumb would make "the verdict" ambiguous in exactly the conversations
where the difference matters ("the model said it succeeded, the reviewer said
it was bad" is a finding, not a contradiction to be papered over).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` ladder step and no DuckDB sibling. See ``docs/migrations.md``
-> "Adding a PG-only feature (post-A3)".
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

#: Has a person looked at this session? `None` is the third state and the
#: common one — nobody has said either way — and it is never folded into
#: "reviewed", for the same reason an unanalyzed conversation is not a
#: successful one.
REVIEW_STATES: tuple[str, ...] = ("needs_review", "reviewed")

#: The human thumb. Two values and no scale: a five-point rating invites
#: arguments about the middle, and nothing downstream can act on a 3.
RATINGS: tuple[str, ...] = ("good", "bad")

#: Tags are free text, so they need a shape or they become forty spellings of
#: one idea. Lowercased, trimmed, and bounded; the API normalizes before
#: storing so `Billing`, `billing ` and `billing` are one tag.
MAX_TAG_LENGTH = 40
MAX_TAGS = 12
MAX_NOTE_LENGTH = 4000


class SessionAnnotation(Base):
    """A reviewer's standing annotation on one session file."""

    __tablename__ = "session_annotations"

    #: `usage_session_summary.session_file` — the browser's own key for a
    #: session (`<dir>/<name>.jsonl`). No foreign key: the annotation is
    #: allowed to outlive a summary row that a retention prune removes, and
    #: losing a reviewer's note to a re-ingest would be worse than an orphan.
    session_file: Mapped[str] = mapped_column(String, primary_key=True)

    #: Normalized tag strings. A JSON array rather than a join table: tags
    #: are read with the row on every page render and written as a set, and
    #: nothing in the product needs a tag to exist independently of a session.
    tags: Mapped[list | None] = mapped_column(JSON, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_state: Mapped[str | None] = mapped_column(String, nullable=True)
    rating: Mapped[str | None] = mapped_column(String, nullable=True)

    #: The signature. Not decoration: an annotation nobody owns is a rumour,
    #: and the next reader cannot tell a considered "reviewed" from a stray
    #: click without knowing who and when (same reasoning as
    #: ``semantic_health_mutes``).
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_by_email: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        # The review queue's own read: "what still needs a look", newest first.
        Index("idx_session_annotations_review", "review_state", "updated_at"),
    )
