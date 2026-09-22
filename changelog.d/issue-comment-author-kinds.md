### Added
- **An admin's reply on a report now reaches the support tracker.** Only the
  reporter's follow-up was mirrored before, because the outbound attribution
  was built from the reporter and an admin's words would have arrived under
  their name. The comment contract carries the author now, so a reply written
  in `/admin/issues` reaches the ticket attributed to whoever wrote it, and
  support stops reading half a conversation. A comment that came FROM the
  tracker is still never sent back. **The tracker-side app must be running
  the matching contract first**: it accepts an unknown field with a 200 and
  drops it, so an instance that ships this half early posts every admin reply
  to the ticket under the reporter's name, silently.

### Changed
- **A comment from the support tracker is badged "Support", not "Admin".**
  Three parties share a report's thread, not two: the reporter, an
  administrator of this instance, and whoever answers on the support tracker.
  One word for the last two badged an external agent's reply **Admin**, naming
  a role on an instance that person has no account on, and on an instance the
  customer runs themselves it put the wrong organisation's name on the words.
  `author_kind` gains a third value, `support`, written only by the inbound
  push; existing synced comments are relabelled by migration
  `0135_issue_comment_support_kind`.
- **A comment thread shows whose comment it is.** The reporter's own comments
  sit on the left and everything answering them on the right, the same way on
  `/me/issues` and `/admin/issues`, so a thread reads as a conversation rather
  than a list.
