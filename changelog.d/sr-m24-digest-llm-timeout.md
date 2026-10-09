### Fixed

- SR-M24: A knowledge digest pass now hands each LLM call the time left in the pass budget (`digests.llm.timeout_seconds`), so a slow or retrying provider can no longer keep the scheduled job running far past the limit an admin set.
