### Internal
- The web app gains a `TranscriptView` pattern that renders a conversation as collapsible turns with grouped tool calls, and a staged React head for the admin session transcript page (`/admin/sessions/{username}/{session_file}`) built on it. The live page is still the Jinja one.
- A staged or SPA page may now have several path parameters when its entity checks them all; the session transcript page is the first.
