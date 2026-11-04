# /skills feature parity: Jinja → React

This checklist is the source of truth for flipping `/skills` (the Library item builder: skills,
plugins, agent templates) to React. It applies decision D10 (`.claude/rules/frontend-decisions.md`:
a migration drops no control the Jinja page has) and is tracked in
keboola/agnes-the-ai-analyst#3132 and TEAG-1036. The flip is gated on every row being ticked. Each
row names a user-visible control, state or message and where the Jinja head implements it (a
function in `app/web/templates/skills.html`, or `builder_shell.js` / `builder_preview.js`). Tick
`[x]` when the React head covers the row. Tick a deliberate difference too, and add "(decided: …)"
with the reason.

## Slice 1 — shell, configuration, drafts, check, save, edit

### Route and boot

- [x] Browser title "Builder — {instance}" — `block title`
- [x] Signed-in users only; anonymous goes to sign-in — `skills_page` `get_current_user`
- [x] `?type=agent` answers `302 /agents?view=templates` — `skills_page`
- [x] `?type=skill|plugin|agent` opens that type's builder, resuming its draft — Boot, `chooseType`
- [x] `?edit=<id>` opens a saved item for editing — Boot, `openEdit`
- [x] No `?type`/`?edit` and exactly one stored draft: resume it — Boot `resumable`
- [x] No `?type`/`?edit` and zero or several drafts: `location.replace(HOME)` — Boot
- [x] HOME is Marketplace (`named_browse_destinations`), else Plugins (`plugins_destination`), else Library — `_sk_home`
- [x] "Opening…" while an edit loads — `openEdit`
- [x] Edit load failure: advisory alert "Could not open it for editing" + message + "Open it from the Library…", and a "Back to the {HOME}" link — `openEdit` catch, `render` (no type)

### Header

- [x] Back link "{HOME label}" to HOME, straight out with no confirmation (drafts persist) — `BuilderShell.head`, `data-ag-back`
- [x] Title = draft name, else "New skill" / "New plugin" / "New agent template"; follows typing — `titleMenuHtml`, `syncPreview`
- [x] Title is the type switch: menu "Build something else", three types with icon, label and one-line "what", current marked, foot "Your {type} draft is kept — switch back any time." — `titleMenuHtml` (decided: `PageHeader` titles are text, so the switch is a dropdown badge beside the title with the same items, descriptions, head and foot)
- [x] Type menu closes on outside click and Escape; opening it parks the draft first — `typeMenuOpen` handlers (DS `DropdownMenu`)
- [x] Editing: title reads "{name} — editing", no type menu — `titleMenuHtml`
- [x] Actions (new): "Discard draft" (only when a stored draft exists), "Save draft", Check ("Check" / "Check bundle"), primary "Save to Library" — `headActionsHtml` (decided: the header rule allows one secondary, one primary and the ⋯ menu, so Save draft and Discard draft live in the ⋯ menu)
- [x] Actions (editing): "Cancel" → `/library?new=<id>`, Check, primary "Save changes" — `headActionsHtml` (decided: Cancel is in the ⋯ menu)
- [x] Actions (just saved): "Open in {HOME}" → `/library?new=<id>`, primary "Build another {type}" — `headActionsHtml` (decided: Open in {HOME} is in the ⋯ menu)
- [x] Disabled Check/Save carry the reason ("Add … first." / "This item is with the reviewer." / edit `blockedReason`) as title and aria-label — `headActionsHtml`
- [x] Busy labels on the button that started the work: "Checking…", "Saving…", "Reviewing with AI…" with aria-busy — `busy`
- [x] Save draft toasts by outcome: saved / cleared ("Nothing to save — the empty draft was cleared.") / failed (browser refused) / skipped ("Not saved — this item is with the reviewer.") — `#sk-draft`
- [x] Discard draft: confirm "Discard this {type} draft? It is only saved in this browser and cannot be recovered.", clears draft, transcript and review state, toast "Draft discarded.", `location.replace(HOME)` — `#sk-discard` (`ConfirmAction` instead of `window.confirm`)
- [x] Build another: discards the stored draft, clears banner and transcript, fresh draft of the same type — `#sk-again`

### No-review notice

