### Fixed

- Chat without a Claude provider: every process now sees that chat's start was refused for the missing Claude credential (it is recorded in the audit trail), so "starts only when Agnes restarts" shows on a split role too.
- Saving "Models people can choose" with a Claude model, or creating or changing an agent to pin a Claude model, is refused while chat has no Claude provider.
- The AI provider list no longer shows chat's own Anthropic row on an instance that runs chat without Claude.
