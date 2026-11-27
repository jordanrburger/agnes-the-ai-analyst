lock_run_dir() {
  exec 9>>"$RUN_DIR/launch.lock"
  python3 -c 'import fcntl, sys
try:
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(1)'
}
