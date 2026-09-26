# Artifact sharing (TLA+)

`ArtifactSharing.tla` models who an artifact's live data reaches and who may change that, under concurrency; the header maps every action to the code. Run one config from this directory:

    java -cp ~/.local/share/tla/tla2tools.jar tlc2.TLC -config ArtifactSharing.cfg ArtifactSharing.tla

A config whose first line is `\* EXPECT: violation <Invariant> — <reason>` documents an accepted limit: it passes when TLC reports exactly that invariant violated.

## What this checks

Invariants (checked clean by `ArtifactSharing.cfg` and `ArtifactSharing__shared_admin.cfg`):

- `NoUnauthorisedWrite` — a caller who is not (still) owner/Editor/Admin at commit time never changes who an artifact reaches.
- `TokenFresh` — a reader's data token never outlives the share generation it was minted against.
- `AudienceHolds` — live-data sharing never reaches past what the backing service account's audience covers.
- `NoLostUpdate` — two concurrent sharing PUTs never silently drop what the other one sent.

Accepted limits (each pinned by its own `EXPECT`-violation config, one invariant per file):

- `ArtifactSharing__no_reauth` — pins the pre-fix bug (`NoUnauthorisedWrite`): re-authorising before the reach lock but not under it let a former owner/Editor's in-flight write commit. Fixed in code; this config documents the counterexample.
- `ArtifactSharing__in_flight` (`ServeFresh`) — one already-in-flight data request is served against the row it read, not re-checked against a commit that lands mid-request.
- `ArtifactSharing__notify_toctou` (`NotifyHolds`) — the post-commit grant notification re-reads and sends without holding the reach lock across the mail/chat relay, so a stale notification can be sent for an already-revoked grant.
- `ArtifactSharing__narrow_audience` (`AudienceHolds`) — narrowing a service account's audience touches the account, not the artifact, and does not retroactively revoke already-stored sharing.
- `ArtifactSharing__admin_grant` (`AudienceHolds`) — the generic admin grant API bypasses the reach lock and audience check entirely; every data read still re-checks the audience so this fails closed.
- `ArtifactSharing__client_view` (`NoLostUpdate`) — the sharing PUT has no version precondition, so two people editing sharing at once still race last-writer-wins from the *author's* point of view (the server-side check above is against what was actually sent).
