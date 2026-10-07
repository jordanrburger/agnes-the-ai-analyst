### Fixed
- Plugins and skills attached to an agent in the agent builder now reach the
  agent's sandbox. The builder saved them under their listing id, which the
  agent's scope check did not recognise, so every attached item was silently
  dropped. Existing agents pick up their attached items on the next run; an
  item still reaches the agent only while it is in the owner's own stack.
- The skill-reading tools no longer fail with a server error inside an agent
  run. Listing skills returns the agent's own scoped curated skills; reading a
  Store item's detail or authored markdown answers a typed
  `403 interactive_session_required`, and an item that is not approved answers
  `404`.
