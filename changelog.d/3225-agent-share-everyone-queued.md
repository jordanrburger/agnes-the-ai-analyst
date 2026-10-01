### Fixed

- A non-admin agent owner sharing an agent with Everyone now gets `202` with `pending_group_ids: ["everyone"]` instead of a `500`, and an admin approving that request writes an everyone-scoped grant (#3225).
