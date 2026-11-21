# Keeping the event loop free

The rule, its two parts (a synchronous wait always leaves the loop; CPU work
that can exceed 10 ms on production-size input leaves it) and its enforcement
live in [`CONTRIBUTING.md` → "Keep the event loop free"](../CONTRIBUTING.md#keep-the-event-loop-free);
reviewers apply [`REVIEW.md` section 10](../REVIEW.md#10-no-blocking-work-on-the-event-loop).
This page is the how-to.

## How to offload

- An HTTP route or a dependency that does blocking work and needs nothing from
  the running loop (no `await`, no `asyncio.create_task`, no loop-local state,
  no `ContextVar` binding) is a plain `def`, which FastAPI runs in the AnyIO
  threadpool; cheap code that needs the loop stays `async def`. A WebSocket
  endpoint stays `async def` (FastAPI awaits it directly, so a `def` one runs
  on the loop and then fails) and offloads its blocking steps; its
  `def` dependencies are still offloaded. A `ContextVar.set()` in a `def`
  dependency changes only the worker's copy of the context and is lost on
  return (`app/auth/view_as.py`), so a `ContextVar` later code reads is set in
  the request's own task; mutating the shared `request.state` from a `def`
  dependency is fine (`get_current_user` does it). Before turning an
  `async def` route into `def`, find its direct Python callers: one that
  awaits it or passes it to `asyncio.run` breaks (`update_agent` in
  `app/api/agents_admin.py` has three). FastAPI offloads a `def` route or
  dependency only when it invokes it; async code that calls one directly runs
  it on the caller's loop, where the usual wait and CPU rules apply (a
  blocking dependency called that way needs its own offload, as in
  `app/api/computers_view.py`). A sync `yield` dependency runs its
  setup and its teardown in separate worker calls, so it keeps a thread-affine
  resource (a `threading.RLock`, a thread-local) inside one of them.
- FastAPI reads, decodes and validates a JSON request body on the loop,
  before a `def` handler starts, and `await request.body()` also joins every
  chunk into one buffer there. A new endpoint whose body FastAPI buffers and
  parses this way gets a byte limit small enough to keep that under 10 ms,
  which also holds without `Content-Length`. Adding or lowering a limit on an
  existing endpoint is an API contract change (valid requests it accepted
  must still pass; JSON escaping can make them several times larger on the
  wire, `app/middleware/artifacts_body_limit.py`); where accepted bodies are
  too large for the loop, receive the chunks asynchronously and move the
  join, decoding and validation off it instead. An endpoint
  that supports large uploads keeps its configured limit, enforces it as the
  bytes arrive (as `upload_asset` in `app/api/artifact_assets.py` does), and
  offloads writing and parsing the chunks (that handler still writes its spool
  file on the loop, which is not the pattern to copy); moving parsing into the
  handler is an API contract change (see below).
- Otherwise offload the blocking part with `run_in_threadpool`
  (`starlette.concurrency`) or `anyio.to_thread.run_sync`, both on the AnyIO
  threadpool, or `asyncio.to_thread`, which uses the loop's default executor
  instead.
- A background loop that should wait for an in-flight call at shutdown uses
  `to_thread_drain_on_cancel` (`app/api/health_probes.py`). Its wait is bounded
  by the shared shutdown budget and then abandons the thread, so a resource it
  closes afterwards must survive a call that is still running.
- A single native call that holds the GIL for more than 10 ms starves the loop
  from a worker thread too, because the server's 1 ms GIL switch interval
  (`app/main.py`) cannot interrupt it: a long `re` match
  (`app/chat/structured_output.py`), a one-shot `json.dumps` of a very large
  object. Run it as a subprocess, bound the algorithm, or encode in steps. A
  subprocess call (`anyio.to_process.run_sync`) pickles its arguments and
  unpickles its result in the caller, on the loop, so that transfer counts
  against the 10 ms too: pass a small input reference and build the large
  object in the child.
  Heavy CPU work in a thread can still starve the loop in practice: dulwich
  pack generation did, and moved to a `git http-backend` subprocess
  (`app/marketplace_server/git_router.py`).
- FastAPI serializes and renders an ordinary materialized return value on the
  loop even for a `def` route (a sync generator streamed as JSON Lines is
  encoded item by item in the threadpool). A route that returns a materialized body large enough to take more
  than 10 ms to encode produces the final response bytes off the loop
  (serialization and the character encoding both, since `Response` encodes a
  `str` when it is constructed) and returns a `Response` of those bytes: in a
  thread when the encoder releases the GIL or encodes in bounded steps, in a
  subprocess when one call holds the GIL longer (a one-shot `json.dumps` of a
  very large object does). A streamed response stays streamed, with the
  blocking read or the encoding of each chunk offloaded where the chunk is
  produced (`app/api/data_apps_proxy.py`). The gzip middleware
  (`app/middleware/gzip.py`) then compresses an eligible body on the loop when
  it selects gzip, so measure the production-size response with gzip
  negotiated too (check that it carries `Content-Encoding: gzip`), and when compression exceeds 10 ms, compress off the loop
  while keeping content negotiation and streaming.
- Replacing FastAPI's own request parsing or response handling with your own
  (a raw `Request` instead of a body parameter, a returned `Response` instead
  of a model) is an API contract change, because FastAPI no longer does that
  work for you. The PR compares, before and after: status codes and error
  envelopes for valid, malformed, wrongly typed and invalid input (including
  a route's own validation handler), accepted content types, the order of
  refusals against auth dependencies, `response_model` validation and
  filtering, status code, headers, cookies, no body for `1xx`/`204`/`205`/`304`,
  and the operation in `tests/snapshots/openapi.json`. A large invalid body can
  also produce a large error response, built by the app's async validation
  handler on the loop.

## What the move changes

**Moving work off the loop is a behaviour change.** The PR description lists
what the loop guaranteed and how each holds after the move:

- atomicity: code between two `await`s ran without interleaving with other
  tasks on that loop; in a thread it runs alongside them and other threads, so
  state shared with those needs its own synchronization or stays on the loop;
- ordering of its side effects against other tasks;
- lock scope: an `asyncio.Lock` held across `await run_in_threadpool(...)`
  still serializes the calls when every caller goes through it, until the
  owning task leaves the `async with`. AnyIO shields the wait for a started
  worker from its own cancel scopes, but a direct `Task.cancel()` can unwind
  the lock while the worker still runs. The lock does not guard state that
  other threads touch directly, and the loop never waits on a
  `threading.Lock`;
- where a wait blocks: Agnes sets the AnyIO threadpool to 200 threads by
  default (`AGNES_THREADPOOL_SIZE` in `app/main.py`; AnyIO's own default is
  40), and `asyncio.to_thread` uses a separately sized executor; once the
  default limiter's tokens are taken, every later call that shares it queues
  (the teardown of a sync `yield` dependency has its own limiter and does
  not). A fresh Postgres checkout moved off the
  loop waits for a worker slot when the pool keeps connections reserved for
  the loop (`src/db_pg.py`), and can now time out there. Inside
  `bound_transaction()` an offloaded call instead borrows the transaction's
  connection from the inherited context, and the owner can close it while the
  worker still uses it, so the whole transaction moves into the worker;
- cancellation: cancelling the awaiting task does not stop the thread, so its
  side effects can land after the caller gave up;
- context: in a thread offload `ContextVar` values flow into the worker but
  changes made there do not flow back; a subprocess gets its pickled arguments
  but not the parent's request context (no view-as ticket, no bound
  transaction), and a reused worker can still hold bindings from an earlier
  call, so the parent resolves authorization and passes the authorized inputs. Objects
  bound to the loop or the request (asyncio primitives, a connection that is
  not thread-safe) stay on the loop side.

## Finding offenders

To find offenders, read the per-route loop CPU (`loop_cpu_ms_sum` in
`worker_route_minutes`) and the per-process loop lag (`worker_load_minutes`)
through `agnes admin telemetry worker-load`
([API worker load](observability.md#api-worker-load)). The
`worker_load_metrics` switch is off by default and the metrics are
Postgres-only, so turn it on before the window you want to observe. A
synchronous wait can show as loop lag while the route's loop CPU stays low,
but lag is sampled every 250 ms, so a short wait between samples may not show
at all. A route whose `loop_cpu_ms_sum` divided by its request count stays
above 10 ms is worth investigating first, but the figure sums the timed
stretches of the route's own task (routing, dependencies, handler, response)
and averages away rare long stalls, while middleware and response work the
framework runs in a task of its own (a streamed body) can stall the loop
without raising it. A CPU violation is established by measuring one
uninterrupted synchronous stretch on production-size input; a synchronous
wait is a violation as soon as it runs on the server loop, whatever its
measured time.

## Incidents

The first `GET /openapi.json` of each
process stalled its loop for 20-24 s on a production instance (fix proposed
in [#7936](https://github.com/keboola/agnes-the-ai-analyst/pull/7936); until
it lands, `openapi_spec` in `app/main.py` is the anti-pattern, not an example), the
hourly semantic auto-draft sweep for 7-11 s
([#7885](https://github.com/keboola/agnes-the-ai-analyst/pull/7885)), a
Library bundle dry-run for 2-3 s per request
([#7824](https://github.com/keboola/agnes-the-ai-analyst/pull/7824)), and
`GET /api/library` counting facts on the loop
([#6683](https://github.com/keboola/agnes-the-ai-analyst/pull/6683)).
