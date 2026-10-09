# Office-to-PDF fallback for chat uploads (TLA+)

`ChatPdfConversion.tla` models the conversion described in
[`GLOSSARY.md`](../../GLOSSARY.md) under **PDF Conversion**: one
`chat_upload_conversions` row per upload, the `chat-upload-pdf-convert` job
that fills it, the lazy lost-job reaper, the per-user pending cap and upload
supersede. Run it with the shared runner:

    formal/run_tlc.sh formal/chat_pdf
    VERBOSE=1 formal/run_tlc.sh formal/chat_pdf/ChatPdfConversion__pending_note.cfg

A `.cfg` whose first line is `\* EXPECT: violation <Invariant> — <reason>`
passes only when TLC reports exactly that invariant violated; every other
configuration passes only when TLC finds no error.

## Actions to code

| Actions | Code |
|---|---|
| `ResBegin`, `ResRead`, `ResEnterReady`, `ResEnterUnavailable`, `ResRecCheck`, `ResRecCas`, `ResTryStart`, `ResEnqueue` (one chat turn) | `app/chat/pdf_conversion.py::UploadConversions._resolve` |
| `ResEnterReady`, `ResEnterUnavailable` | `src/repositories/chat_upload_conversions_pg.py::enter_pending`: advisory transaction lock per owner, count of pending rows, `UPDATE … WHERE status = :expected` |
| `ResTryStart` | `chat_upload_conversions_pg.py::try_start`: same lock and count, `INSERT … ON CONFLICT DO NOTHING RETURNING`; an existing row counts only when pending |
| `ReapCheck`, `ReapCas`, `ResRecCheck`, `ResRecCas` | `app/chat/pdf_conversion.py::reconcile_row` and `reconcile_pending`, reached from `conversion_statuses` (`GET /api/chat/uploads`) and before every admission |
| `HCheck`, `HConvert`, `HRecheck`, `HInstallOpen`, `HInstallReplace`, `HFinish`, `HDone` | `app/worker/kinds_chat_pdf_convert.py::run_chat_upload_pdf_convert` and `_install_derived` (per-attempt partial file, `O_EXCL` create, copy, `os.replace` of that same file) |
| `Claim`, `Expire`, `ReapExhausted`, `Crash` | `src/repositories/jobs_pg.py` and `app/worker/runtime.py`: enqueue deduplicates on queued or running jobs, claim takes a queued job or a running one with an expired lease and attempts left, completion is fenced by the lease token |
| `SupStorage`, `SupRow` | `app/api/chat_uploads.py` supersede: `remove_upload_storage`, then the conversion row delete |

## Variables

`row` is the status of the conversion row (`none` when absent); `fresh` means
`updated_at` is within the two-minute reconcile grace; `job`, `attempts`,
`leaseLive` and `holder` describe the live or last job for the upload's
idempotency key; `pdf` is the derived file beside the upload (`absent`,
`complete`, `partial`); `stored` is whether the upload directory exists;
`soffice` is whether LibreOffice is installed; `hpc`/`hup` are the worker
handlers, `rpc`/`rup`/`rsnap` the chat turns, `epc`/`eup`/`esnap` the reaper.
`lied` and `everFailed` are ghost variables for the invariants.

## Abstractions

- One user; time is abstract, `Tick` ends the grace period.
- `check_source` refusals are not modelled: they finish the row in a terminal
  state in one step, the same shape as the missing-LibreOffice branch, which is
  modelled as `unavailable`.
- Size and mtime in the idempotency key never change, since uploads are
  immutable.
- `reconcile_pending` before `try_start` and `enter_pending` is the reaper
  actions, run at their own pace rather than inline.
- Each attempt copies into its own partial file, so the published file is only
  ever a finished one (`HInstallReplace`).

## Properties and configurations

| Property | Meaning |
|---|---|
| `CapRespected` | pending rows of live uploads never exceed `MaxPending` |
| `NoRevival` | a `failed` row of a live upload is never brought back |
| `ReadyMeansCompletePdf` | a `ready` row's PDF is never half-written |
| `HonestPendingNote` | a turn never says "being converted" after seeing a terminal row |
| `PendingTerminates` | every pending row is eventually finished or superseded |

| Configuration | Faults on | Result |
|---|---|---|
| `ChatPdfConversion.cfg` | two uploads, one turn and one handler at a time, supersede, reaper | safety invariants hold |
| `__one_upload` | one upload, two concurrent turns, two lane slots, worker crash and lease reclaim, supersede, reaper | safety invariants hold |
| `__liveness` | adds enqueue failure and LibreOffice installed later | `PendingTerminates` holds |
| `__lease_loss` | one upload, heartbeat loss so two handlers run it | `ReadyMeansCompletePdf` holds |
| `__soffice_installed_cap` | LibreOffice appears later, two uploads, one turn | `CapRespected` holds |
| `__soffice_installed_revival` | LibreOffice appears later, two turns on one upload | `NoRevival` holds |
| `__pending_note` | adds enqueue failure | `HonestPendingNote` is violated: a turn that loses the `job_lost` compare-and-set still enqueues and tells the agent "being converted"; the next turn corrects it |

When a file named in the code table changes, re-read the model and update it
in the same change.

Each safety configuration is the smallest one that still finds the original defect: with the pre-fix actions (an unguarded `reset`, one shared partial file) `__lease_loss`, `__soffice_installed_cap` and `__soffice_installed_revival` each report their invariant violated. The whole directory checks in about a minute.
