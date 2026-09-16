### Internal
- Follow-ups on the composer pre-warm, from review: a brand-new conversation now pre-warms too
  (the composer is focused at page load, before any session id exists, so focus alone never fired
  for one — the trigger moved to where a conversation becomes the current one), the browser-side
  guard is a 20 s gap rather than a page-lifetime latch so a chat re-warms after the engine parks
  its sandbox, and a provider that would only no-op is asked BEFORE anything is scheduled so it no
  longer reports `started: true` or writes an audit row for work nobody did.
