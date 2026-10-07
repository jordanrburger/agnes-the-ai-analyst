# Runbook: why does the desktop client answer better than web chat?

**Symptom.** Users report the native desktop client gives noticeably better
answers than the web chat for the same question on the same instance.

**Hypothesis.** The two clients do not run the same agent. The desktop client
drives the CLI (`agnes chat --agent <slug> --once --json`), so every turn
carries a **named agent profile** (system prompt, pinned model, scope, memory).
The web chat's default surface posts **no `agent_slug`** — see the comment at
`app/web/static/js/chat.js:113` and the guard at `:3961`
(`if (agentSlug) body.agent_slug = agentSlug;`) — so the server falls back to
the caller's own default agent (`app/api/chat.py::_resolve_agent_id` →
`agents_repo().get_or_create_default(user_id)`), a per-user row seeded on first
touch. Both turns therefore run *an* agent; the question is whether they run
the **same** one, and if so what else differs. If the whole gap is which agent
answers, the fix is a chat default, not a rewrite.

This runbook measures it instead of arguing about it. Postgres app-state only
(`llm_calls` is Postgres-only under the A3 ratchet).

## 1. Produce two comparable turns

1. Pick one question with a checkable answer (a metric from the catalog).
2. Ask it once from the desktop client and once from the web chat within a few
   minutes of each other, as the **same user**.
3. Note both approximate timestamps.

## 2. Find the two turns in the ledger

Per-row view — every LLM call in the window, in order:

```sql
SELECT created_at, workload, purpose, session_id, turn_id, agent_id,
       model_requested, model_response, input_tokens, output_tokens,
       cache_read_tokens, cache_creation_tokens, cost_usd, latency_ms
FROM llm_calls
WHERE user_id = '<user id>'
  AND created_at BETWEEN '<t0>' AND '<t1>'
ORDER BY created_at;
```

`workload` already labels the surface: a web/Slack/Telegram chat turn is
`chat`, a session opened through the agent API — which is what the CLI and the
desktop client use — is `agent_api` (`app/chat/turn_context.py::workload_for_surface`).
Anything else in the window (`auto_title`, `readiness`, ingest jobs, …) is
background work, not your two turns.

Each user-visible turn is one `turn_id`; a turn may span several rows (tool
calls). Group them — restricted to the two conversational workloads, and to
rows that actually carry a `turn_id`, because `turn_id` is nullable and
`GROUP BY` would otherwise collapse every unattributed row in the window into
one fictitious "turn":

```sql
SELECT turn_id, min(created_at) AS started, max(agent_id) AS agent_id,
       max(workload) AS workload, count(*) AS calls,
       sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
       sum(cache_read_tokens) AS cache_read_tokens,
       sum(cache_creation_tokens) AS cache_creation_tokens,
       sum(cost_usd) AS cost_usd,
       max(model_requested) AS model_requested, max(model_response) AS model_response
FROM llm_calls
WHERE user_id = '<user id>'
  AND created_at BETWEEN '<t0>' AND '<t1>'
  AND workload IN ('chat', 'agent_api')
  AND turn_id IS NOT NULL
GROUP BY turn_id ORDER BY started;
```

If one of the two turns does not show up here, re-run the per-row query without
the filters: a conversational row with a NULL `turn_id` is itself a finding
(the turn was not attributed), and you would want that fixed before reading
anything else into the comparison.

## 3. Read the difference

| Column | Desktop turn | Web turn | Meaning if they differ |
|---|---|---|---|
| `agent_id` | the named agent's id | the caller's default agent's id | **Hypothesis confirmed**: the two clients ran different agents. Both are non-NULL — a difference, not an absence. |
| `model_requested` | e.g. a larger model | a smaller one | a *lead*, not a verdict: the two turns asked for different models. `model_response` is what upstream answered with — a provider alias or fallback can make it differ from the request on both sides — so read `model_requested`, then confirm against the agents' own `model` field (step 4) before calling a pin the cause. |
| `input_tokens` + `cache_read_tokens` + `cache_creation_tokens` (per-row query, first row of the turn) | larger | smaller | the agent's system prompt / memory / skills are in play. Compare the SUM of the three: a warm turn bills its cached prefix to the cache columns, so `input_tokens` alone makes the repeated turn look smaller than an identical cold one and reverses the finding. Read this from the per-row query in §2, not from the grouped rollup — the rollup sums the whole turn, where later rows carry the accumulated transcript. |
| `calls` | more | fewer | more round trips to the model — often tools, but the ledger cannot say so: one completion can carry several tool calls and a completion can use none. Treat it as a prompt to look at the turn's transcript or its exported spans, which name the tools. |
| `cache_read_tokens` | > 0 | 0 | the agent's prompt is cached — cheaper, not smarter |

If `agent_id` **differs**, compare the two agents' definitions
(`GET /api/v1/agents/{agent_id}` — the route takes the agent's id, which is
exactly what the ledger gives you, not its slug): prompt, `model`, `scope`,
`memory_write_mode`. That `model` field is the pin; the ledger's two model
columns only record what was asked for and what came back. If the two ids are the **same**, the agent profile is not
the cause and the rest of the table is where the answer is.

## 4. Confirm from the web side

In the browser, open the web chat, DevTools → Network, send a message, and
inspect the WebSocket frame or POST body: with the default surface there is no
`agent_slug` key, and the ledger row still carries the `agent_id` the server
resolved for you. Now open the same chat with an agent selected (the agent
picker sets `agentSlug`) and repeat — the body carries `agent_slug` and the
ledger row's `agent_id` changes to that agent's.

## 5. Decide

- **The agents differ** → product decision: point the web chat at the same
  profile the desktop uses. There is no instance-wide "default agent" setting —
  the default is the caller's own agent row, so the remediation is either to
  bring that row's definition up to the desktop profile (`/agents` builder, or
  `PUT /api/v1/agents/{agent_id}`) or to have the web chat's default surface
  select the named agent explicitly. No frontend rewrite is involved; the SPA
  chat (Phase 5) inherits whichever default is chosen.
- **Same agent, different model** → the desktop pins a model the web default
  does not; align `model` on the agent or the default.
- **Same agent, same model, still worse** → the two turns ran the same profile,
  which narrows the cause but does not yet place it in the client. Rule out the
  server-side differences first: the surfaces do not assemble a turn
  identically (system-prompt composition, which tools and skills are mounted,
  what history and attached data go into the context). Compare the two turns'
  first-row prompt size and `calls` again, and — with
  `observability.content_export` on — the exported spans. Prompt size is
  `input_tokens + cache_read_tokens + cache_creation_tokens`, never
  `input_tokens` alone: a warm turn bills its cached prefix to the cache
  columns, so two turns carrying the very same context read as far apart
  here unless you add the three up. The two turns are two workloads (§2), and `workloads` is an **allowlist**: a list naming only `chat`
  or only `agent_api` exports the other side's spans with sizes and token counts
  but no text, which reads exactly like a client that sent nothing. For this
  comparison leave `workloads` empty (every workload) or name both. Only once
  those match is the gap in the client itself (rendering of tool results,
  truncation, streaming). Capture both transcripts and file it with the two
  `turn_id`s.

Record the outcome in the tracker issue for the desktop/web gap and link the
two `turn_id`s — they are the evidence.
