# OTLP ingest: store the batch first, process it after

Status: for approval · 2026-10-27 · reviewed by a builder check

## Why

The OTLP receiver (`app/api/otlp.py` → `src/session_telemetry/ingest.py`) does all of the session work before it answers the client. It decodes the batch, upserts client identities, resolves owners, locks private marks, merges events into `client_session_events` and stores the raw batch, all in one transaction. Whenever that work is slow, the client waits, and the receiver's eight slots per process fill up. From then on requests are refused (`503`) or the client gives up.

The work is slow for reasons that have nothing to do with the batch itself:
- lock waits on a session or identity row that another request or job holds (on 2026-10-27 at 08:28, eight backends waited about 13 s behind one long event update);
- slow database I/O;
- contention between the three uvicorn processes.

Between 20 and 23 October this cost 7.8 % of all export requests on one production instance. Claude Code keeps nothing, so a refused batch is a lost batch unless its retry is accepted. #5695 and #5702 widen the client's retry window, but they do not remove the cause.

The receiver should do only what an answer needs: authenticate, bound the size, store the body durably, and answer. All the session work moves to the worker, where a slow query delays a report by seconds instead of losing data.

## Goals

- A `200` from `/api/otlp/v1/*` means the batch is durably stored: committed synchronously, not with the `synchronous_commit = off` the current ingest uses.
- No session, event, identity or owner work in the request path. One insert per request.
- Every received batch is kept until processed, including batches that map to nothing today (which are currently thrown away whole, `ingest.py:55-56`). After processing, the raw store keeps what it keeps today: a batch that yields no events is not retained. Phase 2 of the health dashboard records the event numbers while processing, so it needs no replay.
- Processing retries transient errors on its own. A batch that cannot be decoded is kept, counted and shown, never dropped silently.
- Processing lag is visible: report freshness on the health dashboard.
- Privacy is unchanged: a private session's raw content does not outlive its processing (below).

## Non-goals

- Changing the session or event data model, or how ownership is decided.
- Changing the clients. The clients' timeouts are #5702.
- Surviving the app being down. A receiver that is not running cannot store anything. That is the proxy's part (#5703) plus deploying outside working hours. A dedicated ingest role that is restarted separately from the app is a possible later step, not this one.

## Anti-goals: it fails even if it works when

- The inbox grows without bound and fills the database's disk. On self-hosted Postgres that is the VM's data disk, which was at 86 % on the instance measured on 2026-10-27.
- Reports fall behind for minutes without anybody seeing it.
- A crash between processing a batch and removing it from the inbox counts that batch twice.
- Turning it off leaves batches stranded.

## Design

**Inbox.** A new Postgres-only table, written through a `src/repositories/*_pg.py` repository with an Alembic revision (rule 4). Each row holds:
- the received time, the signal, the token id and the token's user id;
- the folder fingerprint header, the body exactly as received (gzip kept as it is), the number of attempts, the last error, and a state (pending or failed).

The table name and column shapes are the builder's call.

**Receiver.**
- Authentication, the size bound and the slot semaphore stay as they are. The semaphore now only bounds memory.
- The receiver reads the body, inserts one inbox row with synchronous commit, and answers `200` with the empty export response.
- Inflating gzip and decoding move to the worker. A request whose body is not valid gzip or protobuf is still answered `200`. The exporter does not retry a `400` anyway, and the batch shows as undecodable on the dashboard instead of in a client log nobody reads.

**Worker.**
- A drain in the worker claims pending rows in received order (`for update skip locked`, several at a time) and runs today's `ingest()` on each, with the row's original received time. Then it removes the row and enqueues projections as today.
- Several worker slots may drain at once.
- Reprocessing a row after a crash must not count anything twice. Events are already idempotent through their key. The raw-batch copy and the counters must be made idempotent too, for example by the inbox id. The builder's call.
- Transient errors are retried with backoff. A row that keeps failing on a non-transient error is marked failed, and its error is kept.
- Failed rows expire after seven days, like raw batches, and do not count toward the byte cap. The cap counts pending rows only, so a run of bad batches cannot shut the receiver for everyone. The drain retries failed rows once after each deploy (a new app version), so a parser fix reaches them without an admin action.
- The drain gets worker capacity of its own. It does not queue behind the light lane, which today runs every light job, the session projection included, two at a time. On 2026-10-27 that lane was already the bottleneck: projections took 3.8 s on average, about 31 a minute, and reports fell more than three minutes behind with about 100 active people.

**Privacy.**
- Today a private session's batches are not kept raw. In the inbox, raw content exists only until the batch is processed, as it already does in memory today.
- A private mark needs no change to `PUT /api/upload/private-sessions/{id}`. Pending rows are processed after the mark, under the same private-mark lock the drain already takes (`lock_private_marks_in`). They are then stored scrubbed and without a raw copy, as later telemetry is today. That matches the route's contract, which already deletes raw batches asynchronously.
- A failed row that cannot be decoded cannot be tied to a session. It expires after seven days, like any raw batch.
- The inbox is never read by anything but the drain.

**Limits.**
- When the inbox holds more than a fixed number of bytes, the receiver answers `503` with `Retry-After: 1`, which the dashboard counts as refused. A fixed cap, not a setting, until a real instance shows it needs to differ.
- The cap is sized so that a stalled worker gives an admin hours, not minutes, to notice.
- The dashboard shows inbox depth, the oldest pending row and failed rows (report freshness).

**Rollout.**
- Behind the rollout switch `otlp_store_first` (`purpose="rollout"`, `default=False`), read on every request, so an admin can turn it on and off without a restart.
- While it is off, requests take today's path. The drain keeps running and empties whatever is still in the inbox, so turning it off strands nothing.

**Surfaces.**
- No new route. The existing ingest status (`GET /api/admin/telemetry/ingest`, `agnes admin telemetry ingest`, MCP `admin_telemetry_ingest_status`) gains the inbox: pending rows and bytes, the oldest pending row, and failed rows by reason. The switch can therefore be turned on before the dashboard exists, and inbox lag is visible from day one (rule 8 applies: REST, CLI, MCP and docs in the same change).
- The health dashboard (`docs/superpowers/specs/2026-10-27-session-telemetry-health-dashboard-design.md`) shows the same figures in report freshness. Its outcome ledger counts `accepted` as "stored in the inbox", and processing outcomes separately: processed, undecodable, failed.

## Order with the dashboard

This change and dashboard phase 1 both touch `app/api/otlp.py`. Store-first goes first, so the ledger is built once on the new receiver.

## Open for the builder

- Inbox table shape, drain batch size, worker concurrency, backoff, and the byte cap value.
- How reprocessing is made idempotent.
- Whether the raw-batch table (`telemetry_batches`) is written by the drain as today or replaced by the inbox plus a retention window. Either way, raw retention stays seven days.
- How the drain gets its worker capacity (a lane of its own or slots reserved for it), sized so it keeps up with the receiver at peak.
