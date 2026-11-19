### Added
- **One LLM gateway, one row in the AI providers list.** An "Other compatible service" provider can now also speak
  the Anthropic format (`ai.providers.<name>.anthropic_base_url`), and chat's Claude calls can go to it
  (`chat.llm.gateway.provider`) with the provider's own key, so a LiteLLM-style gateway no longer needs a second
  address and key. The provider's row shows "Chat's Claude calls" and no separate chat row appears; the Add and
  Edit provider form has an "Also speaks the Anthropic format" control and the row a "Send chat's Claude calls
  here" action (behind the AI settings redesign switch; the backend keys work regardless). Chat moves from its
  next message. Existing gateways keep working unchanged. See `docs/llm-routing.md`, Chat through an LLM gateway.
