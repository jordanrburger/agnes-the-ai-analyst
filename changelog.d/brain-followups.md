### Changed
- **Map legends work without a mouse.** On a focused legend type, Shift+Enter shows only that type, and on a
  touch screen pressing and holding a type does the same. A click still hides or shows it and a double-click
  still shows only it.
- **Brain reads are on the audit trail.** Listing Brain topics (`knowledge_topic.browse`), reading the open
  reports sent to you about an item (`knowledge_report.browse`) and searching people for the Decided by picker
  (`decision.people_search`) are now recorded.
- **Resolving a Brain report closes its issue on the record.** When a report was stored as an issue report,
  Mark resolved closes it the same way the admin issue queue does: an `issue.resolved` entry, the responders'
  Inbox items close, and the people on the issue are told. A report whose issue was already closed, or is
  tracked in an external tracker, still resolves and leaves the issue as it is.

### Fixed
- **Older learned items no longer drop out of Brain topics.** Topics used to see only the newest 1,000 memory
  items; they now read every item the viewer may see.
- **A conflict only admins may see no longer shows through.** It no longer marks a learned item disputed, and it
  no longer pulls the two items into one topic.
- **A renamed topic no longer gets a numbered address** (`churn-2`) that hinted at a topic the viewer cannot see;
  it joins the visible topic of the same name.
- **"Nobody has decided this" without a note no longer puts the item's name in the request question**, which
  more people can read than the item. The question reads "What applies to this <kind>?" and the name stays in
  the request's context.

### Internal
- Brain's report lookups read only open `knowledge_report` notifications, and the decisions page's lookup of the
  memory items a decision retires has an index (Alembic `0496_retire_decision_index`).
