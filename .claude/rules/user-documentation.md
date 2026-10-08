---
paths: ["app/user_docs/**"]
---

# User documentation (`app/user_docs/`)

The end-user guide ships inside the image and is served by every instance at
`/documentation`, `GET /api/documentation[/{slug}]`, `agnes docs list|show`
and the MCP tools `documentation_search`/`documentation_get` — the last is
how the chat agent answers "how do I…?". Pages are Markdown with front
matter; a page behind a switch declares `requires:` and disappears with its
feature, `{{ brand }}` follows the instance's branding, and no page gives
directions by screen position (navigation differs per instance) — it names
the page and links its path. **A user-visible change updates its page in the
same PR** (CONTRIBUTING.md sync-map). The pages live under `app/`, not
`docs/`, because `.dockerignore` drops `docs/` from the image. Rules:
[`docs/user-documentation.md`](../../docs/user-documentation.md).
