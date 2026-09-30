### Fixed
- **The bundled workspace guard is now honoured by Claude Code itself, not
  only by the docker chat runner.** `.claude/hooks/pre_tool_use.py` wrote its
  verdict as a top-level `permissionDecision`, which Claude Code ignores, so
  wherever Claude Code ran the hook on its own a `deny` or an `ask` changed
  nothing. The verdict is now nested under `hookSpecificOutput`, and a call
  the hook has no opinion on gets `{}` instead of `allow` — a PreToolUse
  `allow` would skip the permission prompt the call would otherwise raise.
- **The workspace guard no longer refuses a listing of the working directory
  written as an absolute path.** `find /work/outputs …` or
  `ls /home/<user>/workspace/…` matched the "outside the working directory"
  rule on its string prefix alone. A `find`, `ls` or `cat` now passes when
  every path it names is a literal absolute path that resolves, symbolic links
  followed, inside the project directory. A path that leaves through `..`, a
  relative path or a second root beside it, a `$VAR`, a command substitution,
  an unquoted glob or brace, and `find -exec` / `-follow` or `ls -L` are
  still refused.

### Changed
- **BREAKING** (`kai-agent` chat provider) **Commands the workspace guard
  refuses stop running, and commands it flags raise a permission request.**
  Refused: environment dumps (`env`, `printenv`), listing outside the working
  directory (`find /…`, `ls /etc`, `ls /home/…`, `cat /etc/…`, `cat /proc/…`),
  any command whose text names an `http(s)://` host outside the guard's
  allowlist, and deletes under `workspace/snapshots/` or `workspace/scripts/`.
  Asked first: `rm -rf`, force pushes, `DROP`/`TRUNCATE` and piping a download
  into a shell. It applies once the engine's Claude Code loads the workspace
  `settings.json`. Approval cards on the docker provider are unchanged. An
  operator workspace template that carries its own copy of the hook keeps the
  old shape until it is changed the same way; see `docs/cloud-chat.md` →
  *Security model*.
