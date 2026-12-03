### Internal
- `scripts/verify_syncmap.py` warns on a line a PR adds inside an `async def` that calls a
  repository, a known synchronous wait or a same-module helper that makes one without `await`
  or a thread hop. It is advisory: the existing block on new async routes is unchanged.
