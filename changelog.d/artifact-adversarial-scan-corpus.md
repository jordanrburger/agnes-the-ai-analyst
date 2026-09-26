### Internal

- Pinned the deterministic artifact code-review scanner against an archived
  adversarial corpus (34 real viewer-mode exfiltration attempts plus one clean
  control) so a change that quietly loosens a scan rule is caught in CI. The
  corpus keeps the non-network sinks the scanner is intentionally blind to and
  records, per file, which defense layer (scanner / LLM review / CSP sandbox) is
  the one that stops it.
