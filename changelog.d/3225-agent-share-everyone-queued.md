### Fixed

- A non-admin agent owner sharing an agent with Everyone now gets `202` with `pending_group_ids: ["everyone"]` instead of a `500`, and an admin approving that request writes an everyone-scoped grant, widening a membership-only grant already sitting on the carrier group instead of leaving it as it was (#3225).
