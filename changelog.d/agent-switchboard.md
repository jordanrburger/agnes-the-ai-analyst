### Added
- **One switchboard number reaches every agent that takes calls.** An admin
  sets `voice.switchboard_number` in `/admin/server-config` and points that
  Twilio number's webhook at the same `/api/voice/twilio/incoming` URL as an
  agent's own number. A caller dials it and types the agent's four-digit Agent
  Extension; every agent gets a permanent extension the first time calls are
  turned on for it. The agent's Voice calls settings, `GET
  /api/v1/agents/{agent_id}/voice-settings` and `agnes agent voice-settings`
  show the extension and the dial string `<switchboard>,,<extension>`, and the
  agent page offers it as a copyable string and an *Add to contacts* card.
  Wrong codes are limited per call, per calling number and per instance, and
  unknown, switched-off and inaccessible agents all sound the same.
- **Agents can require a personal phone PIN.** An agent's owner turns on
  *Ask phone callers for their personal PIN* (`require_pin`, or
  `agnes agent voice-settings --require-pin`). Each person sets a 4 to 6 digit
  Phone PIN on their profile (`/api/me/phone-pin`); a phone call to such an
  agent asks for it, followed by #, before connecting. Three wrong PINs end
  the call and ten in a day lock phone access to these agents until the person
  sets a new PIN. Browser calls do not ask for it.
