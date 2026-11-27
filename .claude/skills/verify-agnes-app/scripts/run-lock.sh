lock_run_dir() {
  local python="$ROOT/.venv/bin/python"
  [[ -x "$python" ]] || python=python3
  exec 9>>"$RUN_DIR/launch.lock"
  "$python" -c 'import fcntl, sys
try:
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(75)'
}
