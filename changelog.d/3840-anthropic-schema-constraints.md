### Fixed
- **Memory checks draft again on the Anthropic provider.** Every check-drafting call was refused with
  `400 invalid_request_error` because its schema capped the array of checks with `maxItems`, which Anthropic's
  structured output does not accept, so under `approval_policy: auto` no proposal was ever verified or
  applied. The Anthropic provider now drops the JSON-schema constraints that structured output rejects
  (`maxItems`, string lengths, numeric bounds, `minItems` above 1) before sending, for every caller.
