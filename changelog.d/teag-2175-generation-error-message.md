### Changed
- A failed LLM generation call now also puts the provider's own error message on its
  `llm generation` log line (bounded to 300 characters, control characters stripped) when
  the instance's content-export policy is `full` for that workload, so a `400` that the
  ledger can only record as `other` can be traced to its cause. With content export off or
  pseudonymized the field is absent, and the ledger's `error_reason` stays a closed list.
