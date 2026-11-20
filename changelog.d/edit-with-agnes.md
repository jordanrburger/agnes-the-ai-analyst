### Added
- **Working copies for HTML artifacts, behind a rollout switch.** With
  `artifact_agnes_panel` on (it needs the artifact viewer and the edit
  operations switches), an Editor's edits made through Agnes can go to a private
  working copy of an HTML artifact instead of publishing a version. Only that
  Editor sees it; readers keep seeing the published version. Each change adds a
  revision, an earlier revision can be restored, the copy can be discarded, and
  publishing makes it a new version, refused with `409 working_copy_stale` when
  the artifact moved on since the copy started unless the publish overwrites.
  Off by default; see `docs/feature-flags.md`.
- **Working copy routes, commands and tools.** `GET` and `DELETE
  /api/artifacts/{id}/working-copy`, `POST .../working-copy/publish` and
  `POST .../working-copy/restore` read, discard, publish and roll back the
  caller's own working copy (manage access, `404` for anyone else). The edit
  route takes `to: "working_copy"` and the outline and part routes take
  `working_copy=true`. The CLI gains `agnes artifact working-copy
  show|publish|discard|restore`, `agnes artifact edit --to working-copy` and
  `agnes artifact outline --working-copy`; MCP gains `artifact_working_copy_get`,
  `artifact_working_copy_publish`, `artifact_working_copy_discard` and
  `artifact_working_copy_restore`, plus a `to` argument on `artifact_edit` and
  `working_copy` on `artifact_outline`. All of it answers
  `artifact_agnes_panel_disabled` while the switch is off. Publishing a working
  copy again after it succeeded returns the earlier result instead of `404` when
  the retry sends the copy's `working_copy_id`. Edits into a working copy need
  manage access and refuse a locked look straight away. The working-copy
  answers say which version readers see (`head_pinned`, `readers_see_version`),
  the edit receipt summary is one plain sentence, and a published copy gets a
  plain version note such as `Edited with Agnes: 7% to 8%`.
- **Agnes edits Markdown drafts too.** On a Markdown artifact (with the web
  editor on) Agnes changes the Editor's own draft one text change at a time,
  without an approval card; the working-copy routes, MCP tools and CLI commands
  answer `kind: "markdown"` for it, each Agnes change can be undone (the newest
  30 are kept), publish and discard work as for any draft, and the preview can
  highlight the changes against an earlier revision. A stale Markdown draft is
  brought onto the newest version in the editor, not overwritten. Undo is refused
  (`409 working_copy_changed_since`) once the Editor typed after Agnes's change,
  publishing from the panel is refused (`409 working_copy_has_pages`) while the
  draft holds unpublished pages, and an Agnes change never removes those pages.
  Publishing from the editor clears Agnes's kept changes.
- **Edit with Agnes on the page, behind the same switch.** The artifact viewer
  gets an Agnes tab beside Comments and Decisions. Editors ask for a change in
  plain words, or select text and pick "Ask Agnes to change this"; Agnes edits
  their private copy without an approval card, the page shows what changed
  (new words tinted, old words struck through), each answer that changed the
  page can be undone, and the bar offers "Unpublished changes · Discard ·
  Publish vN", warning when someone else published meanwhile. Readers get the
  same tab as Ask only. The conversation is one per artifact and continues in
  the full chat. "Edit with Agnes" opens the tab instead of leaving for chat.
- **The page is the editor, behind the same switch.** An Editor of a Markdown
  document the editor can keep safely edits it right in the artifact viewer: a
  click on the text starts a private copy and puts the caret there, the bar shows
  "Unpublished changes" with the save state, Discard and Publish vN, and the
  editor's undo, rename, Preview and download sit in the ⋯ menu. Agnes and the
  Comments tab work on the text being edited, and a "Classic assistant" link
  keeps the older assistant. Links that open the editor (`?edit=1`, "Continue
  editing", the list's Edit) land on the page; documents with draft pages, pages
  of a document and new documents keep the editor page. On HTML pages an Editor
  can retype a short piece of plain text in place, with Undo, and selecting text
  offers Rewrite, Shorten and Make formal.
