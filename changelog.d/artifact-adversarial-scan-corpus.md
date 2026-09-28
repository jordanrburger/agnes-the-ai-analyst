### Internal

- Pinned the deterministic artifact code-review scanner against an archived
  adversarial corpus of 34 documents (32 viewer-mode exfiltration/evasion
  payloads plus two legitimate controls) so a change that quietly loosens a
  scan rule — down to a single finding's severity — is caught in CI. The corpus
  keeps the non-network sinks the scanner is intentionally blind to and records,
  per file, which defense layer (scanner / LLM review / CSP sandbox) stops it.
