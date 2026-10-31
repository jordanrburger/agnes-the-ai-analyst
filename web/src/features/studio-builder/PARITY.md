# /admin/studio/{domain} parity: Jinja → React

The React head (`web/src/routes/admin/studio/$domain.tsx`) serves the page (`spa: true`, `legacy: false`); the Jinja twin was deleted in TEAG-499. Each row is a user-visible behaviour of the former `admin_studio.html` + `studio.js`; `[x]` means the React head covers it, "(decided: …)" marks a deliberate difference.

## Route

- [x] Signed-in users only; Studio off → feature-off page in the new look, else redirect home (React: the `studio` guard; the Jinja redirect is now 302 like the SPA guard, was 307)
- [x] `/_legacy/admin/studio/{domain}` twin for the role-parity gate while staged; deleted in TEAG-499 after the flip
- [x] Unknown domain → 404 `unknown studio domain` (React: entity `studio_domain`; in-page "does not exist" state from `GET /api/studio/domains/{slug}` 404)
- [x] All domains from `app/web/studio.py`: data-package, mcp, marketplace, corporate-memory, semantic-layer, skill, agent (React: `GET /api/studio/domains/{slug}`)
- [x] Browser title "{domain title} — {brand} Studio" (React: `document.title` set once the domain loads)

## Header

- [x] Eyebrow "{brand} Studio · AI-assisted", domain title, domain subtitle + grounding sentence; Assistant header ("Assistant", profile chip, "Grounding in your instance — catalog, metrics, existing items.") opens the chat intro
- [x] Steps Draft → Review/Submit → Publish/Approval by authority (React: numbered config sections 1 Draft, 2 Review (admin) / Submit, 3 Publish (admin) / Approval; the outcome note sits in step 3)
- [x] Back link to `/admin/studio` (React only; the Jinja page relies on the rail)

## Draft

- [x] "Fill in the details … create directly / submit for an admin to review" by authority
- [x] One field per domain field: text, textarea, select (with the empty "None" option for categories); required fields marked `*`; placeholders
- [x] "Validated against your live catalog before anything ships."
- [x] Leave warning while the draft has unsaved input (React only)

## Assistant

- [x] Chat session opened on load with the domain's profile (`POST /api/chat/sessions {surface: web, profile}`), WebSocket `user_msg` frames
- [x] Replies from `token` frames; `error` frames shown as the turn's error
- [x] Session refused 401/403 → "isn't available on your account … cloud-chat feature"; other failures → "could not be reached (the server answered N) — not about your permissions"; both add that the form still works
- [x] Placeholder "e.g. a finance package for controlling"; empty-state hint about tables, metrics, starting point; profile slug shown
- [x] Token-by-token streaming (React: `token` frames feed `useBuilderConversation`'s `stream`, shown as the assistant's bubble while the reply arrives; TEAG-1058)

## Actions

- [x] Admin, moderated domain: "Create" posts to the domain endpoint; "Created: {id}" + toast (id from `id`, `slug`, `model.slug`, `model.id`, then the slug or name typed)
- [x] Non-admin, moderated domain: "Submit for approval" posts `/api/studio/suggestions`; "Submitted for approval: {id}" + toast; note "An admin reviews your submission before it goes live."
- [x] `submit_directly` domains (skill, agent): "Publish" posts `/api/store/entities/from-markdown` with `type` = domain for everyone; note about the store's automated review
- [x] Skill: first click is an advisory dry run showing "Advisory lint — these don't block publishing" findings (severity, message, Guideline link) or "No advisory findings — looks good."; button becomes "Publish anyway"; a failed dry run says "Advisory check unavailable — publish anyway." and never blocks
- [x] Double-submit guarded while a request runs
- [x] Skill lint gate kept across edits (decided: an edit after the dry run resets it, so "Publish anyway" never publishes a draft the shown findings don't describe; an edit after a successful action re-arms the leave warning)
- [x] Stop on an assistant reply (React only: sends `cancel` and drops the stopped turn's remaining frames)
- [x] Failures shown as "Failed: {detail}"
- [x] Missing required input → "Fill in the required fields" (decided: names the fields, and checks every required field instead of only name/slug/document)
