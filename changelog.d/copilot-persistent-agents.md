### Added

- Experimental Copilot conversations use a lightweight model for everyday questions and a stronger model for independent background work. Agent model choices, access, tool approvals and spending limits remain authoritative. Operators enable the default-off Copilot rollout and its durable-turn prerequisites once; people need no model configuration.
- Create a scoped agent from a conversation, keep talking while its background task runs, send acknowledged task updates and stop each task independently. Interrupted agent creation resumes from its original operation receipt.
- Background results arrive once in their owner's conversation and retain run details, follow-up context and navigation after reopening.

### Changed

- Opening a chat or agent conversation prepares its executor before the first question without a paid model call. Preparation uses a quiet pulsing input outline; typing and Send remain available, with no startup banner or reserved space inside the field.
- Copilot loads tools on demand, reuses verified CLI packages and maintains conversation history automatically. Fixed conversations retain their model and supported thinking-history settings when reopened.
- Routed costs combine recorded physical calls and retain known usage when accounting is incomplete. Durable dispatch intents preserve partial or unavailable accounting after audit retention and for turns with no assistant reply; exports and the CLI show the same distinction.
- Saved question receipts follow the normal 30-day completed-turn retention period. A retained original message still prevents duplicate admission; retrying after both its message and expired receipt are deleted has no permanent deduplication guarantee.

- Native Copilot activation uses one rollout switch and validates the complete configuration before saving it. Existing safety controls remain independent; general deployments run their executors in Docker sandboxes.

### Fixed

- Older standard updaters adopt the current driver before preparing or migrating a native chat release, retaining the serving release when the driver cannot be installed.

- Database moves preserve model-call intents using their call identifiers, and instance settings expose the Copilot rollout switch.
- Idle Copilot crashes can recreate their runner without clearing a replacement. Cancelling a queued question preserves the running answer's identity, and Stop after reopening includes both running and queued questions.
- Stop records its request before signalling, preserves already completed answers and works through the owning gateway. Kai conversations mark a stopped answer only after the engine confirms its end, including a stop before the first text. Run details share Stop progress and errors with conversation controls; task-update controls recover from history receipts after reconnecting.
- Preparation reads bounded context files away from the gateway event loop. Shutdown honors the remaining drain budget and retains ownership of unfinished workers instead of claiming they have stopped.
- Existing background-run history stays readable after agent eligibility changes. Empty run lists remain valid for default agents, and delayed fixed-model accounting reconciles into conversation totals.
- Background admission and task updates recheck authority without acquiring another pooled connection while holding the root transaction lock.
- Private image upgrades preserve verified runtime identity, and intervening schema migrations preserve earlier Copilot turns and runs.
- Queued questions, Stop controls, history refreshes and task updates remain consistent after connection interruptions.
- Permanent conversation or account deletion removes background-work text while preserving accounting totals. Temporary rollout pauses retain result delivery without exhausting its attempts.
- Native sandbox and matching sidecar readiness are checked before adopting a gateway that depends on their runtime contract; private base overrides support customer registries.
- Automatic upgrades resolve writable chat configuration through the supported application image and report actionable failures, without requiring a YAML library on the host.
- Opportunistic cleanup of abandoned background work no longer aborts ordinary result delivery on lock contention. Permanent deletion keeps scrubbing and deletion scoped to the same account, including legacy case-variant accounts.
