### Fixed
- **A chat turn stopped mid-answer is now priced for what it generated.** Its
  LLM call row used to keep the handful of output tokens the provider reports
  in the first stream frame, so usage, cost reports and budgets missed the
  whole answer. The row now estimates output tokens from the streamed text
  (one token per four characters) and marks it with `priced_as.output_tokens_estimated`.
  A provider-reported count that is higher still wins.
