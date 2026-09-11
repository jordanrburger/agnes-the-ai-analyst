# Surviving a VM recreate — should a paused kai sandbox keep its files?

**Date:** 2026-09-12
**Status:** design for a decision; **not approved, nothing implemented**
**Verified against:** `0.101.0` (HEAD `8fd482b4b`), `kai-sandbox:1.0.0`,
`infra/modules/customer-instance` as of this date
**Related:** `docs/cloud-chat.md` → *Sandbox backend: E2B or local Docker*,
`services/apps_runner/kai_sandbox_gateway.py`

## 1. The question

Today a paused chat sandbox is a frozen container on the VM's Docker storage.
A VM recreate destroys it. The engine's next `connect` gets a 404, which it
reads as "build a fresh sandbox" — the conversation's *transcript* is safe in
the engine's Postgres, but everything the agent had in `/home/kai` (uploaded
files, generated charts, notebooks, whatever it installed) is gone, and the
next turn continues the conversation in an empty home.

The sandbox image already ships the machinery to fix this and Agnes does not
use it. The question is whether the fix is worth building.

## 2. What actually survives today

Verified against the module, not assumed:

| | survives a container recreate | survives a VM recreate |
|---|---|---|
| chat transcript (engine Postgres) | yes | yes |
| `/data` (state files, parquets, …) | yes | **yes** — a separate `google_compute_disk` attached to the VM (`main.tf:666`), on pd-ssd, with a daily snapshot policy |
| a paused sandbox's `/home/kai` | yes (it is the same container) | **no** — it lives in `/var/lib/docker` on the **boot** disk, which the recreate replaces |

The one that matters for this design is the middle row: **`/data` already
survives a VM recreate.** The module's own comment says so, at the
`allow_stopping_for_update` block: "The data disk would survive (it's a
separate `attached_disk`), but VM-local state … would not."

That reframes the problem. This is not "we need object storage to survive a
host rebuild" — it is "the sandbox's home is the only chat state we keep on
the disk that does not survive."

**Unverified, and it changes the sizing:** a paused container almost certainly
does not survive a plain *daemon restart* either (`docker pause` is a cgroup
freezer state; Docker does not restore it, and these containers carry no
restart policy — the gateway's `_inspect` would then see a non-running
container and remove it, which is the correct behavior for a dead sandbox but
means a VM reboot or an OOM-killed daemon loses homes too, not just a
recreate). Not `docker compose down`: sandbox containers are created through
the Docker API, not as compose services, so `down` does not remove them — it
cannot even remove the shared network while their endpoints are attached. I did
not test the restart question — it needs a throwaway host, not
the shared dev VM. **If it is true, the loss is far more frequent than "when we
recreate a VM" and that is the strongest argument for building this at all.**
Check it first; the rest of this design is downstream of the answer.

## 3. The mechanism already in the image

`kai-snapshotd` runs as root beside envd on **:49984**, TLS with the same
per-container certificate, authenticated by `X-Access-Token` =
`KAI_SNAPSHOTD_ACCESS_TOKEN` — a token the gateway already mints and installs
at create (`kai_sandbox_gateway.py::mint_credentials`, `_run_container`) and
then never uses. Read out of `kai-sandbox:1.0.0`:

- `GET /snapshot` → `/home/kai` as a tar stream, `application/x-tar`, with
  `./.cache`, `./.npm/_cacache` and `./.claude/debug` excluded. The status is
  **200 before tar reads a byte**, so a failure cannot change it: tar's exit
  code arrives in the `X-Tar-Exit` **trailer**, and a stream that ends without
  one must be treated as failed. `X-Kai-Sandbox-Id` is a normal header (not a
  trailer) so a caller can refuse a stream from the wrong sandbox before
  reading the body.
- `POST /restore` → the body through `tar -x` into the home, with
  `--no-same-owner --no-same-permissions` and a drop to uid/gid 1001, so a
  crafted archive cannot land a root-owned setuid binary. It answers when tar
  finishes: `422` with tar's stderr if the archive is rejected.
