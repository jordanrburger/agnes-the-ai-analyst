### Added
- **An artifact edit can change the title, summary and keywords in the same new version.** The new
  `set_meta` operation of `artifact_edit` (REST `POST /api/artifacts/{id}/edits`, MCP `artifact_edit`, CLI
  `agnes artifact edit --title/--summary/--keywords`) works on single HTML and composed versions, alone or with
  text, block and data operations, under the same newest-version check, idempotency key and receipt; the
  receipt's `metadata_changed` names what changed. Fields left out keep the newest version's values, an empty
  summary or keyword list clears it, and an empty title is refused. Access, data, mode and design cannot be
  changed this way. Behind the existing `artifact_content_and_design_separation` switch.
