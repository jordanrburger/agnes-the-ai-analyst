# /memory/d/{slug} feature parity: Jinja → React

Checklist for flipping the memory area page (TEAG-1053, keboola/agnes-the-ai-analyst#3132). Rows name a control,
state or message of `app/web/templates/memory_domain_detail.html` or the route `memory_domain_detail`. `[x]` = covered
by the React head; "(decided: …)" marks a deliberate difference. Items render through `MemoryItemCard`, which takes
`marks` and `footer` slots so conflicts and "Settled by" can be added without touching the page.

## Route and access

- [x] 404 `memory_domain_not_found` for an unknown slug — entity `memory_domain_by_slug`
- [x] 403 `not_shared:memory domain:{slug}` for a domain the caller cannot access — entity `denied`
- [x] `memory_domain.view` telemetry with `source` (default `direct`) — `usage_repo().emit_server_event` (decided: emitted by `GET /api/memory/domains/{slug}`, which the page calls with the same `source`)
- [x] Browser title "{name} — Memory — {instance}" — `block title`

## Header

- [x] Type word "Memory", name, description, "N items" — `detail.hero`
- [x] Back link from the server: `detail_back('memory_domain')`, which follows the named destinations and the knowledge switch; "Back to library" → `/library` when opened with `?source=library` — `_back`
- [x] Keep a local copy (primary) when not in the stack — `#dom-add-btn` (decided: a toast reports the outcome instead of a reload)
- [x] Remove local copy in the ⋯ menu when in the stack and not Automatic — `#dom-remove-btn`
- [x] Ask Agnes → `/chat?q=Tell me what you know about {name} from our corporate memory.` — `detail.ask_agnes`
- [x] Domain icon and colour on the hero tile — `detail.hero(color, icon)` (decided: the memory kind tile, D42 one colour per kind)

## Items in this domain

- [x] One card per item: title (or "Untitled"), Disputed mark, content with line breaks, "Revision N" — `.memory-item`
- [x] Empty: "No items in this domain yet. Items show up here once a reviewed proposal adds one to this domain." — `detail.empty`

## Rail

- [x] Items count, or "None yet" — `side_rows`
- [x] Availability: "Automatic — always downloaded" / "Downloaded locally" / "Not downloaded", each with its note — `side_panel_open`
- [x] Classic (blue) theme's hero buttons (disabled Automatic, Remove, Download locally) — `not detail.redesign` (decided: React draws the redesign layout in every theme; the same actions are reachable)

## Both looks

- [x] Same page in the classic and new look; only the shell chrome differs
