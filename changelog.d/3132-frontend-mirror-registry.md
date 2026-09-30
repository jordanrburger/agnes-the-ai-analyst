### Internal
- **Pages that have both a React head and a `/_legacy` Jinja twin are now
  listed in `web/mirrors.json`.** `scripts/frontend_mirror_notice.py` turns an
  edit to either head, or to a stylesheet both load, into a note naming the
  other head and the command that compares the pair; the Codex post-edit hook
  runs it, and Claude Code runs it once it is added as a `PostToolUse` hook in
  `.claude/settings.json`. `tests/test_frontend_mirrors.py` fails a flipped
  page that is missing from the list or an entry that names a file that is
  gone.
