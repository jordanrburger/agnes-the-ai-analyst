from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.search import bm25

MAX_QUERY_TERMS = 32
MAX_INDEXED_CHARS = 20_000
CANDIDATE_CAP = 400

TOKEN_JOINERS = ".@/:+~-?=&%#<>\\_"

_SCOPE_SQL = """
scope AS (
    SELECT s.id, s.title, s.is_co_session,
           (
             SELECT min(p.joined_at) FROM chat_session_participants p
             WHERE p.session_id = s.id AND lower(p.user_email) = lower(:email) AND p.left_at IS NULL
           ) AS joined_at
    FROM chat_sessions s
    WHERE s.surface = 'web'
      AND s.ephemeral = FALSE
      AND s.archived = FALSE
      AND s.channel_thread_id IS NULL
      AND s.profile IS NULL
      AND COALESCE(s.memory_off, FALSE) = FALSE
      AND (s.private_since IS NULL OR CAST(:include_private AS BOOLEAN))
      AND (CAST(:exclude AS TEXT) IS NULL OR s.id <> CAST(:exclude AS TEXT))
      AND (
        (s.is_co_session = FALSE AND lower(s.user_email) = lower(:email))
        OR (
          s.is_co_session = TRUE
          AND EXISTS (
            SELECT 1 FROM chat_session_participants p
            WHERE p.session_id = s.id AND lower(p.user_email) = lower(:email) AND p.left_at IS NULL
          )
        )
      )
      AND EXISTS (
        SELECT 1 FROM chat_messages u
        WHERE u.session_id = s.id
          AND u.role = 'user'
          AND (lower(u.sender_email) = lower(:email) OR (u.sender_email IS NULL AND s.is_co_session = FALSE))
      )
),
docs AS (
    SELECT m.id, m.session_id, m.role, m.created_at, left(m.content, :max_chars) AS content,
           to_tsvector('simple', translate(left(m.content, :max_chars), :joiners, :blanks)) AS vec
    FROM chat_messages m
    JOIN scope ON scope.id = m.session_id
    WHERE m.role IN ('user', 'assistant') AND m.content <> ''
      AND (
        m.role = 'assistant'
        OR lower(m.sender_email) = lower(:email)
        OR (m.sender_email IS NULL AND scope.is_co_session = FALSE)
      )
      AND (scope.is_co_session = FALSE OR m.created_at >= scope.joined_at)
)
"""


@dataclass(frozen=True)
class PastTurn:
    conversation_id: str
    conversation_title: str | None
    message_id: str
    role: str
    created_at: datetime
    text: str
    score: float


@dataclass(frozen=True)
class PastConversationSearch:
    turns: list[PastTurn]
    searched_conversations: int
    searched_turns: int


def query_terms(query: str) -> list[str]:
    return list(dict.fromkeys(bm25.tokens(query)))[:MAX_QUERY_TERMS]


def _search_sql(term_count: int) -> str:
    matches = [f"(d.vec @@ plainto_tsquery('simple', :t{i}))" for i in range(term_count)]
    frequencies = ", ".join(
        f"count(*) FILTER (WHERE vec @@ plainto_tsquery('simple', :t{i})) AS df{i}" for i in range(term_count)
    )
    weight = " + ".join(
        f"(CASE WHEN {matches[i]} THEN ln(1 + (st.total - st.df{i} + 0.5) / (st.df{i} + 0.5)) ELSE 0 END)"
        for i in range(term_count)
    )
    return (
        "WITH "
        + _SCOPE_SQL
        + ", stats AS (SELECT count(*) AS total, count(DISTINCT session_id) AS conversations, "
        + "coalesce(avg(length(content)), 0) AS avg_chars, "
        + frequencies
        + " FROM docs) "
        + "SELECT st.*, c.id AS message_id, c.session_id, c.title, c.role, c.content, c.created_at "
        + "FROM stats st LEFT JOIN LATERAL ("
        + "SELECT d.id, d.session_id, scope.title, d.role, d.content, d.created_at FROM docs d "
        + "JOIN scope ON scope.id = d.session_id "
        + "WHERE "
        + " OR ".join(matches)
        + " ORDER BY "
        + weight
        + " DESC, d.created_at DESC LIMIT :cap"
        + ") c ON TRUE"
    )


class PastConversationsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def search(
        self,
        user_email: str,
        query: str,
        *,
        k: int,
        exclude_conversation_id: str | None = None,
        include_private: bool = False,
    ) -> PastConversationSearch:
        terms = query_terms(query)
        if not user_email or not terms:
            return PastConversationSearch(turns=[], searched_conversations=0, searched_turns=0)
        params: dict = {
            "email": user_email,
            "exclude": exclude_conversation_id or None,
            "include_private": include_private,
            "joiners": TOKEN_JOINERS,
            "blanks": " " * len(TOKEN_JOINERS),
            "max_chars": MAX_INDEXED_CHARS,
            "cap": CANDIDATE_CAP,
        }
        params.update({f"t{i}": term for i, term in enumerate(terms)})
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(_search_sql(len(terms))), params).mappings().all()
        if not rows:
            return PastConversationSearch(turns=[], searched_conversations=0, searched_turns=0)
        head = rows[0]
        total = int(head["total"] or 0)
        conversations = int(head["conversations"] or 0)
        candidates = [row for row in rows if row["message_id"] is not None]
        if not candidates:
            return PastConversationSearch(turns=[], searched_conversations=conversations, searched_turns=total)
        documents = [bm25.tokens(row["content"] or "") for row in candidates]
        chars = sum(len(row["content"] or "") for row in candidates) or 1
        average = float(head["avg_chars"] or 0) * sum(len(d) for d in documents) / chars
        frequency = {term: int(head[f"df{i}"] or 0) for i, term in enumerate(terms)}
        scored = bm25.scores(documents, terms, total=total, frequency=frequency, average_length=average or None)
        ranked = sorted(
            (pair for pair in zip(scored, candidates) if pair[0] > 0),
            key=lambda pair: (-pair[0], -pair[1]["created_at"].timestamp()),
        )[:k]
        return PastConversationSearch(
            turns=[
                PastTurn(
                    conversation_id=row["session_id"],
                    conversation_title=row["title"],
                    message_id=row["message_id"],
                    role=row["role"],
                    created_at=row["created_at"],
                    text=row["content"] or "",
                    score=round(score, 4),
                )
                for score, row in ranked
            ],
            searched_conversations=conversations,
            searched_turns=total,
        )
