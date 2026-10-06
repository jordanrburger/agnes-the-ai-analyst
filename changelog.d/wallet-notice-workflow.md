### Added

- Agent Wallet notices can be acknowledged and resolved with a note; each records who did it and when, and returns the notice before and after. Acknowledging or resolving a notice never removes the live condition it reports, and resolving one incident leaves the others open.
- `GET /api/v1/wallet/notices/{notice_id}` reads one notice with its workflow state and payload, and `GET /api/v1/wallet/notices` accepts `status=open|acknowledged|resolved`.
- The Overview's attention list now groups open and acknowledged notices under the live condition they belong to; an unresolved notice stays on it whatever its age, and when there are more than the list shows, `attention_truncated` is set and the Overview links to the open notices.
- Personal Agent Wallet email preference (`all`, `urgent` or `none`) for anyone signed in, including a Funding User without a wallet grant, at `GET`/`PUT /api/v1/wallet/notice-settings`, stating which notices you are eligible for and whether email is set up on this instance. Delivery reads the preference at every attempt; in-app delivery is never turned off.
