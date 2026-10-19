### Internal
- **Slow "waiting" tests no longer sit out real timeouts.** The tests that
  spent most of their time idle — a 20 s screenshot wait, a 15 s poll on a
  predicate that never became true, a 2 s Databricks poll per statement, a
  GCE metadata probe that blackholes off Google Cloud, a 30 s connect to a
  rebound fake DNS answer, readiness timeouts on sandboxes with mismatched
  test credentials — now inject the duration or wait on the real state.
  Production defaults are unchanged; the Databricks statement client's poll
  interval moves to a module constant.
