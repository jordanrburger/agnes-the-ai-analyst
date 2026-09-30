### Internal
- Closed the structure-parity gaps between the `/admin/tokens` React page and
  its Jinja reference: the sort control's accessible name now matches the
  current sort, the status and last-used filter selects exist for id/DOM
  parity, the search field is labelled "Filter by user email", the empty
  state carries its second line, and every stat-card button's accessible
  name keeps the space before its label. The route stays served from the
  Jinja template (`"spa": false`).
