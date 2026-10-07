### Changed
- **Long agent runs no longer hold up scheduled maintenance jobs.** Background
  agent responses (`agent_response` jobs, up to 30 minutes each) now run on
  their own worker lane, `agent`, with four slots, instead of sharing the two
  `light` slots with wallet reconciliation, marketplace sync and the other
  scheduled kinds. A worker with `AGNES_WORKER_LANES` unset runs
  `heavy`, `light` and `agent`; a deployment that lists lanes explicitly must
  add `agent`, or agent responses stay queued. `agnes admin process restart
  worker --lane agent` addresses it.
- Worker job handlers now run on the worker's own thread pool, sized to its
  lane slots, so long handlers can no longer exhaust the shared thread pool
  that lease renewal and health probes use.
