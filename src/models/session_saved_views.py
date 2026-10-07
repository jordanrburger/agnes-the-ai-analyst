"""A named filter set on the analyst-sessions browser.

The sessions page has ten filters and a window; the combinations an operator
actually returns to are few and specific ("failed chat sessions this week",
"anything tagged billing that nobody has looked at"). This table is where one
of those gets a name.

**Its own table, not a surface inside `user_observability_views`.** The audit
page's saved views predate this page, and the obvious economy — reuse that
table, encode which page a view belongs to in its NAME — is a trap: the two
namespaces then share one `UNIQUE (user_id, name)`, so an audit view somebody
had already named `sessions:Failed` and a sessions view named `Failed` are one
row, and saving the second silently replaces the first. There is no escaping
that fixes it after the fact, because the ambiguity is in rows that already
exist. A scope that decides which page a row belongs to is a column, and a
column on `user_observability_views` would need a DuckDB ladder step the A3
ratchet forbids — so this is a new table, which the ratchet asks for anyway.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` ladder step and no DuckDB sibling. See ``docs/migrations.md``
-> "Adding a PG-only feature (post-A3)".
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

#: How many views one user may keep. The same cap the audit page uses, for the
#: same reason: the control is a dropdown, and a dropdown with a thousand
#: entries is not a feature.
MAX_VIEWS_PER_USER = 100

#: A name is a label in a dropdown, not prose.
MAX_VIEW_NAME_LENGTH = 80


class SessionSavedView(Base):
    """One user's named filter set for the sessions browser."""

    __tablename__ = "session_saved_views"

    id: Mapped[str] = mapped_column(String, primary_key=True)

    #: Per user, deliberately. A saved view is a working habit, not an
    #: instance-wide definition — sharing one would need an owner, an edit
    #: policy and a story for what happens when the owner leaves, none of
    #: which the operator asked for.
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)

    #: The filter set as the page writes it: only the keys that were set.
    #: Absence is meaningful — a view that does not carry `window` means
    #: "whatever the default is", not "whatever you had open".
    query: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        # Saving a name twice replaces it rather than growing a second copy
        # — this constraint is what makes that an upsert instead of a
        # duplicate the dropdown cannot tell apart.
        UniqueConstraint("user_id", "name", name="uq_session_saved_views_user_name"),
        Index("idx_session_saved_views_user", "user_id", "created_at"),
    )
