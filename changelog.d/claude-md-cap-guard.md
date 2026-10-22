### Internal
- **Raising the root `CLAUDE.md` size cap now needs a person's approval.** A PR that raises
  `MAX_LINES` or `MAX_BYTES` in `tests/test_claude_md_router.py`, or otherwise changes that file, is taken
  back out of the merge queue unless a person, not a bot, approved its current head
  (`.github/workflows/claude-md-cap-guard.yml`).
