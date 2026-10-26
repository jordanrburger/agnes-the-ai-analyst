### Internal
- **Five quarantined tests gate again and three more flaky ones are fixed at the
  cause.** The image-disclosure linearity tests measure the thread's CPU time with
  a 5 ms floor on the small input, so a loaded runner no longer reads scheduler
  noise as superlinear growth; the analyst bootstrap server is handed an
  already-bound socket instead of a port that another process could take first;
  the real-SDK Bash timeout test's child publishes its pid file atomically. The
  other four quarantined tests were already fixed on `main` before they were
  quarantined; `tests/quarantine.json` is empty again.
