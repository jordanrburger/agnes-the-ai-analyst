---
paths: ["src/llm_pricing.py", "src/observability/**", "app/chat/**", "src/chat_cost.py", "app/services/usage_stats.py", "app/api/admin_sessions.py", "app/api/broker.py", "app/api/admin_usage.py", "app/api/broker_agent_policy.py", "src/repositories/llm_calls*.py", "app/api/admin_session_analysis.py", "src/conversation_export.py", "src/repositories/graph_ingest_runs_pg.py"]
---

# LLM cost accounting (`src/llm_pricing.py`)
One model-aware, cache-aware price table is the only place token counts
become USD — input, output, cache read (0.1x input by default; a model's
row overrides it where Anthropic prices reads lower, e.g. 0.05x on Opus 5.5 and Sonnet 5.5)
and cache write (1.25x input; a 1-hour-TTL write is 2x, added by `cache_write_1h_extra_usd` for the tokens
`usage.cache_creation.ephemeral_1h_input_tokens` names, which the broker's usage parser, the ledger and the chat
runner's frames carry as `cache_creation_1h_tokens`), resolved by exact id then longest known prefix, then, with the
`llm_model_routing` switch on, an admin-set price from `ai.prices` for a model the table does not
know (never one it knows; a row priced so stores `price_key: admin:<model>`), then (for a
model that is not Claude, only where a caller asks with `external_rates=True`, which the in-process
LLM runtime's write-time records do) the bundled `genai-prices` snapshot, with an unknown
model priced at the most expensive general-purpose tier (a guardrail that
must guess should guess in the direction that stops sooner). A long-prompt
tier applies per call: `call_cost_usd` prices one call, `aggregate_cost_usd`
a sum of calls at the normal rate except the tokens its caller names as
coming from calls that crossed. Two budget
surfaces share ONE definition of a chargeable token via `budget_tokens()`:
`input + output + cache_creation`, cache reads excluded. The chat path
records all four kinds per message (`chat_messages.cache_read_tokens` /
`cache_creation_tokens`, PG-only, migration `0092`), which is what makes
`GET /api/admin/telemetry/chat-cost` (`agnes admin telemetry chat-cost`) a
measurement rather than a model — see
[`docs/observability.md`](../../docs/observability.md) → *Chat cost*. The same
message row carries the turn's LLM latency as the secret broker measured
it per completion (`llm_calls` / `llm_duration_ms` / `llm_ttfb_ms`, PG-only,
migration `0115`), summed per turn through `app/chat/turn_usage.py`. The daily
spend cap (`app/chat/manager.py` `daily_spend_usd`) is a dollar counter: each
turn adds its price at its own model and four token kinds (`frame_spend_usd`,
ledger rates, a settled routed cost as is), stored on the message as
`chat_messages.spend_usd` (PG-only, migration `0619`) so the restart re-seed
sums exactly what the counter held. Since the 2026-09-08 LLM observability design every
call — brokered or server-side — also lands as one priced row in the
Postgres-only `llm_calls` ledger (`src/observability/llm_record.py` prices
it with the same table at write time; `GET /api/admin/telemetry/llm-cost`
groups it by workload/agent/user/model/purpose), carrying the `turn_id`
that `chat_messages`, `usage_turns` and the exported spans share. Content
export (spans and the engine's relay) is governed by
`observability.content_export` in `instance.yaml`, never by an environment
variable — see `docs/observability.md` → *Content policy*.

## Every Vertex call carries a workload from the vocabulary
A call to Vertex AI goes out with an `agnes_workload` billing label (`src/llm_vertex_labels.py`),
and without one its spend cannot be attributed to a part of the application. The
chat broker passes the workload of the completion it forwards; every other caller (a server-side
Claude client, Gemini through the Vertex SDK) gets it from the bound `LlmCallContext`, so a new
server-side Vertex call runs inside `llm_context(workload=...)`. The workload is a name from
`WORKLOADS` in `src/observability/llm_context.py`. A new kind of work adds its name there and to
the list in [`docs/observability.md`](../../docs/observability.md) → *LLM call ledger* in the same
PR, and to `UNROUTED_CALL_SITES` in `connectors/llm/routing.py` when its model does not follow
`ai.routes`. No check enforces this yet, so review holds it: a workload name that is not in
`WORKLOADS`, or a new Vertex call with no workload, is a blocking finding. Known gap: completions
the broker sends to Vertex over the OpenAI-compatible wire (`app/api/broker_openai.py`) carry no
labels.
