### Added

- **Access shows agent shares waiting for approval.** In By group, a group row says "2 shares waiting" next to its counts, and the opened group lists each waiting agent in a "Waiting for approval" section with who asked and when. In By resource, an agent says how many shares are waiting and lists the groups it was asked for; the "Granted to nobody" line counts agents with a waiting share and lists them first. Nothing shows on DuckDB, where share requests aren't available. Part of TEAG-369.
- **Review a waiting share without leaving Access.** Review opens the same review panel as Content → Agents → Requests in a drawer, with what the group would get, the risk flags, and Approve or Decline. After a decision the drawer closes (it doesn't move on to the agent's request for another group, as the Requests tab does) and Access updates in place. A request decided elsewhere in the meantime says who approved or declined it, or that the owner withdrew it, instead of opening. Each Review link names the agent and group for screen readers. If the drawer can't load, Review still links to the request on the Requests tab.

- **In an opened group on Access, "Waiting for approval" comes first.** Rows name the person who asked, not their address, and say how long ago ("25 min ago", exact time on hover). The "2 shares waiting" chip on a group row is now a button that reads "2 waiting": it opens the group and scrolls to that block. The dashed "Add to this group" button is now "Grant access".

### Fixed

- **The "Waiting for approval" block in an opened group always lists every waiting share**, even with a kind, tier or origin filter on, so the "N waiting" chip never scrolls to an empty spot.
- **A grant from an approved agent share links to Agents**, not to Store submissions, which never held agent shares.
- **On a phone, the Manage column on Access no longer starts with "They will see:"**, a label left over from a column that was replaced.
- **On a phone, Access group rows keep the icon, name and ⋯ menu on one line.** A long name used to drop the whole name block under the icon.

- **Access lists every waiting share**, not just the newest 500, and drops requests for deleted agents. A group with only a waiting share stays in the list under the Agent kind filter. If the queue can't be read on a refresh, the waiting hint clears instead of showing stale shares. The review drawer no longer offers the agent's other waiting groups.

### Internal

- The share-request review panel's wiring is one hook (`web/src/features/agent-sharing/useRequestReview.tsx`) used by the Requests tab and by a new widget island (`web/src/islands/share-request-review`) on the Access page.
