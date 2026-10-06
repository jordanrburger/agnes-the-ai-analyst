---
status: proposed
---

# Spending Mandate is the authorization; merchants are observed, not approved

A purchase is authorized by a **Spending Mandate** a user gives an agent
(amount, task, expiry, optional per-purchase cap), funded from that user's
**Spending Allowance** that finance sets. Inside the mandate the agent may
pay any x402 merchant without human approval, including in headless runs.
The organization controls spending through allowances, a merchant
**blocklist** and freezes, and reviews after the fact; it does not keep a
merchant allowlist or approve purchases. The mandate amount is the loss the
user accepts, including loss from a misled agent. Only a person can create,
widen or revoke a mandate or an allowance: the routes accept an interactive
session or that person's own full-surface personal token (so finance can
work from the CLI), and refuse agent tokens, restricted agent and session
principals, stack-surface credentials and any identity the sandbox broker
replays. They are not exposed as MCP tools.

The person who funds a purchase is the run's human caller: the user who
owns the chat session, or the owner of the schedule or trigger that started
a headless run. A mandate is found by agent, session and that funding
user, so one shared agent can hold mandates from several users without
ever spending one user's money on another user's run. There is at most one
active standing mandate per agent and funding user. Revoking a mandate
stops future authorizations; an authorization already signed runs to its
chain outcome. A wallet freeze, a user freeze or the `wallet` switch going
off goes further: Agnes stops re-sending signed authorizations to the
merchant as well, and only the chain decides whether one already delivered
settles.

A person may also **edit** their own active mandate - its task, amount,
per-purchase cap and expiry, widening or narrowing - through the same gate as
creating one (`PATCH /api/v1/wallet/mandates/{id}`: an interactive session or
the person's own full-surface token, never an agent, stack-surface, sandbox or
MCP caller). The funding person, agent, session, wallet and period never
change. Because the intent check and the reservation are separate steps, an
edit is fenced by a monotonic `revision` on the mandate: the editor must name
the revision they read, the edit is refused while any purchase on the mandate
is `reserved`, locks follow the reservation order (wallet, allowance, mandate),
and a reservation carries the revision its intent check used and is refused
(`mandate_changed`) when the mandate has moved since, so an authorization
judged against the old task or cap can never be signed under the new one.
Signed purchases are unaffected. The new amount may not fall below what the
mandate already settled (its lifetime, or the current month for a monthly
mandate) plus every unresolved purchase, and any widening edit re-checks the
funding person's allowance exactly as creation does. The edit is audited with
before and after limits and the revision, never the task text.

## Considered Options

- **Merchant allowlist with first-payment approval.** Rejected: it removes
  the autonomy the feature exists for (an agent told "get me a photobook
  under $100" must be able to find and pay a printer nobody registered).
- **Human approval above a threshold.** Rejected for headless runs, which
  have nobody to ask. An interactive agent may still ask in chat, but the
  wallet does not require it.
- **Reserve the full mandate amount from the allowance at grant time.**
  Rejected: allowances would be locked by idle standing mandates. Each
  purchase is checked against both the mandate remainder and the allowance
  windows instead, so the loss bound holds without pre-reservation.

## Consequences

- An agent can never widen its own mandate. Passing part of a mandate to a
  sub-run or a new agent is a later decision with its own ADR; until then a
  mandate has no children.
- Defaults protect without blocking: at most one purchase being reserved
  per mandate at a time (signed, unresolved purchases may accumulate, and
  every one of them counts against every limit),
  duplicate-intent suppression, an instance per-purchase ceiling, a
  merchant's own published limits as the per-call cap unless the user set
  one, and a separate model checking each purchase against the task. The
  merchant's manifest and the model's verdict are advisory evidence that can
  refuse a purchase; neither can authorize one.
- A new mutating surface that grants spending authority is never MCP-exposed
  and never reachable from a sandbox; `CONTRIBUTING.md` records this as a
  standing exemption.
