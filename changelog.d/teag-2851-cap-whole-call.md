### Fixed
- **An agent step no longer spends past its budget on its last answer.** The
  broker estimated a request's input at four characters a token, but the
  current models' tokens average about three, so the input was priced too low
  and a capped answer passed the budget: a step with 0.08 USD spent 0.0841 USD
  (0.06 USD spent 0.0641 USD). When the budget is tight the broker now asks the
  provider for the exact token count and caps by it (the same step stops at
  0.0800 USD), and counts the text added since the previous call as a cache
  write, not a cache read. Where no count is available it caps by the
  request's size, which stops sooner.
