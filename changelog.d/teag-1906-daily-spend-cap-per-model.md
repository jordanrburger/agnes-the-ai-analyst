### Fixed
- **The per-person daily chat spend cap now counts what each turn really
  cost.** It used to price every turn as Claude Opus 5 whatever model ran it,
  so people on cheaper models were stopped too early and Opus 5 and Opus 5.5
  chats could spend more than the configured cap. Each turn is now priced at
  its own model, with cache reads and writes, at the rates the LLM cost ledger
  uses; a chat on an OpenAI or Gemini model counts at that model's price. The
  cap value in `chat.daily_anthropic_spend_usd` is unchanged, so on Opus the
  cap is reached sooner than before.
