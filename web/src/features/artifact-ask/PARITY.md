# /artifacts/{artifact_id}/ask feature parity: Jinja → React

Source: `app/web/router.py` `artifact_ask_page` and `app/web/templates/artifact_ask.html`. Applies D10 (no control
dropped). Tick `[x]` when the React head covers the row; a deliberate difference says "(decided: …)".

## Server behaviour (stays on the server)

- [x] Artifacts off → 302 to `/` — `artifact_ask_page` (React: the `artifacts` guard; the named redirect returns nothing while artifacts are off)
- [x] Unreadable artifact, unknown ref, or a `v` that names no published version → the ordinary 404, never 403 or a redirect — `artifact_ask_target` (React: entity `artifact_ask` runs the same function; the API returns the same 404)
- [x] A public link opens by the CURRENT share id only — `resolve_agent_artifact` + `agent_read_level` (shared)
- [x] Askable artifact → 302 to `/chat?artifact=<ref>&ask=1[&v=N]`, on DuckDB to `/chat?artifact=<ref>` — `artifact_ask_redirect` (React: the shell's named redirect `artifact_ask`, before anything renders)
- [x] Anonymous → sign in — `get_current_user` (shared shell dependency)

## Refusal page

- [x] Browser title "Ask {brand} — {title} — {INSTANCE_NAME}" (React: `document.title`)
- [x] "← Back to the artifact" link to `back_url` (React: `PageHeader` back link; decided: the arrow is the header's icon)
- [x] Heading "Ask {brand}" and the artifact title beside it (React: header title and subtitle)
- [x] "Ask {brand} is not enabled for this artifact." (React: `StateView` title)
- [x] "An Editor turns it on in the artifact's _Ask {brand}_ panel once the instance offers it."
- [x] Primary "Back to the artifact" → `back_url`: `/artifacts/{id}` with a level of one's own, else the reader link, else `/artifacts` — `artifact_ask_refusal` (shared; React reads it from `GET /api/artifacts/{ref}/ask-context`)
- [x] Secondary "Discuss in {brand}" → `/chat?artifact=<share id>` only when the caller may start a chat — `artifact_ask_refusal` (shared)
- [x] Page CSS `.ask-*` inline styles (n/a: D17, the React head uses `PageHeader` and `StateView`)
