### Added
- **A "Questions to suggest" field in the data-package builder** — the first
  place in the product where a package's `example_questions` can be written.
  They are what the chat landing offers under the composer, and until now the
  only writers were `POST`/`PUT /api/data-packages`: every instance that had
  not scripted against the API had none, on every package. One question per
  line, the save endpoint's own caps checked before the request so a long paste
  comes back as a sentence rather than a 422, and an emptied box clears them.
  The builder's conversation can propose a set into the field for the admin to
  edit or delete before saving, under the landing's own rule — a question may
  only be suggested if it can be answered from the draft's tables alone, and an
  empty list is a good answer.
- **Suggested questions derived from the canonical metric definitions**, for the
  instances (most of them) where nobody has authored one. A definition declares
  a grain, a time column and the dimensions it is valid to cut by, which is
  enough for a question about the number rather than about the word: "How has
  Monthly Recurring Revenue changed over the last 12 months?", "How does it
  break down by plan type?". The window follows the declared grain, breakdowns
  come only from the declared dimensions, and an unrecognised grain is not
  guessed at. One question per metric per pass, so four metrics give four
  different numbers rather than four angles on the first.

### Changed
- **A scoped agent gets the derived questions too.** The fallback built from
  the canonical metric definitions was wired only to the plain chat, so an
  agent pointed at readable data on an instance with metrics over it still said
  "No suggested questions for this data" — a dead end the product could fill.
  It now derives from the metrics defined over the agent's *own* tables, gated
  by what that agent can reach rather than by what the caller can. An authored
  question always wins: derivation runs only when nobody wrote one. The four
  states that genuinely cannot be answered — no tables, deleted data, a source
  that cannot authenticate, no access — still offer nothing, because the rule
  is never to suggest what the agent cannot complete.
- **An agent's authored questions are no longer decided by a read cap.** The
  landing resolved the first 24 of an agent's knowledge items, so an agent
  pointed at twenty-five data packages whose only authored question lived on
  the twenty-fifth reported that nobody had written one — while the plain chat,
  which walks every package, offered that very question on the same instance.
  One page, two answers about one package.
- **The chat landing is now a deliberate empty state per agent**, built as one
  centred composition around the Agnes orb: the orb, then the agent's name as
  the page's heading, its description, what it can reach, the composer, and its
  own suggested questions. It had been a single left-aligned column that told a
  returning reader nothing about who was answering. A white-labelled instance
  gets its own mark in that slot.
- **The agent's name IS the switcher.** One element answers "who am I talking
  to" and "how do I change that", instead of a small outlined chip under the
  composer, detached from the thing it named. Switching recomposes the page
  rather than blinking between two layouts, and agents that cannot answer from
  data right now are marked in the list — so picking one is not how you find
  that out.
- **Picking an agent no longer spends a session.** It used to POST one per
  click, so trying three agents cost three sessions in a few seconds and the
  concurrency cap refused the third. The choice is held and bound to the session
  the first message creates; `chat_sessions.agent_id` is still written exactly
  once.
- **A suggested question is offered only when the selected agent can actually
  complete it.** Four gates, all server-side: the source still resolves, the
  agent can reach it under the authority the runtime enforces (its owner's
  group grants intersected with their effective stack, with no admin
  short-circuit), the data behind it is readable, and the instance has the
  capability the question implies. An instance with a lapsed credential no
  longer offers confident questions about data it cannot open.
- **The line under an agent says which empty this is.** "Nothing assigned yet",
  "the data it was given no longer exists", "it has nothing in it yet", "Agnes
  can't sign in to that source right now", "you no longer have access", and
  "this agent can't reach X, though you can" are six different situations that
  all produced no suggestions, and the reader could not tell them apart. Each
  now offers the one action that audience can take — an admin gets the source
  page, an owner gets their agent's data picker, and nobody is pointed at a page
  they cannot act on.
- **Clicking a suggested question sends it.** The one exception is a question
  whose author left a `{{blank}}` in it, which prefills the composer with the
  blank selected. A click that cannot start a conversation now says so inline,
  with a retry, where the reader is looking.
- Suggestions render as a quiet single column on the composer's own left edge —
  no card border, no fill, provenance trailing on the same line — rather than a
  grid of bordered boxes competing with the composer above them. The in-answer
  follow-up chips keep their box.
- Members on an instance with nothing connected for them are told so, instead of
  being shown the ordinary landing.

### Fixed
- **A suggestion now owes query access, not just a grant.** Under classic stack
  membership an "available" data-package grant confers nothing until the reader
  subscribes, and the landing read raw grants — so it published the authored
  questions of a package whose tables were still outside the reader's effective
  stack, to somebody whose query would be refused. The same gate also now
  carries connection readiness into the metric fallback, which had been
  offering questions over sources that cannot authenticate while the authored
  question from that very package was withheld for exactly that reason.
- **A credential named inside a connection's `config` now counts.** Readiness
  read only the `token_env` column, so a SharePoint certificate or a Snowflake
  key pair — both `*_env` keys in `config` — read as no credential at all, and
  a working source had its packages' questions withheld. On an instance where
  every source authenticates that way, that withheld the whole row.
- **A delegated grant no longer outlives its granter's access.** Only a distinct
  admin's grant to someone else's agent is unconditioned; every other granter's
  scope row survives only while that person can still reach the item, which is
  what the runtime enforces. The landing accepted any distinct granter, so a
  colleague who granted a package and later lost it left the agent offering
  questions the turn refuses.
- The chat landing had no `<h1>`: its title was an `<h2>`, so the page's first
  screen announced no heading level to a screen reader or to search.
- The landing's own "See how {brand} works" link started a session it then
  abandoned, spending one against the concurrency cap on every click.
- A failed send raised both the status pill and an inline failure, in different
  words, both quoting a raw HTTP status. The inline one — which carries the
  retry, and sits where the reader is looking — is the only one now.

### Removed
- The client-side suggestion builder, its empty fallback, and the static admin
  task array. The client no longer derives, filters or ranks anything; only the
  server can see grants, readiness, the tool floor and the reader's authority.
- The admin's four governance suggestions ("Who has access to which data?" and
  its siblings). They are answerable now, but answerable was never the whole
  test: this is the landing page of a data-analysis product, and a governance
  chore is not what its four slots should ask on behalf of someone who came to
  ask about their business. The access picture is at `/admin/access`.
- The "Suggested for you" heading, the "No suggested actions yet" panel (a dead
  end for members, who cannot connect a source), and the trust caption.

### Internal
- `scripts/seed_chat_landing_states.py` builds one agent per state the chat
  landing can resolve — ready, unauthored, empty scope, deleted scope, dead
  source, uninheritable grant, narrowed-to-tables, and the 25-package case the
  resolution cap has to clear. Most of those need a specific shape of registry
  row to exist at all, so reviewing them used to mean hand-building eight
  fixtures. Goes through the repository factories and, for the wipe, the
  active backend's own engine, so it seeds DuckDB or Postgres alike and
  converges on re-run. Refuses to run outside `LOCAL_DEV_MODE` without
  `--yes`.
