#!/usr/bin/env bash
# formal/ holds TLA+ models of Agnes's concurrent state machines (the chat
# turn lifecycle, the worker job queue, leases, trigger dispatch). TLC, the
# TLA+ model checker, explores every interleaving of a bounded instance and
# reports the shortest trace that breaks an invariant.
#
# Run:   formal/run_tlc.sh                      # every spec dir under formal/
#        formal/run_tlc.sh formal/chat_turn     # one dir (or one .cfg file)
#        VERBOSE=1 formal/run_tlc.sh ...        # also print TLC output + traces
#        FORMAL_SLOW=1 formal/run_tlc.sh        # include *__slow*.cfg configs
# Needs Java 17+ and tla2tools.jar (TLA_JAR, default
# ~/.local/share/tla/tla2tools.jar).
#
# Naming: <Model>.cfg and <Model>__<variant>.cfg both check <Model>.tla.
# Verdict: a cfg whose FIRST line is
#   \* EXPECT: violation <InvariantName> — <reason>
# documents an accepted limit and passes iff TLC reports exactly that
# invariant violated. Every other cfg passes iff TLC ends with
# "No error has been found". Any mismatch exits non-zero.
#
# A model is a guard only while it still describes the code. Each .tla header
# maps its actions to file:function; when you change one of those files,
# re-read the model and update it in the same PR.
set -uo pipefail
jar="${TLA_JAR:-$HOME/.local/share/tla/tla2tools.jar}"
[ $# -gt 0 ] || set -- "$(dirname "$0")"/*/
meta="$(mktemp -d)"; trap 'rm -rf "$meta"' EXIT
rc=0
limit=()
if [ -n "${FORMAL_CFG_TIMEOUT:-}" ]; then
  [[ "$FORMAL_CFG_TIMEOUT" =~ ^[1-9][0-9]*$ ]] || { echo "FORMAL_CFG_TIMEOUT must be whole seconds, got '$FORMAL_CFG_TIMEOUT'" >&2; exit 2; }
  limit=(timeout --kill-after=10 "$FORMAL_CFG_TIMEOUT")
fi
for arg in "$@"; do
  if [ -d "$arg" ]; then cfgs=("${arg%/}"/*.cfg); else cfgs=("$arg"); fi
  for cfg in "${cfgs[@]}"; do
    dir="$(dirname "$cfg")"; name="$(basename "$cfg" .cfg)"; model="${name%%__*}"
    if [[ "$name" == *__slow* && -z "${FORMAL_SLOW:-}" ]]; then
      echo "SKIP  $name (slow; set FORMAL_SLOW=1)"; continue
    fi
    expect="$(head -1 "$cfg" | sed -n 's/^\\\* EXPECT: violation \([A-Za-z0-9_]*\).*/\1/p')"
    start=$SECONDS
    out="$(cd "$dir" && ${limit[@]+"${limit[@]}"} java -XX:+UseParallelGC -cp "$jar" tlc2.TLC -workers auto \
      -deadlock -metadir "$meta/$name" -config "$name.cfg" "$model.tla" 2>&1)"
    status=$?
    if [ ${#limit[@]} -gt 0 ] && { [ $status -eq 124 ] ||
       { [ $status -eq 137 ] && [ $((SECONDS - start)) -ge "$FORMAL_CFG_TIMEOUT" ]; }; }; then
      echo "FAIL  $name: timed out after ${FORMAL_CFG_TIMEOUT}s"
      rc=1
      continue
    fi
    got="$(sed -n 's/^Error: Invariant \([A-Za-z0-9_]*\) is violated.*/\1/p' <<<"$out" | head -1)"
    if [ -z "$got" ] && grep -q '^Error: Temporal properties were violated' <<<"$out"; then
      props="$(awk '/^PROPERT(Y|IES)/{f=1;next} /^[A-Z]/{f=0} f&&NF{print $1}' "$cfg")"
      [ "$(grep -c . <<<"$props")" -eq 1 ] && got="$props" || got="temporal"
    fi
    states="$(grep -Eo '[0-9,]+ distinct states found' <<<"$out" | tail -1)"
    if [ -n "$expect" ]; then
      [ "$got" = "$expect" ] && v=PASS || v=FAIL
      what="expected violation $expect, got ${got:-none}"
    else
      grep -q 'No error has been found' <<<"$out" && v=PASS || v=FAIL
      what="$([ $v = PASS ] && echo 'no error' || echo "error: ${got:-$(grep -m1 '^Error' <<<"$out")}")"
    fi
    echo "$v  $name: $what (${states:-? states}, $((SECONDS - start))s)"
    [ -n "${VERBOSE:-}" ] && echo "$out"
    [ $v = PASS ] || rc=1
  done
done
exit $rc
