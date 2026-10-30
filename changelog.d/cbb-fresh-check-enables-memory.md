### Internal
- The company-brain benchmark (`python -m scripts.bench_memory cbb`) runs on a
  fresh stack again: it turns `corporate_memory_v2` on before its
  fresh-instance check, which reads `/api/memory/items` and was answered with
  409 `feature_disabled` while memory was still off. It still refuses an
  instance that already holds memory items or proposals.
