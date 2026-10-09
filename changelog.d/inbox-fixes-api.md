### Added
- `POST /api/notifications/seen` records that you looked at your Inbox. The bell's "new" number now counts open to-dos that arrived or came back since then, whether read or not, so opening the Inbox no longer marks every waiting item as read. Items now carry `resolved_by_you`, and a resolution you caused reads "Approved by you".

### Changed
- An access request's notification is now marked handled when its artifact is moved to the bin ("Artifact moved to the bin") or deleted ("Artifact deleted"), when the requester is deactivated ("No longer needed") or when they get access another way ("They already had access"). Restoring the artifact brings a still-waiting request back to Needs you as new.
- Deciding an admin queue item (store submission, verification, agent share, Corporate Memory, Studio suggestion, issue report) refreshes its Inbox notification within seconds instead of at the next five-minute check.
- Inbox rows written before the name-plus-event wording are rewritten to it.
