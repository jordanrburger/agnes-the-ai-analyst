### Added
- **Session analysis no longer counts a correct refusal as a failure.** A failed conversation in which
  the assistant rightly withheld someone's private information, a credential or something an instance
  rule forbids is marked a Correct Refusal: it stays failed but leaves the success and failure rates,
  recurring-failure issues and Topic Findings, and the Session analysis page counts it beside the probe
  count, marks the row and filters on it. A missing source stays a failure. Behind the
  `session_analysis_correct_refusal` switch (off by default), with its own model setting; one small AI
  call per failed conversation, from its stored summary. `agnes admin session-analysis correct-refusals`
  shows the labels and the cost without storing them; `--store` saves them. See
  `docs/session-analysis.md` → *Correct Refusals*.
