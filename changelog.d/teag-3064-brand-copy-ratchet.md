### Internal
- A guard stops new hardcoded "Agnes" product names in user-facing copy (web, server, CLI, Slack, docs); the
  existing ones sit on a baseline that only shrinks as each surface switches to the instance brand. The web app
  reads the brand through one helper, `brandNames`, instead of a fallback repeated on every page.
