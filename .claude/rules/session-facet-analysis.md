---
paths: ["src/session_analysis/**", "services/session_processors/**", "app/worker/kinds_session_*.py", "app/api/admin_session_analysis.py", "services/scheduler/__main__.py", "src/repositories/session_facets*.py", "src/repositories/session_topics*.py", "src/repositories/session_facet_embeddings_pg.py", "app/api/admin_sessions.py"]
---

# Session analysis (conversation facet extraction)

`src/session_analysis/` is a pure core (no DB/HTTP/LLM client) that turns one
conversation — from either corpus, chat (web/Slack/Telegram/agent API) or
uploaded analyst JSONL — into a fixed set of PII-free facets: task category,
outcome, and a success verdict. Two thin drivers
(`services/session_processors/facets.py`,
`app/worker/kinds_session_facets.py`) map their corpus onto the shared
`ConversationRecord` input and call one shared `extract_facets`, which is
what keeps the two corpora from drifting apart on what a facet means. The
success verdict is never just the model's own opinion: `reconcile.py` runs
seven ordered rules — explicit user feedback outranks an agent run's reported
external outcome (its PR merged/closed/reverted), which outranks a recorded
error, which outranks everything inferred from the transcript — and stores which rule won
on every row, so a surprising verdict is always traceable. Storage
(`session_facets`, Postgres-only under the A3 ratchet) is cached on
`(source, thread_id, conversation_end, prompt_version)` so a conversation is billed one LLM
call only when it actually changes; on by default, with
`session_analysis.enabled` as its kill switch. A second increment layers leaf-topic clustering
on top, in four more Postgres-only tables (migration `0146`): an hourly
`session-topics-assign` LIGHT-lane job embeds distilled facet text (never raw
transcripts) and assigns it to the active KMeans run. It job-chains a
`session-topics-fit` refit under a fixed idempotency key, rather than cron,
when the run goes stale or drifts, and both are gated separately
(`session_analysis.clustering.enabled`) behind the `agnes[embeddings]` extra
(the `-rich` image) for the embedding model and scikit-learn. Full reference:
[`docs/session-analysis.md`](../../docs/session-analysis.md).
