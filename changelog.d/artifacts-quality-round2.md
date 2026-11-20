### Added
- Artifacts: change what an existing watch delivers in place (`PATCH /api/artifacts/{id}/watches/{watch_id}`, `agnes artifact watch update`, MCP `artifact_watch_update`); the watch keeps its id and anything already queued, and kinds it already has stay allowed.

### Changed
- Artifact viewer: the title menu (now with a chevron) groups every action into view, share, manage and trash, without duplicates; on phones it also holds the status.
- Artifacts: "Follow" with a bell replaces "Watch" everywhere; the viewer's bell offers Every change, Comments only or Off and keeps any other notification events you set.
- Artifact viewer: "Full page" names the standalone view everywhere, its button uses an open-in-new-tab icon, and "Full screen" means Present only.
- Artifact viewer: the back arrow returns to where you came from, keeps the list's place and says where it goes.
- Artifact viewer: the breadcrumb hides while Contents is open on narrower screens; a space home shows a folder icon and no status.
- Artifact viewer: Contents closes from the bar only and works as a keyboard tree with the viewer's focus halo; the space map has one close button.
- Artifact settings: "Reset link", "Tracked links", "a shared account", a preview of the document menu, and "Opens in: Inside Agnes / Full page" with an "Open it that way now" toast action.
- Share: one primary button (Done, or Save once something changed), Copy link in the dialog, "Make owner…" in each person's role menu and the title menu, and "Ownership offered · Cancel" while an offer is pending.
- Share: end-date presets (Tomorrow, Friday, In a week, In 30 days), the locale's week start, and "Ends at the end of Fri 20 Nov".
- Access requests are approved with one verb, Approve, everywhere.
- The request-access page says who gets the request and that the answer comes to Inbox, before and after sending, with a three-line message box.
- Comments: Cmd/Ctrl+Enter posts, Withdraw is explained and shown as "Withdrawn", toasts no longer cover the composer, and the empty state tells touch users to long-press text.
- Versions: the current version is ticked, and Compare highlights only the words that changed inside a line.
- Present: slides scale to fit and are centred, the toolbar shows for two seconds on entry, there is one exit ("Exit" on touch), and Full screen shows only when it would change something.
- Artifacts: "Last edited" counts content changes only, in the list, Quick look, the detail page and the reader, so sharing or settings no longer move a row.
- Artifacts list: an empty search offers the widest scope you can search and Ask Agnes; the page field is called "Find artifacts"; Quick look has its own icon.
- Artifacts list: phones use the list display, and selection starts with a long press or Select in the row menu; editing a view no longer reshapes the header.

### Fixed
- A copied presentation link opens a full presentation that fills the window, instead of a half-presentation that Esc couldn't leave.
- Turning off the slides' own Full screen during a presentation that fills the window no longer ends the presentation; Esc from Present still leaves it in one step.
- Version compare no longer breaks on a block whose text matches a built-in object name, and word highlights stay aligned around emoji.
- The viewer's bell changes a follow in place instead of removing and re-adding it, so queued notes survive and a follow is never lost when a change is refused; a version-only follow shows as "new versions"; and setting up a first channel keeps the Comments only choice.
- Pages no longer scroll 1px sideways on phones.
