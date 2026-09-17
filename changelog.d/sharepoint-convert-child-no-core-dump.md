### Fixed
- **SharePoint crawler: a conversion worker that dies from a native crash is
  reported as a crash right away, and never leaves a core dump.** Each forked
  conversion child now marks itself non-dumpable (`prctl(PR_SET_DUMPABLE, 0)`,
  plus `RLIMIT_CORE = 0`) right after fork. Before, the kernel wrote the
  child's core dump first — tens of seconds for a small child, minutes for one
  forked from a multi-GB crawl parent — while the parent saw neither a reply
  nor EOF, so a `worker_crash` could run into the per-item timeout and be
  retried under the wrong failure class, and a plain-file `core_pattern` left
  the dump on disk each time. The same latency is why the crawler's SIGABRT
  crash tests took 40–80 s each on CI (piped `core_pattern`, which ignores
  `ulimit -c`) and intermittently hit pytest's 60 s timeout.
