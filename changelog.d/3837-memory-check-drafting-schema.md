### Fixed
- **Memory checks run on Anthropic and Vertex instead of ending "Checks
  inconclusive" two hours later.** The check-drafting request asked for at most
  two checks with a JSON-Schema `maxItems`, which Claude structured outputs
  refuses, so every draft failed with a 400 and each evaluation sat retrying
  until it was swept as `stale`. The Anthropic and Vertex extractor now drops
  the schema keywords structured outputs does not accept (`maxItems`,
  `minItems` above 1, string and number bounds) for every caller and states
  them in the field's description instead, as the Anthropic SDK does, and a
  drafting request the provider refuses outright ends the evaluation as
  `error` at once, with the provider's reason in the worker log. A proposal
  that ended `stale` this way can be checked again from its page on
  `/admin/improvement`.
