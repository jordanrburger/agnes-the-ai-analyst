# Readership, change webhooks and watches

Three ways to learn what happens to an artifact:

| | Who sets it up | Tells you about |
|---|---|---|
| Readership | the owner or an Editor | who opened it and when, plus time and scroll on public links |
| Change webhook | the owner or an Editor | new versions, comments, reads, expiry reminders, closed visits, recertified queries — POSTed to a URL |
| Watch | any reader, for themselves | new versions (and optionally comments) of an artifact they can read, delivered to them or to one of their agents |

## Readership

`artifact_settings(id, readership_enabled=True)` starts recording opens;
readers see a one-line "Reads, time and scroll depth are recorded" notice.
`artifact_reads(id)` / `agnes artifact reads ID` returns a summary
(`total`, `unique_readers`, …) and recent reads. Public-link readers
without an identity are counted, never identified.

With readership on, each load of the artifact by any reader is also a **visit**
(a signed-in reader by name, a public-link reader as Anonymous):
`artifact_visits(id)` / `agnes artifact visits ID`
lists its `reader`, UTM label, Page, `active_seconds` and `scroll_max_pct` (null when not
measurable). Loads with no trusted input stay hidden unless you pass
`include_uninteracted=True`. Treat the numbers as a signal: they come from the
reader's browser, and author code can influence them.

`artifact_utm_link(id, content="acme-jana")` / `agnes artifact utm-link ID
--content acme-jana` builds a labelled link and stores nothing. A label names a
channel, not a person: a forwarded link carries it too, so never put an email in
it.

## Change webhooks (owner and Editors)

```python
artifact_webhook_test_url(id, "https://hooks.example.com/agnes")   # optional: try the receiver first
artifact_webhook_add(id, "https://hooks.example.com/agnes", events=["version", "comment"])
```

CLI: `agnes artifact webhook add ID --url URL --events version,comment`.

- Up to 5 per artifact. `events`: `read`, `version`, `comment` (the
  default is all three), the opt-in `expiry` reminder, the opt-in
  `engagement`, sent when a measured visit with real input closes, and the
  opt-in `certification`, sent when a certified query the artifact uses is
  certified again.
- Each delivery is one `artifact.changed` POST:
  `{"event", "artifact_id", "url", "kinds", "ts", "event_id"}` — never the
  content; read the details back through the API. `event_id` is stable
  across retries, so de-duplicate on it. `engagement` also carries an
  `engagement` object with the visit's label and numbers and
  `reader: {"signed_in": bool}` (never a name, email or user id), and may be delivered
  twice with the same `event_id`.
- The response's `secret` is shown once. The receiver verifies the
  `x-agnes-signature` header (`sha256=<hex>`), an HMAC-SHA256 of the raw
  body keyed with that secret.
- `artifact_webhook_test(id, webhook_id)` sends a test delivery
  (`kinds: ["test"]`); `artifact_webhook_list` / `artifact_webhook_remove`
  manage the rest.
- A receiver that needs a credential of its own gets ONE extra request
  header on every delivery and test: `header_name` + `header_value` on
  `artifact_webhook_add`, `artifact_webhook_test_url` and (url channels)
  `artifact_watch_channel_add`; CLI `--header "Name: value"`, or
  `--header-stdin` so the value stays out of shell history. The name is
  `Authorization` or `X-<Name>`; Agnes' own headers cannot be set. Use only a
  value the user gave you, never repeat it in chat, and expect only
  `auth_header_name` and `auth_header_set` back. It needs the server's vault
  key (`409 vault_key_not_configured` otherwise). A webhook cannot be edited:
  to change the header, remove it and add a new one (new signing secret).
  On a channel, `artifact_watch_channel_update` takes `header_name` +
  `header_value` to replace it or `clear_header=True` to remove it.

## Watches (any reader)

When the user wants to hear about changes to an artifact — including one
only shared with them — set up a watch rather than promising to check back.

1. `artifact_watch_channel_list()` — reuse a channel if one fits; its
   `surfaces` field says where an agent channel can deliver now.
   Otherwise create one:

   ```python
   artifact_watch_channel_add(
       name="policy-changes", target_kind="agent", agent="<one of the user's agents>",
       instruction="When an artifact changes, read the diff and tell me whether it affects my team.",
       deliver_to="agnes",          # or "telegram" / "slack" / "google_chat" if it reaches you
       digest_minutes=15,           # changes within this window arrive as one digest; 0 = each change
   )
   ```

   or `target_kind="url", url=...` for a signed POST instead. One channel
   serves any number of watched artifacts.
2. `artifact_watch_add(<link>, channel="policy-changes")` — events default
   to `["version"]`; add `"comment"` for comments the user may see.

The artifact's owner never sees a watch. Before each delivery Agnes checks
that the user can still read the artifact, and an agent channel runs the
agent as the user. Channels and watches must be created with the user's own
credential; a call from inside an agent sandbox is refused (`403`) — tell
the user to run it (for example `agnes artifact channel add ...` and
`agnes artifact watch add ...`) themselves.
