### Added
- **Decisions and decision requests share one list in Knowledge.** With the `knowledge`
  switch on, `/knowledge/decisions` groups everything by state: Agreed, In progress
  (decisions waiting for confirmation plus open requests, folded) and History (folded).
  Requests are rows in the same list ("Decision request · 3 people asked"). Search, Filter
  (Status, Area, Decided by, Kind) and Display work across both. People who can act get a
  "Needs my action" filter: decisions waiting for their confirmation and open requests in
  the areas they decide.
- **A decision or request opens in the side panel** (the selection is in the URL as `sel`).
  A decision shows its statement, why, area, who decided and when, review date, the memory
  items it settles, sources and history. A request shows its question, context, who asked,
  how many people asked and who decides it. Confirm, Reject, Reaffirm, Supersede, Retire,
  Add your vote and Decide sit in the panel by role; rows get an actions menu.
- **"Record a decision" and "Ask for a decision" in the Knowledge header.** The first shows
  only to people who hold decision rights in at least one area. The separate "Decision
  requests" button is gone.
- **"Decided by" is a person picker** on the record-a-decision and decide-a-request forms,
  defaulting to you, instead of a raw user id field. It offers only people who hold decision
  rights for the chosen Area. `GET /api/decisions/people?q=&domain_id=` backs it for people who
  hold decision rights and for admins (query trimmed to 2-64 characters, rate limited).
- **The decision forms say "Area" instead of "Domain".**
- `GET /api/decisions` and `GET /api/decision-requests` return `domain_name`; decisions also
  return `settles` and `settles_count` (the memory items the decision retires, counting
  approved and pending retirements; titles only for people who can reach the item) and requests
  return `requested_by_name` (a neutral "A colleague" for non-admins without a name),
  `decider_names` and `decider_ids`.

### Changed
- **Knowledge uses "Agreed" and "Waiting" as row status words** instead of "Binding" and
  "Pending, not binding". The panel keeps the precise wording ("Waiting for Tomas Berg to
  confirm", "Superseded by …").
- Back links on the request pages return to Knowledge Decisions when the switch is on.
- The person picker, the "Area" wording and `/api/decisions/people` apply wherever
  `company_decisions` is on, whatever the `knowledge` switch says.
