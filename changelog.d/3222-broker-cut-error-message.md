### Changed
- The broker's "streamed completion cut" warning now also carries the provider's own
  error message (bounded to 300 characters, control characters stripped) when the
  stream was cut by an in-band error event and the instance has content export
  enabled, so a long answer cut at ~16-19 KB can be traced to its root cause.
  With content export off the field is `None`; the ledger row records only the type.
