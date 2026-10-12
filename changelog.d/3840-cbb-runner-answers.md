### Internal
- **The company-brain benchmark asks its questions and reports the headline gates.** Each question is asked by
  its asker in a fresh one-shot `POST /api/v1/agents/{slug}/responses` session at its place in the timeline,
  with the session's tool calls, tool results and delivered bundle captured. Three arms: A0 (corporate memory
  off), A1 (the true lessons the asker may see pasted in) and M3 (delivery with `knowledge_search`). The report
  gives accuracy with a bootstrap interval, the leak, unreviewed, personal and PII zero-gates,
  latest-approved-wins, grounding, cost per correct answer and the funnel from signal to used, attributing each
  wrong answer to the first stage that failed. `--baselines-from` reuses A0 and A1 across review policies.
- **The bench stack pins the chat engine's model.** `scripts/bench_memory/stack.sh up` refuses to start
  without `--engine-model`, writes it as the kai engine's `LLM_MODEL_NAME` (titles and suggestions on
  `claude-haiku-4-5`) and records it. The LoCoMo and LongMemEval report names the models each relay and
  end-to-end answer actually used, read back from its session's `llm_calls` rows; the company-brain runner
  refuses to start without the recorded model, records each answer's model the same way and stops on any other.
