### Internal
- TLA+ models of the chat turn lifecycle, the chat submit claim, delegation
  depth, the worker job queue, the session-topics fit, agent-trigger dispatch
  and the leader lease now live under `formal/`, each describing the code as
  fixed by the pilot's fix PRs. A new advisory `formal-models` workflow
  model-checks them with a pinned TLC on pull requests that touch a modelled
  file and weekly; `formal/run_tlc.sh` runs them locally, and configs that
  document an accepted limit are marked with an `EXPECT: violation` line.
