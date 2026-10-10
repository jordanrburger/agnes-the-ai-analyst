### Internal
- **Memory benchmark dev tier.** `python -m scripts.bench_memory all --tier dev` measures memory changes during
  development for under $10 a run, in about 15–20 minutes.
  - It asks a frozen slice of 31 questions (`scripts/bench_memory/dev_manifest.yaml`), so runs are comparable.
  - It re-runs only the Memory Notes arms against cached baselines.
  - It stops before passing `--max-usd` (default 10), and reports the measured spend.
  - It compares each run with the previous dev run, with a 95% interval and n, and flags small moves as noise.
