### Fixed
- **The macOS app builds again.** The app's bundled CLI leaves out the LLM SDKs its commands never use
  (`anthropic`, `openai`), but `pydantic-ai-slim`, added for the in-process LLM runtime (#5659), still
  required both, so the app's dependency closure check failed in the release build. The app now leaves
  out `pydantic-ai-slim` too.