- One transfer at a time (the daemon's own mutex), and it never dials out —
  every request comes from the gateway.
- `POST /identity` exists for the operator's warm-pool case, where an adopted
  Pod cannot get its id from its env. Agnes's own pool does not need it: a
  spare is minted with the id it will keep.

So the transport is done, hardened, and reachable. What is missing is entirely
on the Agnes side: when to call it, where to put the bytes, and how a restore
gets back into the create path.

## 4. Where the archive goes

**Option A — `/data/kai-sandbox/homes/<id>.tar` on the VM's data disk.**
Survives a VM recreate (§2), rides the existing daily PD snapshot, needs no
credentials, no egress, no new failure mode, and the sidecar already writes to
that directory. Costs disk: dev's data disk defaults to 20 GB and prod's to
50 GB, and the watchdog alerts at 85% (`agnes-watchdog.sh:339`), so an
unbounded archive directory would eventually page someone. A fresh home is
16 KB; a real one is whatever the chat put there, which for an analytics chat
that uploaded a parquet is tens to hundreds of MB. Needs a retention rule
tied to the one that already exists: an archive is removed with its sandbox
record, and with `KAI_SANDBOX_PAUSED_MAX_AGE_S` (14 days) at the latest.

**Option B — GCS.** Survives the disk too, and is what the operator's gateway
does. It costs a bucket per instance, a service-account grant, egress for
every snapshot and restore, and a new class of failure (auth, network, bucket
policy) on the path a chat resumes through. Nothing in the Agnes single-host
deployment currently needs object storage; this would be the first thing.

**Recommendation: A.** B buys survival of the data disk, and the data disk is
already the most durable thing on the instance — snapshotted daily, and the
place every other piece of Agnes state lives. If `/data` is gone, the instance
has lost far more than some chat homes.

## 5. When the snapshot is taken

**Option 1 — at pause.** The reaper already holds the record's lock and is
about to `docker pause`; snapshot first, then pause. One archive per sandbox,
written exactly when the sandbox stops being used, which is the cheapest
possible cadence. Its blind spot is the crash: a VM that dies between the last
turn and the deadline loses everything since the previous pause.

**Option 2 — an end-of-turn checkpoint, as the operator does.** Bounds the
loss to one turn, at the cost of a tar of the whole home after every turn —
on the same container the next turn will use, and in a product where a turn
may have just written a large file. The gateway also has no notion of a turn:
it would have to infer one from the engine's `setTimeout` call, which is the
only end-of-turn signal that crosses this wire.

**Recommendation: 1.** Option 2's extra coverage is "the host died mid-chat",
and the pause deadline is short (the engine's 60 s idle grace), so the window
Option 1 leaves open is small. Revisit only if §2's daemon-restart question
comes back "yes, and it happens often".

## 6. How it fits the existing flow

Four touch points, all small, and none of them on the fast path of a create
that has no archive to restore:

1. **`reap_once`, the pause branch.** Under the record's lock, before
   `_pause_container`: stream `GET /snapshot` to
   `/data/kai-sandbox/homes/<id>.tar.part` and `os.replace` it into place —
   the same atomic-write discipline `_save` already uses. Refuse the stream if
   `X-Kai-Sandbox-Id` is not this sandbox; discard the file if the `X-Tar-Exit`
   trailer is missing or non-zero. **A failed snapshot must not block the
   pause** — the deadline still has to be enforced; log and pause anyway.
2. **Archive lifetime — and it must NOT be the record's.** The obvious rule
   ("remove the archive with the state file") is self-defeating: after a VM
   recreate, `_recover`/`_inspect` finds the container gone and calls
   `_forget`, so reconcile would erase the archive before the engine's next
   create could ever restore from it — on precisely the path this design exists
   to cover. An archive therefore outlives its sandbox record and needs rules of
   its own: a TTL, removal once a restore has consumed it, and an explicit
   delete when the chat is gone. A restore must also claim its archive
   atomically, or two creates for one chat race on it.
3. **`create_sandbox`.** The engine asks for a *new* sandbox after a 404; it
   does not ask for "the one that was at id X". So a restore needs the create
   to carry the previous sandbox's id, and the only thing that does is the
   metadata the engine already sends (`chatId`). That means keying archives by
   **chat**, not by sandbox id: `homes/<chatId>.tar`, written at pause,
   restored into a fresh container when a create arrives with the same
   `chatId`. This is the weakest part of the design, and validation does not
   rescue it: treating `chatId` as a safe *path component* is a different
   problem from treating it as *proof of ownership*. A caller who can present
   another chat's id — guessed, logged or leaked — would be handed that chat's
   uploaded and generated files, and nothing on this wire binds a caller to a
   chat. The key needs an unforgeable engine-issued binding before it is usable
   at all, which is a change on the engine side rather than here — see §8.
4. **The restore itself.** `POST /restore` to the fresh container, before the
   create answers 201. That puts a tar extract of an arbitrary-sized home on
   the create path — the path the warm pool (#2462) shortens from ~338 ms to
   ~58 ms — so it needs its own timeout and a fallback rather than a failed
   create. But the fallback **cannot be "you get an empty home"**: the helper
   extracts straight into `/home/kai`, so a 422 or a timeout leaves a
   *partially* restored one, and answering 201 over that hands the chat a
   workspace that is neither the old one nor a clean one. The fallback has to
   be a fresh container — restore into one the create can still throw away, or
   stage the extract somewhere the helper does not offer today.

## 7. What it costs

- ~150-250 lines in the gateway (snapshot streamer, restore caller, archive
  paths, retention), plus tests in the style of the existing ones: the TLS
  stand-in would need to serve `/snapshot` and `/restore` on a second port.
- One new knob family (`KAI_SANDBOX_HOME_ARCHIVE`, off by default, plus a size
  cap) and the compose/`.env`/docs lines that go with it.
- A new failure surface on resume, mitigated by making every failure degrade
  to today's behavior (an empty home) rather than to a failed create.
- Disk on `/data`, bounded by retention and a per-archive size cap.

## 8. Recommendation

**Do not build it yet.** Build it only if the §2 daemon-restart check says
paused homes are lost on ordinary restarts, not just on a VM recreate. Reasons,
in order:

1. **The frequency is probably low and is entirely under our control.** A VM
   recreate happens when the startup script changes. Prod and Cuesta see that
   rarely; dev sees it often, and on dev losing a chat's files is not
   expensive. The operator's k8s gateway needs snapshots because a Pod can be
   evicted or rescheduled at any moment by something that is not us — a
   single-host Docker deployment has no equivalent pressure.
2. **The §6.3 keying problem is the real work, and it is not obviously right.**
   Archives keyed by `chatId` mean the gateway starts interpreting
   caller-supplied metadata as identity — something it deliberately does not do
   today (metadata is stored and echoed, never acted on). Worse, it is
   identity with nothing behind it: a `chatId` is not proof that its bearer
   owns that chat, so the feature as keyed would hand one chat's files to
   whoever can present its id. That is a security review's worth of thought for
   a feature whose payoff is "a chat that was interrupted by a deploy keeps its
   scratch files".
3. **The cheap half of the value is free right now.** Say plainly in the docs
   what a recreate costs, and — one line in the deploy runbook — check
   `docker ps --filter label=agnes.kai-sandbox=1` before recreating a VM
   someone is chatting on. That is most of the user-visible benefit for none
   of the risk.

**If §2 comes back "restarts lose homes too", build Option A + Option 1**, and
treat §6.3 as its own decision — and lean towards the upstream one. Letting
the engine ask for a sandbox **by id** (a `connect` that may recreate) removes
the keying problem outright: the engine already knows the id it lost, that id is
already unguessable, and it is already the thing the gateway authenticates
against — so no caller-supplied metadata becomes identity. It is a change on the
engine side rather than here, which makes it slower to get and cheaper to be
right about.

## 9. Open questions

1. **Does a paused container survive a Docker daemon restart / VM reboot?**
   The one measurement that decides everything above. Needs a throwaway host.
2. **How big is a real chat's `/home/kai`?** A fresh one is 16 KB; a used one
   is unmeasured. A day of `du -sh` on dev's live sandboxes would size both
   the disk budget and the snapshot duration.
3. **Would upstream accept a `connect`-by-id that may recreate?** It removes
   §6.3 entirely and is a smaller change than it sounds — the engine already
   knows the sandbox id it lost.
