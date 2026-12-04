### Added
- **The Brain fast path and session sensitivity can score with a decision model.** A decision model is a
  small self-hosted model that answers yes/no questions about a text with a probability, over Kev's
  `/v1/systemone` API. Set `decision_model.url` and `.model`, store the token with
  `agnes admin decision-model-key set`, then choose it with the `brain_fast_path_scorer` and
  `session_sensitivity_scorer` switches. The fast path ships cutoffs for Keboola's Kev-4B trained on Agnes
  corrections (`kev-latest`), which on held-out conversations catches 90% of corrections while flagging 7.5%
  of other messages. Session sensitivity asks each category's question per piece at no LLM spend; its calls
  show in the LLM call ledger at $0. `python -m scripts.eval.sensitivity_agreement` compares it with the stored
  ratings before you switch. See [Decision model](/documentation/admin-guide).
