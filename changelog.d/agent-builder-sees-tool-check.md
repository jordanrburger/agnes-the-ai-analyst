### Fixed
- **The agent builder now sees the same tool check as the configuration panel.**
  Asked to "fix those errors", the builder used to guess, because the Works /
  Not available rows beside the panel never reached its context and the tools
  it can call refuse to inspect any agent but the one running them. The owner's
  tool check (each tool, its reason and its remedy) is now part of the builder's
  session context and of the one-shot turn, with the rule that those reasons
  come from grants and connection settings and are repeated, not worked around.
- **Pasting a screenshot into the agent builder no longer advises pasting it
  into the message.** The refusal for an image says the builder cannot read one
  yet and already sees the panel and the tool check, so the owner can describe
  what they see in words.
