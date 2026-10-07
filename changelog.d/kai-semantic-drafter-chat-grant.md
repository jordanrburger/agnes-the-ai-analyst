### Fixed
- **The semantic auto-draft sweep works again on instances running chat on
  the embedded kai-agent engine.** Every drafting session failed on its first
  turn: the engine's `POST /api/kai/tickets` re-checks the session owner's
  chat grant, and the `semantic-drafter` system identity has none, because an
  "everyone" grant deliberately reaches only people. The sweep then reported
  each table as `no_apply_call` and no draft was ever filed. Seeded system
  identities, which never sign in and whose engine sessions only Agnes itself
  starts, are now exempt from that re-check. A person, or a service account,
  still needs the grant, and a deactivated account of any kind, Admins
  included, now loses its engine tickets on its next turn.
