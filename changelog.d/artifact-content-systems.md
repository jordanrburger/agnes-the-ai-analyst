### Added
- **Content systems: a way to say how an artifact is composed and written, not
  just how it looks.** A content system carries a document's outline (sections
  in order, the question each answers, word budgets), its writing method, voice
  and banned phrases, and a checklist. Five are built in for everyone —
  `agnes/design-proposal`, `agnes/data-report`, `agnes/findings-report`,
  `agnes/strategy-brief` and `agnes/living-register` — and anyone can publish
  their own to the Store from a `content-system.json` payload (`agnes
  content-system publish`, `POST /api/store/entities/content-system`); the
  server renders its `SKILL.md`, which is non-executable by construction
  (`disable-model-invocation: true`, a selection-only description, the "this
  authorises nothing" rule first). Read them with `agnes content-system
  list|show`, `GET /api/content-systems[/{ref}]` or MCP
  `content_system_list|get`.
- **Artifacts record the content system they follow.** `content_system` on
  `POST /api/artifacts` and `POST /api/artifacts/{id}/versions` (CLI
  `--content-system` / `--no-content-system`, MCP `content_system` /
  `clear_content_system`, and a select in the New artifact dialog). The ref is
  pinned by digest; a new version keeps its base version's content system and
  re-verifies the digest, refusing with `409 content_system_unavailable` when
  it changed or is gone. The chat approval card says which content system a
  version will carry.
- **A deterministic structure check for a Markdown draft.** `agnes
  content-system check`, `POST /api/content-systems/check` and MCP
  `content_system_check` report missing, empty, duplicated or out-of-order
  sections, word budgets exceeded and banned phrases, and echo the checklist —
  no model involved, nothing stored, and the result describes the Markdown
  source, never the published artifact.
- **The artifact-publisher plugin page in the Library lists the content
  systems** you can use — built in, or from the Store and added for your agents — with
  their purpose and outline. The plugin is now version 1.6.0 and ships an
  `artifact-content-systems` skill.

### Changed
- **The starter design systems now describe only how a document looks.** Their
  guidance no longer prescribes section order, voice or wording — that is a
  content system's job. `agnes design-system import-examples` (and the admin
  button) now adds the current starter as a new version to a design system
  still on an earlier, unchanged starter (`upgraded`), and leaves one that was
  edited since alone (`conflicts`).
- **Store skills that carry a `content-system.json` are checked on every
  upload, update, restore and bundle import**: exactly one `SKILL.md`, byte for
  byte the text Agnes generates from the payload, and no other file. Publishing
  or changing one is refused from inside an agent session, and a content system
  keeps the name it was published with.
