### Fixed

- SR-L09: a one-shot agent call that fails after its session was created (the runner died before the message was delivered, a sender limit refused it, or the start guard rejected it) now tears the session down instead of leaving a live sandbox that counted against the owner's concurrency limit until the reaper ran.