- [x] Guardrails on but no review model: banner "Automated review is not available on this instance. …" with "Got it" — `noReviewHtml` (`Note` at the top of the configuration pane)
- [x] "Got it" is remembered per reader (`agnes_sk_no_review_seen_v1_<user>`) and turns the banner into a warning mark in the action row with the sentence as tooltip (focusable, aria-label) — `noReviewMarkHtml`, `markNoReviewSeen` (the header status "No automated review" with the sentence as its hint)

### Progress line (configuration pane aside)

- [x] "{known} of {required}" + "needs {blocker}" / "next: {slot}" from the per-type slot rules (skill, agent, plugin), optional category not counted — `progressHtml`, `SLOT_RULES`, `localSlots` (shown as the configuration pane's hint line)
- [x] "Ready" with tick: "nothing left to settle" / "you could still add a category" — `progressHtml`
- [x] Not-done line's tooltip lists every open slot ("Still open: …") — `progressHtml`
- [x] "With the reviewer · saving is closed until the verdict lands" while a review runs — `progressHtml`
- [x] "Saved · it is in your {Plugins|Library} — start typing to edit it" after a save — `progressHtml`
- [x] "Held · {blockedReason}" when an edit is held back — `progressHtml`
- [x] Blocker sentence names description floor, content (instructions / role definition / a .zip / at least one Library item, with counts), then the name last — `publishBlocker`

### Problems alert

- [x] Alert under the actions: "{lead} — one thing to fix / N things to fix" (count derived), or the lead alone when advisory — `alertsHtml` (`Note` list at the top of the configuration pane)
- [x] Each row: field label, headline, "Take me there" (opens the section, scrolls and focuses the field) — `alertsHtml`, `jumpTo`
- [x] Dismiss ✕ — `data-sk-dismiss` (every row's × clears the alert, as the single ✕ did)
- [x] Full hint restated under the field, field marked invalid — `fieldErrHtml`, `syncProblems`
- [x] Editing a field retires its rows (and its stale Check field rows) — `dropProblem`
- [x] Focus moves to the alert on a refused save — `fail`
- [x] Error shapes flattened: string codes (ERROR_MESSAGES), compose codes (COMPOSE_MESSAGES with specifics), validation lists, guardrail `checks` (blocking phases only, security findings by reason+file, field attribution, off-surface sentences trimmed, dedupe on field+code) — `errMessage`, `problemsFrom`, `issueField`, `trimHint`, `headline`

### Section 1 — Identity

- [x] Numbered collapsible section "Identity", sub "When someone should reach for it — and, last, what to call it.", summary = name or "Unnamed"; open by default — `stepsHtml`
- [x] Description (required) with per-type label note and placeholder; live count hint ("Needs about N…", "n of about N… refused at save", "n characters.") — `descCountHtml`
- [x] Skill only: "What it does" (optional, max 120) and "Try asking" (optional, max 200) with hints — `pitchFieldsHtml`
- [x] Category (optional) from the store taxonomy, "— none —" first — `catOptions`
- [x] Name (required, max 64, lowercase-hyphenated) with shape hint: example / error "Must start with a letter…" / "Shape looks right — availability is checked when you save." (silent while a name problem is shown) — `nameState`
- [x] Required / optional marks on labels — `REQ`, `OPT`

### Section 2 — Content (skill, agent template)

- [x] Title "Instructions" / "Role & instructions", note and sub per type, summary = words · lines — `TYPES`, `bodyStats`
- [x] Mode switch "Write it here" / "Upload a .md file" (pressed state) — never touches the body — `modeSwitchHtml`, `data-sk-mode`
- [x] Write: textarea with per-type placeholder, live count hint with "Drafted from {file}." — `bodyCountHtml`
- [x] Write: "From {file}. Editing here does not touch the file on your computer." when uploaded — `bodySectionHtml`
- [x] Write: note "Explain what it does… Under N characters is refused at save." — `bodySectionHtml`
- [x] Upload empty: drop zone ("Drop your .md file here", "Choose a file", frontmatter note, ".md, .markdown or .txt · up to 512 KB") — `dropZoneHtml`
- [x] Upload with text already written: "Your {body} is still here — n characters, untouched. … go back to writing." — `bodySectionHtml`
- [x] Skill upload: note pointing at Upload to Store (`/store/new?type=skill`) for a folder with supporting files — `bodySectionHtml`
- [x] Upload filled: file card (name, size, lines, "· edited here"), 14-line preview, Replace, Remove; note with "Edit as text" — `fileCardHtml` (decided: Replace is a drop zone under the card, since the DS has no bare file button)
- [x] File intake: refuses non-markdown, >512 KB, a .zip on a skill (SKILL_ZIP_HINT); confirm before replacing written work; fills blank name/description/category from frontmatter, name from the filename; toast "Loaded {file} — filled in …" — `takeFile`, `applyFrontmatter`, `slugFromFilename` (the replace confirmation is a `ConfirmAction`)
- [x] Remove file: confirm, clears body — `data-sk-removefile` (`ConfirmAction`)
- [x] Drop a file on the content section — `dropZoneAt`, drop handler
- [x] Dropping a file elsewhere on the page never navigates away — window drag guard

### Section 2 — Contents (plugin)

- [x] Mode switch "Pick from the Library" / "Upload a .zip"; switching keeps both sides, drops the stale Check — `pluginModeSwitchHtml`, `data-sk-psrc`
- [x] Library: picked rows (title, kind badge, description, Remove with toast), empty state "Nothing in it yet.", "+ Add from the Library", note "Each item you save … already installs on its own" — `contentsPanelHtml`
- [x] Picker modal "Add to this plugin": search across title/name/description/category, "n of N" count, rows with "+ Add"/"✓ Added", loading/error/empty copy, foot hint, closes on ✕, backdrop, Escape — `pickerHtml`, `loadPool`, `poolMatches` (decided: the shared `ResourcePicker` — tick items, then "Add N items"; items already in the plugin show as unavailable)
- [x] Max 25 items, toast at the cap — `togglePick`
- [x] Upload: zip drop zone / file card ("ready to check"), note about `.claude-plugin/plugin.json`; refuses non-zip and >10 MB; fills a blank name from the filename; toast "Attached … — run Check bundle before saving." — `bundlePanelHtml`, `takeFile`
- [x] Restored upload draft toasts "Draft restored — re-attach the .zip to save it." — `chooseType`

### Section 3 — Access

- [x] Collapsed by default; summary "Only you" / "N groups" / "Everyone" — `accessSummary` (decided: the shared sharing words, D46 — "Private" / "N groups" / "Everyone")
- [x] Three tiers: Only me / These groups / Everyone in the organization, each with hint — `accessBody`
- [x] Groups tier: chips with remove, empty hint, "+ Choose groups", auto-opens the group picker when no group yet — `accessBody`, change handler (`ResourceChip` plus a remove button)
- [x] Group picker "Share with": groups from `/api/sharing/groups` minus Everyone, search, Add/✓ Added, loading/error/empty copy, foot — `pickerHtml` groups (decided: `ResourcePicker`, as above)
- [x] Editing: read-only summary, group chips, note "Sharing is changed from this item's page in the Library…" — `accessReadOnlyBody`
- [x] Persistence note under the sections (new vs editing wording) — `stepsHtml`

### Drafts

- [x] Per-type drafts in localStorage `agnes_builder_draft_v1_<user>`, written on every change; legacy `agnes_skill_draft_v1_<user>` read for a skill — `loadDrafts`, `persist`
- [x] Blank draft is not stored (and clears a stored one) — `isBlank`, `persist`
- [x] Not stored while reviewing, after a save, or while editing — `persist`
- [x] Switching type parks the outgoing draft and loads the incoming one; toasts "Restored your saved {type} draft." / "Your {type} draft is saved — switch back any time." — `chooseType`
- [x] Old drafts normalised (`skill_md` → body, missing source mode) — `chooseType`
- [x] Editing after a save turns the page into an edit of the saved item with toast "Now editing {name} — Save changes to update what you published."; held-back reason when reviewing / no review — `touchDraft`

### Check

- [x] Skill / agent: dry-run `from-markdown`; lint findings + inline checks — `doCheck`, `checkRows`
- [x] Plugin library: dry-run `from-components`; plugin zip: `/entities/preview`; components + field issues; fills blank name/description from the manifest — `doCheck`, `applyPreviewMeta`
- [x] Panel at the top of the configuration: "Advisory check — doesn't block publishing" / "Bundle contents — advisory", rows with severity, docs link, clean row "✓ No findings — looks good.", bundle sub line — `checkHtml`
- [x] Field issues go to the problems alert "Won't save yet" — `doCheck`
- [x] Toast "Checked — n notes in the panel." / "Checked — no findings." (prefixed "Filled in … from the bundle.") — `doCheck`
- [x] Failure: bundle → rejected row + toast; markdown → "Advisory check unavailable (…) — you can still save." — `doCheck`
- [x] Any content/name/source change clears a stale verdict — `syncCheck`

### Save

- [x] Gate: valid name, description ≥ floor, content (body ≥ floor / ≥1 component / a zip) — `canPublish`
- [x] Publisher kind: organization only for an admin saving to everyone — `publisherKind`
- [x] Plugin: `from-components` or multipart `/entities`, share groups, flash toast, redirect `/library?new=<id>` — `doSave`, `flashToast`
- [x] Markdown, everyone + review model: AI pre-check (dry run, include_llm); rejection → "AI review did not pass" rows; pass/size-only/error → save with verdict token — `doSave`
- [x] Markdown save → share groups → review banner — `commitSave`, `showReviewPanel`
- [x] Banner private: "Saved to your private Library." / "Saved to your Plugins." / "Saved, and on for you." with hint — `showReviewPanel`
- [x] Banner guardrails off: "Published immediately." / "Published, and on for you." — `showReviewPanel`
- [x] Banner no review model: "Saved — waiting for admin review." — `showReviewPanel`
- [x] Banner pending with pulse, polling `/status` every 4 s up to 75 times; approved / blocked (summary + hint, "Back to editing", "See it in {HOME}") / review error / "Still under review." — `showReviewPanel` poll (decided: a `Note`; no animated pulse)
- [x] "Open in {HOME} →" on a passed banner — `updateBanner`
- [x] Settled verdict discards the draft and sets the just-saved state; a blocked verdict gives the form back and keeps the draft — `settle`
- [x] Type switch stops a running poll — `chooseType`
- [x] Sharing failure: advisory "Saved, but not shared" — `shareAfterSave`
- [x] Editing: `PUT /entities/{id}/from-markdown`, toast "Saved." / "Saved — the new version is with the automated review.", redirect `/library?new=<id>` — `doSave` (the toast is handed over the redirect as a flash toast, so it is not lost)
- [x] Edit held back (`editable: false` / pending review): advisory "Saving is closed for now", Save disabled with the reason — `openEdit`

## Slice 2 — Create conversation

- [x] Create / Preview tabs above the left pane; half-typed text carried across — `tabsHtml`, `data-ag-tab` (`Segmented`; the Create composer text lives in the conversation state, so a tab switch keeps it)
- [x] About block per type with icon and "Takes: …" — `aboutHtml`, `TYPE_BLURB` (`Note`)
- [x] Opening turn fired once per type on a blank new draft (not editing, not without a model) — `chooseType`
- [x] Pre-flight line = per-type opening; resumed draft line "Picking up your {type} draft — it is on the right…" — `leftPaneHtml`, `resumedMessage`
- [x] Replies as Markdown, author rows as typed; busy "Getting started…" / "Thinking…" — `BuilderShell.conversation`
- [x] Composer: per-type placeholder, editing placeholder, file-attached placeholder; Enter sends, Shift+Enter newline; Send becomes Stop — `BuilderShell.composer` (the `Composer` pattern)
- [x] Starters (three per type) only on a blank draft before the author speaks; a chip pre-fills, never sends — `startersApply`, `data-ag-chip`
- [x] No model: standing warning, composer read-only, no starters — `llmUnavailable`, `engineNoticeHtml` (decided: Send is disabled and the text stays editable and readable)
- [x] Stub engine notice — `BuilderShell.engineNotice`
- [x] Turn error shown, message (and file) handed back; Stop is not an error — `sendBuilderTurn` catch
- [x] Patch merge skips the focused field and fields edited since send; receipt "Wrote … Left … as you had it." on the reply — `sendBuilderTurn`, `patchNote`
- [x] Reply that lands after a type switch is filed under its type with a note, panel untouched — `sendBuilderTurn`
- [x] Written fields flash and scroll into view — `flashFields` (decided: the first written field scrolls into view when it is off screen; no flash animation — the receipt names the fields)
- [x] History trimmed notice — `convTrimmed`
- [x] Turn card: done row ("Wrote … from {file}", −n +m lines, Show what changed / Hide the changes diff, Undo) — `doneRowHtml`, `lineDiff`, `diffHtml` (the diff is `CodeBlock` with `compareTo`)
- [x] Turn card: proposal row for a file turn ("{file} would rewrite …", size, preview with frontmatter note, Replace / Replace all, Keep current, Show/Hide the text), stakes foot (new vs edit) — `proposedRowHtml`, `offerPeek`, `offerStakes`
- [x] Turn card: shut row (Kept / Put back, Show it again, Discard it) — `shutRowHtml`
- [x] Offer withdrawn when its field changes, with a note — `withdrawOffer`
- [x] Undo restores the fields and re-shows the proposal shut — `data-sk-offer=undo`
- [x] Attach (paperclip): file chip with words / truncation meta and note, remove; accept list per type (+ .zip on plugin) — `attach`, `takeChatFile` (the `Composer` add menu, attachment chip and footer line)
- [x] File refusals: docs, images, other non-text, > 512 KB, empty, non-UTF-8, while busy, without a model (pointing at the panel upload) — `refusalFor`, `takeChatFile`
- [x] .zip in the conversation goes to Contents (plugin) or is refused (skill / agent) — `takeChatFile`
- [x] Multiple files: first taken, the rest named in a toast — `takeChatFile`
- [x] Unsent attachment name survives a reload as a conversation line — `pending_file_name`, `chooseType`
- [x] Drop on the conversation pane, paste a file into the composer (text paste untouched) — drop / paste handlers (ported: a drop anywhere on the Create tab's conversation pane attaches the file, the shared `BuilderShell` `chatDrop` option the agent builder also uses; a drop on the composer stays the composer's, and the Preview tab takes none, as the Jinja `dropZoneAt` did; a paste is the `Composer` pattern's own handling, shared with /chat; audit row U13)
- [x] Transcript line "[Attached {file} · meta]" — `attachTranscriptLine`
- [x] Conversation is per type and memory-only — `convs`

## Slice 3 — Preview

- [x] Plugin preview: the card (avatar, name, category, description, Type, Invoked as, Contents/Bundle, Source, Visible to, Status) — `previewHtml`
- [x] Skill / agent preview: live session (skill materialised into the user's default agent; template via scratch agent `POST /builder/preview-agent`) — `BuilderPreview` (decided: the page opens the session — `preview_skill`, or the scratch template agent — and frames `/chat?embedded=1&session=…`, the way the workflow designer frames its chat, so the preview is the real chat surface)
- [x] Preview locked until a body exists, with per-type text — `previewParts` (`StateView` blocked)
- [x] Preview note line per type, empty text per type — `previewParts` (decided: one `Note` carries both sentences; the empty transcript is the chat's own)
- [x] Send / Stop / Restart; message handed back when it never reached the session — `submitComposer`, `restartPreview`, `handBack` (Send and Stop are the framed chat's; Restart archives the session and opens a fresh one; a draft change opens a new session after a short pause, as `sessionKey` did)
- [x] Question cards and approvals in the preview — `data-ag-qopt`, `data-ag-approve` (the framed chat's own cards)
- [x] Session archived on leave and on type switch — `archiveOnLeave`, `chooseType` (`pagehide`, unmount, type switch and Restart all `DELETE` the session)

## Flip

- [x] `spa: true` — `legacy: false`: the twin is deleted in the flip PR (D57), so no `/_legacy/skills` route or mirror record remains
- [x] Server tests: the template-grep tests are deleted (their behavior is the React head's, covered by the vitest suites and this checklist); API tests kept; `tests/test_skills_builder_page.py` covers the shell, the `?type=agent` redirect and sign-in; the slot and cap mirrors point at `model.ts` and `conversation.ts`
- [x] Gates: a11y, layout and parity selftest green on `/skills`; Playwright flow spec `web/gates/skill-builder.spec.ts`; structural parity does not apply once the twin is gone
- [x] `skills.html`, its handler and the router helpers only it used are deleted (D57); `builder_shell.js`, `builder_preview.js` and `builder.css` stay for `/agents`
