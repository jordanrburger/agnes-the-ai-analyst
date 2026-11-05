### Internal
- **The evaluator has a generated company for the Test B redesign.** `python -m scripts.eval.wide_company` builds about 5,000
  messy documents and 40 tiered cases from separate truth tables, checks every case and fact against the text, and proves a
  stack can take them, all without a model call. See `docs/eval/company-brain-evaluator-runbook.md`.
