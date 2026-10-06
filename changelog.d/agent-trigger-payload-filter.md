### Added

- **Inbound agent triggers can filter on the payload, not only the event type.**
  A trigger now takes a `payload_filter`: up to 10 conditions on the delivery's
  JSON body, all of which must hold. A condition is a path (`data.labels[].name`,
  where `[]` looks through a list), an operator (`eq`, `ne`, `in`, `contains`,
  `not_contains`, `exists`, `missing`) and a value, written as an object or as
  the text `<path> <op> [value]`. A delivery that fails a condition is answered
  `202 ignored`, starts no run and does not count toward the rate limit, the
  same as an event-filter miss. This is what lets a Linear trigger start only
  when the `bot` label was just added instead of on every `Issue.update`. Set it
  with `--when` on `agnes agent trigger create` and the new
  `agnes agent trigger update` (`--clear-when` removes it), through the
  `payload_filter` field of the trigger API, or in the builder's trigger form
  under **Run only when**. Postgres-only, like the rest of inbound triggers.
