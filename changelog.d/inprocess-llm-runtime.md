### Added
- **The server's own LLM calls can run on any provider through one in-process runtime.** With the new rollout
  switch `inprocess_llm_runtime` on (`/admin/server-config`, off by default), the structured calls configured
  under `ai:` (builders, corporate memory, session analysis, digests, artifact summaries and security review)
  and the personal artifact agent's wakes run on Pydantic AI inside the
  Agnes process. `ai.provider` gains `google` (Gemini API) and `openai` (OpenAI API), both with the AI key;
  `vertex` also serves Gemini models; `personal_agent.model` may name a model that is not Claude, served by the
  `ai:` provider. The runtime's own records price a model outside the Claude price table from `genai-prices`
  instead of at the most expensive Claude tier. Chat and sandboxed agent runs are unchanged. See
  `docs/llm-routing.md`.

### Internal
- Dependencies: `pydantic-ai-slim[anthropic,google,openai]` 2.61 is added, `anthropic` moves from 0.92 to 2.3
  (`>=1.12.1,<3`) and `openai` from 3.19 to 3.37 (`>=3.26.0`); `google-auth` is overridden to `>=2.56` over
  `kbcstorage`'s exact pin, the same way `urllib3` already is.
