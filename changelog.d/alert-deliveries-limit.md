### Fixed
- **The app alert delivery log takes a `limit`.** `GET /api/data-apps/{slug}/alerts/deliveries?limit=` accepts 1 to 50 (default 50) and refuses anything else with 422, so the REST route and `agnes app alerts log --limit` behave alike.
