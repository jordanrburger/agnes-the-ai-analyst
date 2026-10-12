### Internal
- **The company-brain benchmark replays Example Outfitters through the real memory pipeline.**
  `python -m scripts.bench_memory cbb` provisions the corpus's people, groups, memory domains, curators
  and per-dataset data packages through the admin API, then walks the conversations in timeline order:
  upload as each author, drain session analysis, check every thread's facets and signal capture, run the
  improvement agent through the jobs API and review the proposals under `scripted-oracle`,
  `approve-all` or `auto`. The report gives each lesson's funnel to `approved`. The regression tier
  gains leak, personal-preference and in-audience questions, and two seed conversations under
  `scripts/bench_memory/cbb/seeds/`. `stack.sh reset` gives the bench stack a fresh instance.
