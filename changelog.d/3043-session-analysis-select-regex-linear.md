### Fixed

- Session analysis no longer stalls on adversarial transcript text. The "does this conversation contain code" check used two patterns with a super-linear worst case: `SELECT ... FROM` (a long run of `SELECT` with no `FROM` took seconds for ~100 KB) and a line-leading `import`/`from` (a long run of blank lines took minutes). Both are now linear-time scans with identical verdicts (#3043).
