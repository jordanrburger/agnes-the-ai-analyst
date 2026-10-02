### Added
- **The install prompt has a Codex variant.** `GET /llms.txt?agent=codex`
  returns setup instructions for Codex (`agnes onboard --client codex`), and
  the home page's Codex tile uses it; the default prompt is unchanged. New
  user page "Using Agnes from Codex".

### Internal
- The sync-map has a row for the client-adapter layer, so a change to a client
  touches its definition, its adapter and `docs/clients.md` together.
  `scripts/dev/codex_compat_probe.py` re-measures the Codex behaviour the
  adapter relies on, and `scripts/dev/codex_e2e.py` runs the whole flow
  against a local server with a real Codex binary.
