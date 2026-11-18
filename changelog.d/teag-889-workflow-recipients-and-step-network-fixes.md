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
