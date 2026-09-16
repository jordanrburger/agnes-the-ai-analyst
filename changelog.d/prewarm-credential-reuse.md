### Fixed
- **A pre-warm no longer leaves a credential row behind per composer focus.** Minting an engine
  session token INSERTs a `kai_session` credential, that scope is exempt from the lifecycle sweeps,
  and nothing deletes one once it expires — so a fresh mint per pre-warm grew `chat_broker_tickets`
  by roughly 120 rows an hour for a conversation someone keeps clicking into. The provider now
  reuses one token per chat until it nears expiry, the same policy the engine handle already
  applied, which makes a pre-warm cost one row per chat per ~11 hours instead. A pre-warm is also
  refused once the server has begun draining, so a task cannot be registered after shutdown has
  taken its snapshot and then outlive it.
