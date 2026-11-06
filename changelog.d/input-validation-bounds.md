### Fixed
- An oversized `run_budget_usd` on an agent profile is refused with a normal 422 instead of a 500.
- An agent schedule interval longer than one year is refused with `400 invalid_schedule` instead of being accepted and later breaking the schedule listing.
- A workflow `budget.usd` outside the storable range (0.000001 to 99999999.999999) fails validation instead of failing at run start.
- Creating a user or group with an over-long email or name, or with an empty name, is refused with a 422.
- A NUL character in the JSON or form body of password sign-in, `/auth/token` and the MCP OAuth `register`, `token` and `revoke` endpoints is refused with a 422 instead of a 500.
