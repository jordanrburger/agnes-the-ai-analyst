### Internal
- A test policy in `CLAUDE.md` and `REVIEW.md` (tests are the exception, not
  the default) that reviewers recommend and CI does not enforce.
- CI: a diff no test names runs the repo-wide gates instead of the full suite;
  the route parity sweeps refuse raw 500s and run on every PR; the smoke run
  GETs every parameter-free OpenAPI and SPA route as admin and analyst.
