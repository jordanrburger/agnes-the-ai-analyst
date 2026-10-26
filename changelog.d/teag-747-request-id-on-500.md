### Fixed
- **An internal server error now carries its request id.** A 500 answer's
  `request_id` field, its `x-request-id` header, the "Reference" on the error
  page and the server's log line for the error all name the failing request,
  so support can find it in the log; before, the field was `null` and the
  header and log id were missing.
