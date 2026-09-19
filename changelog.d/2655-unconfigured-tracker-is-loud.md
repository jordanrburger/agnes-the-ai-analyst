### Fixed
- **An instance that mirrors no issue report to a support tracker now says
  so.** It accepted reports, forwarded none of them, told the reporters
  nothing was wrong, and looked identical to an instance that was never meant
  to mirror (#2655). Two surfaces, both only when it is genuinely ambiguous —
  reports exist AND the mirror cannot run: one log line per process naming
  every `AGNES_SUPPORT_*` variable that is missing and what it is for (never
  one per report, which is why `support_sender._post` stayed silent), and a
  notice on `/admin/issues`, where an operator actually looks at the queue.
  `AGNES_SUPPORT_CUTOVER_AT` counts as missing too: an instance with a URL and
  a secret and no cutover mirrors exactly as much as one with neither. An
  `AGNES_SUPPORT_INTAKE_SECRET` under 32 characters is reported as unset,
  because that is how it is treated. Mirroring nowhere stays a valid, silent
  configuration on an instance with no reports.
