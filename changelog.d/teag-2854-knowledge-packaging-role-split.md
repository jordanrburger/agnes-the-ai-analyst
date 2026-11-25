### Fixed
- **Knowledge packaging runs again on instances that split the API and worker processes.** The scheduler's
  `POST /api/admin/run-knowledge-packaging` lands on an `api` replica, which refused it with `501
  requires_worker_role`, so collections stopped being packaged and the built-in job showed Failed every run. The
  endpoint only enqueues the job, so it now enqueues on every process and a `worker` replica claims it, like the other
  enqueue-only admin runs.
