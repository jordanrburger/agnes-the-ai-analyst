### Changed
- **The chat landing is now an empty state PER AGENT, built around the Agnes
  orb.** It had become a single left-aligned column — nine elements hanging off
  one edge with nothing anchoring them, which reads as unstyled rather than as
  composition — and it told a returning reader nothing about who was answering.
  The page is one centred composition now: the **orb** as the focal point, with
  a halo built from the two tokens whose arc matches its own gradient
  (`--ds-kind-agent` through `--ds-primary` — the raster mark runs indigo
  `#001860` → `#4860c0` → teal `#189090`); the **agent's name** directly under
  it as the page's `h1`; its **description**; what it **can reach**; then the
  composer; then its starters. A centred axis only works when something SHAPED
  sits on it, which is what the previous pass was missing and why left-aligning
  everything did not fix it either.
- **The agent's name IS the switcher.** One element answers "who am I talking
  to" and "how do I change that", instead of a small outlined chip under the
  composer, detached from the thing it named. It could only be small before
  because of what it did — see the next bullet.
- **Picking an agent no longer spends a session.** It called `newChat(slug)` — a
  POST, immediately, per click — so the one obvious thing to do with an agent
  picker (try three, see which fits) cost three sessions in about four seconds
  and the concurrency cap refused the third. The choice is held and bound to the
  session the FIRST MESSAGE creates (`ensureWsReady` already created it lazily),
  so browsing is free and `chat_sessions.agent_id` is still written exactly once,
  at that INSERT.
- **Switching recomposes rather than blinking.** The orb and the composer hold
  still; the name, description, reach line and starters settle together. The
  content is painted synchronously and the animation is decoration on top —
  deferring the paint into `requestAnimationFrame` (which does not fire in a
  hidden tab) once left the identity saying one thing and the description
  another.
- **An agent's starters are its own.** They are the `example_questions` of the
  data packages in its scope, resolved server-side and embedded at render
  (`_chat_agent_reach`) so a switch needs no round-trip. The landing used to
  withhold suggestions from a named agent entirely, and that was right at the
  time: the only set available was computed from what the DEPLOYMENT holds and
  offered to everyone, so under an agent's name it read as that agent's own with
  nothing behind it. An agent with no named scope still falls back to that set,
  which is the honest answer for it — it reaches whatever its owner reaches, and
  the reach line says so.
- **The agent description renders for returning readers too.** The introduction
  stays first-visit-only, but who is answering is not onboarding: it is a fact
  that changes per agent, and withholding it from the people who use the product
  most left them nothing to orient against. Both audiences get the description;
  only a newcomer gets the extra context about what {brand} is for.

### Removed
- The separate "You're chatting with &lt;name&gt; agent" block and the eight CSS
  rules that existed to switch off the generic heading, lede, trust line,
  action, suggestions and tools offer whenever it appeared. It rendered only for
  a non-default agent and only before the first turn, so the page had two ways
  to say who was answering and neither said it in the ordinary case. The hero
  says it once, for every agent including the default one, so there is nothing
  left to suppress.
