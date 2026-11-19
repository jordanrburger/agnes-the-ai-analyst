### Fixed
- **Two loops over different recipient lists can both use `as: item`.** A workflow with one loop over
  `prospects` and a second over `customers` used to save and then refuse every `$item.email` send at run
  time as an address nobody fixed. Each send now checks its address against the list of the loop it sits
  in.
- **A workflow step lists at most 20 websites, and saving says so.** A step with 21 to 50 hosts in its
  `profile.egress_allow` used to save and then fail to start, because the step's network accepts at most
  20. Saving now refuses it with `too_many_egress_hosts`.
- **A website's own plain-text 403 reaches the agent.** `web_fetch` failed with an internal error when an
  allowed site answered `403` with a plain-text page; it now returns that page with its status, and still
  refuses when the step's network itself denied the connection.
- **An agent step with a run limit over 24 hours starts.** Its network lease is now capped at the 24 hours
  the network accepts; the step used to fail to start.
- **A workflow that reads with a connection's tool needs a person to approve its outside writes.** A `tool.read`
  step, or an agent step that may call a connection's tool, now counts like reading a web page: every step that
  writes outside the workflow needs `approval: person` (`outside_write_needs_person`). An agent's approval used to
  be enough.
- **A workflow step's website list cannot be used to reach another site.** The step's network now checks that a
  TLS connection names the allowed host it was opened for and that a plain request's `Host` header does too, so an
  allowed name cannot front another site on the same CDN or ingress. It answers only the step's own sandbox, keeps
  the step's first network deadline when the sandbox starts again, and a sidecar cleaning up leftovers no longer
  touches another instance's step networks on a shared Docker host.
