# Mandates: setting them up, writing the task, editing

## What a mandate holds

An amount in USD, a free-text **task**, an expiry, an optional per-purchase
cap, and optionally a period (`none` or `monthly`) or one chat session. It
belongs to one agent and one funding person. At most one standing mandate per
agent and person. Revoking stops new purchases; a payment already signed still
completes.

## Only a person changes it

- Web: Agents, the agent, Spending section.
- CLI: `agnes wallet mandate create --agent <agent-id> --amount 5 --task "..."
  --expires-in-days 7 [--cap 1] [--period monthly] [--session <id>]`, `agnes
  wallet mandate list`, `agnes wallet mandate revoke <id>`. These need the
  person's own full-surface token (never the stack-scoped login token).
- Never ask for a token in chat, never run these for the user with a token
  found in the environment, never script creation, edit or revoke.

## Editing a mandate

`agnes wallet mandate update <id> [--task ...] [--amount ...] [--cap ... | --no-cap]
[--expires-in-days N] [--expected-revision N]` changes the task, amount,
per-purchase cap or expiry of an active mandate, with the same person-only token
as create; the web builder's Edit action does the same. A purchase signed before
the edit is unaffected, and the next purchase is checked against the new task.
The server refuses an edit when the mandate changed since it was read
(`mandate_revision_conflict`: reload and edit again), when a purchase on it is
being paid (`purchase_in_flight`: retry in a moment), when the new amount is
below what is already spent or on its way to being paid (`amount_below_usage`),
and when the task is interface text rather than a task (`task_is_placeholder`).
Describe this to the user; do not run it for them.

## Writing a good task

The task is what the purchase check reads. It should name what is bought, from
whom, and why. A label or a question ("task", "what is this for?") authorizes
nothing and is refused as `mandate_task_not_actionable`.

- Weak: `research`
- Good: `Buy hourly weather forecast data for Prague from the weather API at
  api.example.com so the energy-demand notebook can be refreshed this week.`

Name the kind of good and the merchant when known; a project name alone is not
a good. The agent's per-purchase `purpose` should honestly say how that buy
serves the task, in the task's terms; it is judged against the task, so a
purchase the task does not describe is refused as `intent_rejected`.
