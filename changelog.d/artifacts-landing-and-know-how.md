### Added
- **`/artifacts` now explains what artifacts are for.** When the current view
  has no artifacts, a landing page shows six everyday situations — research
  your assistant presents to you, meeting prep that becomes the deck, product
  research across its lifecycle, a shared space for a team and its agents, a
  live app on Agnes data, and watching a policy so an agent can react. Each
  has a "Try it" dialog with a ready-to-copy prompt for your assistant and a
  link to the docs (plus a walkthrough artifact, when one keyworded
  `artifacts-guide` is visible to you). A list with artifacts shows the same
  six as a compact "What can artifacts do?" strip that remembers being
  collapsed.
- **Artifacts know-how for every agent.** The built-in `artifact-publisher`
  plugin, granted to everyone, now also ships an `artifacts-assistant`
  Claude Code subagent that knows the whole feature and uses the three
  artifact skills. The reader host serves the same know-how to any agent
  runtime: `GET /skill` (one SKILL.md generated from the plugin's skills) and
  `GET /agent` (the subagent definition), both public and linked from
  `/llms.txt`, `/context`, every document's `<head>` and the `Link` header.
  See `docs/artifacts.md` → *Agents*.
