# Runbook: why does the desktop client answer better than web chat?

**Symptom.** Users report the native desktop client gives noticeably better
answers than the web chat for the same question on the same instance.

**Hypothesis.** The two clients do not run the same agent. The desktop client
drives the CLI (`agnes chat --agent <slug> --once --json`), so every turn
carries an **agent profile** (system prompt, pinned model, scope, memory). The
web chat's default surface posts **no `agent_slug`** — see the comment at
`app/web/static/js/chat.js:113` and the guard at `:3961`
(`if (agentSlug) body.agent_slug = agentSlug;`) — so it runs the instance-wide
default configuration. If that is the whole difference, the fix is a chat
default, not a rewrite.

This runbook measures it instead of arguing about it. Postgres app-state only
(`llm_calls` is Postgres-only under the A3 ratchet).

## 1. Produce two comparable turns

1. Pick one question with a checkable answer (a metric from the catalog).
2. Ask it once from the desktop client and once from the web chat within a few
   minutes of each other, as the **same user**.
3. Note both approximate timestamps.

## 2. Find the two turns in the ledger

```sql
SELECT created_at, workload, purpose, session_id, turn_id, agent_id,
       model_requested, model_response, input_tokens, output_tokens,
       cache_read_tokens, cost_usd, latency_ms
FROM llm_calls
WHERE user_id = '<user id>'
  AND created_at BETWEEN '<t0>' AND '<t1>'
ORDER BY created_at;
```

Each user-visible turn is one `turn_id`; a turn may span several rows (tool
calls). Group them:

```sql
SELECT turn_id, min(created_at) AS started, max(agent_id) AS agent_id,
       max(workload) AS workload, count(*) AS calls,
       sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
       sum(cache_read_tokens) AS cache_read_tokens, sum(cost_usd) AS cost_usd,
       max(model_response) AS model
FROM llm_calls
WHERE user_id = '<user id>' AND created_at BETWEEN '<t0>' AND '<t1>'
GROUP BY turn_id ORDER BY started;
```

## 3. Read the difference

| Column | Desktop turn | Web turn | Meaning if they differ |
|---|---|---|---|
| `agent_id` | set | `NULL` | **Hypothesis confirmed**: web ran without an agent profile. |
| `model_response` | e.g. a larger model | a smaller one | the agent pins a different model — part of the same cause |
| `input_tokens` (first row) | larger | smaller | the agent's system prompt / memory / skills are in play |
| `calls` | more | fewer | the agent used tools (catalog lookup, SQL) the plain chat did not |
| `cache_read_tokens` | > 0 | 0 | the agent's prompt is cached — cheaper, not smarter |

If `agent_id` is set on both, compare the two agents' definitions
(`GET /api/v1/agents/{slug}`) — prompt, `model`, `scope`, `memory_write_mode`.

## 4. Confirm from the web side

In the browser, open the web chat, DevTools → Network, send a message, and
inspect the WebSocket frame or POST body: with the default surface there is no
`agent_slug` key. Now open the same chat with an agent selected (the agent
picker sets `agentSlug`) and repeat — the body carries `agent_slug` and the
ledger row gets `agent_id`.

## 5. Decide

- **`agent_id` is the only difference** → product decision: give the web chat
  a configured default agent (`instance.yaml`, the same profile the desktop
  uses) so both clients share one brain. No frontend rewrite is involved; the
  SPA chat (Phase 5) simply inherits the default.
- **Same agent, different model** → the desktop pins a model the web default
  does not; align `model` on the agent or the default.
- **Same agent, same model, still worse** → the gap is in the client
  (rendering of tool results, truncation, streaming). Capture both transcripts
  and file it with the two `turn_id`s.

Record the outcome in the tracker issue for the desktop/web gap and link the
two `turn_id`s — they are the evidence.
