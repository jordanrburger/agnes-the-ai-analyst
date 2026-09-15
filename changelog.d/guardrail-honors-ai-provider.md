### Fixed

- Guardrail LLM review now honours `ai.provider: vertex` instead of inferring the provider from whether an API key happens to be set. An instance configured for Vertex that also had an `ANTHROPIC_API_KEY` in its environment — unused by every other LLM path there — sent store-submission review to the direct Anthropic API, so a review could fail on that workspace's spend cap while the rest of the instance ran fine on Vertex. `connectors.llm.factory.vertex_config_or_none` already owned this precedence ("explicit config wins"; a static key decides only when there is no `ai:` block); the guardrail path no longer re-decides it.
- A private Store item is no longer published as "Organization". The builder stamped `publisher_kind: organization` on anything an admin created, regardless of the private/everyone choice they had just made, so an author who chose Private saw an Organization trust mark on the card — reading as though the item had gone out to the company — even though the item really was owner-only. Private is now always self-published, enforced server-side in `create_entity` so every caller gets the same answer.
- A Private Store item is no longer sent through guardrail review when it is created. Review decides whether people other than the owner may reach a bundle, and a Private item is reachable by nobody else — so reviewing one at creation spent an LLM call on a question no caller can ask, and because nothing consumed the resulting `pending_llm` row the 30-minute stuck-review reaper flipped it to `review_error`, leaving the author looking at a failed review of something they never submitted. Review now happens when the item is published: creating it as `everyone` reviews at creation exactly as before, and an admin publishing a Private item reviews it from the admin Retry path, which accepts the new `unpublished` submission status for that purpose. The submission row still exists while unpublished — it is also the version record — and is deliberately absent from the admin queue's pending and needs-review filters.
- **A Private item can no longer be re-published as "Organization" after
  creation.** Creation coerces the pairing, but `PUT /api/store/entities/{id}/
  publisher` accepted `organization` for any visibility, so one admin call
  handed a hidden item the Organization trust mark back. That call is now
  refused with `409 private_entity_cannot_be_org_published` — refused rather
  than coerced, because unlike at creation the publisher was asked for
  explicitly and deserves an answer.
- **A selected-but-misconfigured Vertex instance fails instead of silently
  becoming Anthropic.** `vertex_config_or_none` returns `None` both when
  another provider is configured and when Vertex is configured with incomplete
  settings, so guardrail review fell through to a static `ANTHROPIC_API_KEY`
  on exactly the instances that had asked for Vertex. The configured provider
  is now resolved separately (`connectors.llm.factory.configured_provider`)
  and a Vertex selection validates its settings, raising the same error
  `create_vertex_extractor` raises rather than substituting a provider.
- **"Retry LLM" is offered for an `unpublished` submission.** The endpoint
  already accepted that status — a Private item defers its review until it is
  published — but the admin page hid the button for it, leaving the only path
  through the API.
