### Fixed
- **A white-labelled instance no longer introduces itself as Agnes in its
  first five minutes.** The guided tour's every card header ("Agnes is
  showing you around"), its final card's "Take Agnes to my tools" button and
  description, the rail's "Take Agnes to your tools" checklist entry and its
  "why" copy, and the first greeting in a new conversation ("Hi, I'm Agnes")
  were plain JS literals with no per-request brand fallback of their own —
  invisible to the `{{ instance_brand or 'Agnes' }}` seam that already
  covers server-rendered prose. All now read the operator's configured
  brand, reaching it through a new `window._agBrandShort` global (stamped by
  every page, since the guided tour has no server-rendered element of its
  own to read a brand attribute off before it can be loaded).
- **Page titles and the sign-in page's product name no longer show "AI
  Harness" once an instance is branded.** `instance.name` (the deployment
  display name behind every page's `<title>`) falls back to a literal
  placeholder — the same one `config/instance.yaml.example` ships for that
  key — that a template-level `config.INSTANCE_NAME or '<default>'` chain
  could never see past, because a default value is not an absence. An
  instance that customized `instance.brand` (a logo, brand copy) but left
  `instance.name` untouched, or copied the example without editing that one
  line, now has its page titles and login-page heading carry the brand
  instead. An instance that customized neither keeps the generic,
  vendor-neutral "AI Harness" placeholder, unchanged.
