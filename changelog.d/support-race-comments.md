### Internal
- Removed support tracker comments that named the wrong race: two pushes to one report run one at a time, so a
  `409 apply_conflict` is not "a concurrent push", and the tracker's idempotency does not stop a duplicate ticket
  when two filing attempts run at once. The API reference now gives the 409's real cause: this instance recording
  the id of a comment it sent while a push carrying that id is being applied. No behavior change.
