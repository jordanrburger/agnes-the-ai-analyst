# Artifact sharing (TLA+)

`ArtifactSharing.tla` models who an artifact's live data reaches and who may change that, under concurrency; the header maps every action to the code. Run one config from this directory:

    java -cp ~/.local/share/tla/tla2tools.jar tlc2.TLC -config ArtifactSharing.cfg ArtifactSharing.tla

A config whose first line is `\* EXPECT: violation <Invariant> — <reason>` documents an accepted limit: it passes when TLC reports exactly that invariant violated.

## What this checks

Invariants (checked clean by `ArtifactSharing.cfg` and `ArtifactSharing__shared_admin.cfg`; `ArtifactSharing__admin_grant.cfg` checks `AudienceHolds`, `TokenFresh` and `NoLostUpdate` clean with the admin grant attempt in play):

- `NoUnauthorisedWrite` — a caller who is not (still) owner/Editor/Admin when re-checked under the reach lock never changes who an artifact reaches. Includes an admin losing Admin membership mid-request (`RevokeAdmin`, process `rv`, in `ArtifactSharing.cfg` and `ArtifactSharing__shared_admin.cfg`): the sharing PUT and the ownership transfer re-read Admin membership under the lock.
- `TokenFresh` — a reader's data token never outlives the share generation it was minted against.
- `AudienceHolds` — live-data sharing never reaches past what the backing service account's audience covers.
- `NoLostUpdate` — two concurrent sharing PUTs never silently drop what the other one sent.
- `RemovalNeverRefused` — a write by the current owner that only takes access away is never refused, also for a group (G3) the owner is not a member of and could not have added (PR #2969 decision 2).

Accepted limits (each pinned by its own `EXPECT`-violation config, one invariant per file):

- `ArtifactSharing__no_reauth` — pins the pre-fix bug (`NoUnauthorisedWrite`): re-authorising before the reach lock but not under it let a former owner/Editor's in-flight write commit. Fixed in code; this config documents the counterexample.
- `ArtifactSharing__in_flight` (`ServeFresh`) — one already-in-flight data request is served against the row it read, not re-checked against a commit that lands mid-request.
- `ArtifactSharing__notify_toctou` (`NotifyHolds`) — the post-commit grant notification re-reads and sends without holding the reach lock across the mail/chat relay, so a stale notification can be sent for an already-revoked grant.
- `ArtifactSharing__narrow_audience` (`AudienceHolds`) — narrowing a service account's audience touches the account, not the artifact, and does not retroactively revoke already-stored sharing.
- `ArtifactSharing__client_view` (`NoLostUpdate`) — the sharing PUT has no version precondition, so two people editing sharing at once still race last-writer-wins from the *author's* point of view (the server-side check above is against what was actually sent).

Closed: `ArtifactSharing__admin_grant` used to pin an `AudienceHolds` violation — the generic admin grant API (`POST /api/admin/grants`) wrote artifact grants with no reach lock, audience check or generation bump. It now refuses `resource_type=artifact` (422 `use_artifact_sharing`, PR #2969 decision 3), the model's admin attempt changes nothing, and the config checks clean.
