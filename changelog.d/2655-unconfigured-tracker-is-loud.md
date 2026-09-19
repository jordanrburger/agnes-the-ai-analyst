### Fixed
- **An instance that mirrors no issue report to a support tracker now says
  so.** It accepted reports, forwarded none of them, told the reporters
  nothing was wrong, and looked identical to an instance that was never meant
  to mirror (#2655). Two surfaces, each only when it is genuinely ambiguous.
  The log gets a line on the next report that wants filing, naming every
  `AGNES_SUPPORT_*` variable that is unset or unusable and what each is for -
  at most one per distinct set of missing variables per process, so that an
  operator who fixes half of it still hears about the rest, and never one per
  report, which is why `support_sender._post` stayed silent. `/admin/issues` gets a notice whenever any report is still
  waiting for a tracker, which is the standing state the log cannot reach on
  an instance whose backlog is old and whose traffic has stopped.
  `AGNES_SUPPORT_CUTOVER_AT` counts as missing too: an instance with a URL and
  a secret and no cutover mirrors exactly as much as one with neither. An
  `AGNES_SUPPORT_INTAKE_SECRET` under 32 characters is reported as unset,
  because that is how it is treated. Mirroring nowhere stays a valid, silent
  configuration on an instance with nothing waiting.
