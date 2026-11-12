# Mandates: setting them up, writing the task, editing

## What a mandate holds

An amount in USD, a free-text **task**, an expiry, an optional per-purchase
cap (at most the amount), and a period: `none` (the amount is for the whole
life of the mandate) or `monthly` (usage resets on the first day of each UTC
calendar month). It belongs to one agent and one funding person, and can be
tied to one chat session.

- At most one **standing** mandate per agent and person
  (`standing_mandate_exists` otherwise). A session mandate is extra and wins
  over the standing one inside its session, even when its remaining amount is
  too small: the two are never combined. When the session mandate expires or
  is revoked, the standing one applies again, so to stop all purchases revoke
  both (or finance freezes the allowance).
- It draws on the person's Spending Allowance (daily and monthly limits set by
  finance). A person with no allowance cannot fund one (`allowance_missing`),
  nor can a frozen one (`allowance_frozen`).
- It is `active`, `revoked` or `expired`. Expired or revoked mandates stop new
  purchases; a payment already signed still completes and counts.

## Only a person changes it

- Web: Agents, the agent, Spending section (create, Edit, revoke).
- CLI: `agnes wallet mandate create --agent <agent-id> --amount 5 --task "..."
  [--expires-in-days 7] [--cap 1] [--period monthly] [--session <id>]`, `agnes
  wallet mandate list`, `agnes wallet mandate revoke <id> [--reason ...]`.
  These need the person's own full-surface token: the `agnes auth login` token
  is refused (`stack_surface_credential`), an agent token is refused
  (`agent_pat_not_allowed`), and a chat sandbox credential is refused
  (`sandbox_credential_not_allowed`).
- Never ask for a token in chat, never run these for the user with a token
  found in the environment, never script creation, edit or revoke.
- Finance managers can revoke anyone's mandate, with a reason, on the Wallet
  page. A person revoking someone else's mandate is refused
  (`finance_revocation_required`).

## Sharing a budget (agent owner)

The agent's owner can let people and groups spend from their standing mandate:
`agnes wallet mandate update <id> --spender user:<email> --spender group:<id>`
(whole list; `--no-spenders` empties it) or `--spender` on create. Only the owner
can share, only on the standing mandate of their own agent, at most 50 entries,
and each person must be able to run the agent. A person's own mandate is always
used first and an exhausted one never falls back to the shared budget; the shared
budget applies only when they have no active mandate of their own, and the result
tells them so. Spenders count against the owner's allowance and mandate. A spender
sees their own purchases and no balance (`agnes wallet funding --agent <id>` says
whose budget pays). Removing spenders alone is allowed while a purchase is being
reserved and that purchase is refused before it is signed; adding spenders, or
editing terms together with them, waits for it (`purchase_in_flight`). Writing the
list is a person-only action with no MCP tool.

## For one run

- Agent API: `POST /api/v1/agents/{slug}/responses` may carry `mandate:
  {amount_usd, task, per_purchase_cap_usd}`. It exists for that run only. The
  caller must be a person with an allowance; a refused mandate stops the run.
- A scheduled or triggered run spends the mandate of the schedule's or
  trigger's owner. A run with no agent cannot have a mandate (`agent_required`).

## Editing a mandate

`agnes wallet mandate update <id> [--task ...] [--amount ...] [--cap ... | --no-cap]
[--expires-in-days N] [--expected-revision N]` changes the task, amount,
per-purchase cap or expiry of an active mandate, with the same person-only token
as create; the web builder's Edit action does the same. The agent, period,
session and funding person cannot change: to change those, revoke and create a
new one. A purchase signed before the edit is unaffected, and the next purchase
is checked against the new task. Widening it (more money, a higher or no cap, a
later expiry, a new task) needs the allowance to exist and not be frozen.

The server refuses an edit when:

- the mandate changed since it was read (`mandate_revision_conflict`: reload and
  edit again);
- a purchase on it is being paid (`purchase_in_flight`: retry in a moment);
- the new amount is below what is already spent or on its way to being paid
  (`amount_below_usage`);
- the task is interface text rather than a task (`task_is_placeholder`);
- nothing changed (`no_changes`), the mandate is not active
  (`mandate_not_active`) or it is not the caller's (`not_mandate_owner`).

Describe this to the user; do not run it for them.

## When a mandate runs out or disappears

- **Used up** (`mandate_exhausted`): edit it to a higher amount. Creating a new
  standing one fails while the old one is active; revoke it first. A `monthly`
  mandate refills on the first of the next month (UTC).
- **Expired**: create a new one (the CLI default expiry is 7 days).
- **Gone after a wallet key change**: replacing or retiring the wallet key
  expires every active mandate on the old wallet. People must create them again.
- **Agent deleted or owner deactivated**: purchases stop being accepted
  (`wallet_requires_agent` or `caller_unresolved`) even though the mandate is
  still listed as active.

## Notices to the funding person

The funding person is told when their allowance reaches 80 % and 100 % of a
limit, and when purchased access they paid for is about to expire or expired.
They choose email for all notices, urgent only, or none (email needs the
instance to have mail set up), and can mute only the kinds listed in
`mutable_kinds` (Recent activity kinds; `notice_kind_not_mutable` otherwise):
`agnes admin wallet notice-settings [--email all|urgent|none] [--mute <kind>]
[--unmute <kind>]`, or the notification settings of the Wallet page where they
have it.

## Mandate refusal codes

| Code | Meaning |
|---|---|
| `task_required`, `task_too_long`, `task_is_placeholder` | The task is empty, over 2000 characters, or interface text |
| `invalid_amount`, `invalid_period`, `expires_in_the_past`, `invalid_field` | A value is not valid |
| `agent_not_runnable`, `chat_access_denied` | The person may not run this agent, or has no chat access |
| `session_not_owned` | The session belongs to someone else |
| `allowance_missing`, `allowance_frozen`, `wallet_frozen`, `wallet_not_provisioned` | Ask finance (allowance) or an admin (wallet) |
| `standing_mandate_exists` | Edit or revoke the existing one |
| `mandate_not_found` | Wrong id, or not visible to this person |

## Writing a good task

The task is what the purchase check reads. It should name what is bought, from
whom, and why. Interface text such as "task" is refused when the mandate is
created or edited (`task_is_placeholder`). When the instance has the purchase
check on, a task that still describes nothing to buy (a label or a question)
refuses every purchase as `mandate_task_not_actionable`. With the check off,
the agent must still keep to the task.

- Weak: `research`
- Good: `Buy hourly weather forecast data for Prague from the weather API at
  api.example.com so the energy-demand notebook can be refreshed this week.`

Name the kind of good and the merchant when known; a project name alone is not
a good. The agent's per-purchase `purpose` should honestly say how that buy
serves the task, in the task's terms; when the check is on, a purchase the
task does not describe is refused as `intent_rejected`.
