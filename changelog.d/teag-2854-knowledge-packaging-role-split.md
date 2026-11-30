### Fixed
- **Knowledge packaging runs again on instances that split the API and worker processes.** The scheduler's
  `POST /api/admin/run-knowledge-packaging` lands on an `api` replica, which refused it with `501
  requires_worker_role`, so collections stopped being packaged and the built-in job showed Failed every run. The
  endpoint only enqueues the job, so it now enqueues on every process and a `worker` replica claims it, like the other
  enqueue-only admin runs.
- **Built-in jobs shows a job no worker picks up.** When a job of a built-in row's kind has been due for more than an
  hour and no worker has claimed it, Admin › Service workflows › Built-in jobs and `agnes admin jobs scheduled` show
  the row as failed with the time the job became due, instead of the last finished run.
