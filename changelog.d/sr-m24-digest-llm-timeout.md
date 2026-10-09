### Fixed

- SR-M24: A knowledge digest pass now counts its whole run, including listing and fingerprinting digests, against the pass budget and hands each LLM call the time left (`digests.llm.timeout_seconds`), so a slow or retrying provider can no longer keep the scheduled job running far past the limit an admin set.
