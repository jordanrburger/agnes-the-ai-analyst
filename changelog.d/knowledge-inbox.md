### Added
- **Report or ask on every Knowledge item.** With the `knowledge` switch on, the side panel and
  the item page of a definition, a decision, a decision request and a memory item get a
  "Report or ask" action. You pick what's going on (this is wrong, nobody has decided this, we
  need this defined), write an optional note, and see who it goes to before you send. A wrong report
  reaches the owner (a memory item's curators, a metric's or certified query's owner, the person
  who decided a decision). Items nobody owns go to admins, and the dialog says so. "Nobody has
  decided this" files a decision request for the area's deciders; "We need this defined" files a
  certification request, or an issue request when metric governance is off.
- `POST /api/knowledge/reports` and `GET /api/knowledge/reports/route` (behind the `knowledge`
  switch, 404 while off; people only, never agents). The first sends the report, the second
  previews who it reaches. No new tables: reports land in the existing issue, semantic feedback,
  memory report, decision request and certification request queues. At most 20 reports an hour
  per person. The new `knowledge_report` notification tells an owner what was reported and
  links to the item.

### Changed
- **The Inbox names every kind of notification in plain words, with the `knowledge` switch on or off.** Decision, decision request,
  metric owner, certification request, memory and semantic-sync notices no longer show
  "Notification", and a "Decision waiting for your confirmation" has a Confirm button on its row
  (with the usual Undo) so you can confirm without opening the decision. These two apply whether
  or not the `knowledge` switch is on.
- **A report waits on its recipient in Knowledge.** The item's page and panel show a
  "Waiting on you" note with who reported it, what they said and the note, plus Mark resolved.
  Resolving it clears it for everyone it was sent to and tells the reporter in their Inbox
  updates. `GET /api/knowledge/reports/open` and `POST /api/knowledge/reports/{report_id}/resolution`.
