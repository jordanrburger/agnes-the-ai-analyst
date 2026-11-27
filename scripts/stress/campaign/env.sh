: "${STRESS_TARGET_SSH:?STRESS_TARGET_SSH is not set (command prefix that runs a remote command on the target)}"
: "${STRESS_GENERATOR_SSH:?STRESS_GENERATOR_SSH is not set (command prefix that runs a remote command on the generator)}"
: "${STRESS_TARGET_HOST:?STRESS_TARGET_HOST is not set (public host name of the target instance)}"
: "${STRESS_TARGET_APP_DIR:?STRESS_TARGET_APP_DIR is not set (compose directory on the target)}"
: "${STRESS_TARGET_STATE_DIR:?STRESS_TARGET_STATE_DIR is not set (root-only directory on the target for backups and the admin token)}"
: "${STRESS_REMOTE_DIR:?STRESS_REMOTE_DIR is not set (work directory under the login home on both hosts)}"
: "${STRESS_RUNS_DIR:?STRESS_RUNS_DIR is not set (local directory for run results)}"
STRESS_DETACH_SECONDS=${STRESS_DETACH_SECONDS:-20}
STRESS_TOOLS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
eval "TARGET_SSH=($STRESS_TARGET_SSH)"
eval "GENERATOR_SSH=($STRESS_GENERATOR_SSH)"
REMOTE="\$HOME/$STRESS_REMOTE_DIR"
tg() { "${TARGET_SSH[@]}" "$1"; }
lg() { "${GENERATOR_SSH[@]}" "$1"; }
lg_detached() {
  lg "$1" </dev/null >/dev/null 2>&1 &
  local pid=$!
  sleep "$STRESS_DETACH_SECONDS"
  kill "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null || true
}
push() {
  local side=$1 source_dir=$2
  shift 2
  tar -C "$source_dir" -cf - "$@" | "$side" "mkdir -p $REMOTE && tar -C $REMOTE -xf -"
}
target_sudo() {
  local script=$1
  shift
  local args=""
  for a in "$@"; do args+=" $(printf '%q' "$a")"; done
  tg "sudo env STRESS_TARGET_APP_DIR=$(printf '%q' "$STRESS_TARGET_APP_DIR") STRESS_TARGET_STATE_DIR=$(printf '%q' "$STRESS_TARGET_STATE_DIR") sh $REMOTE/on_target/$script$args"
}
