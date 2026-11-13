#!/usr/bin/env bash
# agnes-metadata-harden.sh <docker-network> <what>
#
# Block the containers on one Docker bridge from reaching the cloud metadata
# server (169.254.169.254) at the host firewall. A container on that bridge
# runs code the deployment does not trust — a hosted data app, a chat sandbox
# — and on a plain bridge it could otherwise read the VM's service-account
# token from the metadata server and use every permission that identity has.
# Process hardening inside the container (cap_drop, no-new-privileges) does
# nothing about network reach, so this is enforced in DOCKER-USER, the
# Docker-provided FORWARD hook evaluated before SNAT, where a container's real
# source IP still matches and a compromised container cannot undo the rule.
#
# SOURCE-scoped to the named bridge's subnet(s), never a blanket block: the
# Agnes app container legitimately reaches the metadata server (GCE-metadata
# auth for BigQuery etc.) over its `default` network interface.
#
# Idempotent — check before insert — and re-runnable: the subnet is resolved
# from the LIVE network on every call, so running this again after the
# network was recreated (docker network prune + compose up) refreshes the
# rule. Boot (startup script) and every agnes-auto-upgrade tick call it.
# Never fails the caller: every problem is a WARN on stderr and exit 0,
# because a missing rule must not turn into an unprovisioned machine.
#
# Does NOT create the network: compose owns it (labels included), and a
# network created here would make the next `compose up` refuse it.
set -uo pipefail

NETWORK="${1:?usage: agnes-metadata-harden.sh <docker-network> <what>}"
WHAT="${2:-$NETWORK}"
METADATA_IP="169.254.169.254"
METADATA_IPV6="fd00:ec2::254 fd20:ce::254"

if ! docker network inspect "$NETWORK" >/dev/null 2>&1; then
    echo "WARN: docker network $NETWORK does not exist yet; $WHAT metadata egress NOT blocked on this run (compose creates the network on up; the next run picks it up)" >&2
    exit 0
fi
ALL_SUBNETS="$(docker network inspect "$NETWORK" 2>/dev/null \
    | grep -oE '"Subnet":[[:space:]]*"[0-9A-Fa-f:./]+"' \
    | sed -E 's/^"Subnet":[[:space:]]*"//; s/"$//' || true)"
SUBNETS="$(printf '%s\n' "$ALL_SUBNETS" | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/[0-9]+$' || true)"
SUBNETS6="$(printf '%s\n' "$ALL_SUBNETS" | grep -E '^[0-9A-Fa-f:]*:[0-9A-Fa-f:]*/[0-9]+$' || true)"
if [ -z "$SUBNETS" ] && [ -z "$SUBNETS6" ]; then
    echo "WARN: could not resolve $NETWORK subnet; $WHAT metadata egress NOT blocked on this run" >&2
    exit 0
fi

drop_metadata() {
    local binary="$1" subnet="$2" target="$3"
    if "$binary" -C DOCKER-USER -s "$subnet" -d "$target" -j DROP 2>/dev/null; then
        :
    elif "$binary" -I DOCKER-USER -s "$subnet" -d "$target" -j DROP 2>/dev/null; then
        echo "INFO: blocked $subnet -> $target ($WHAT metadata egress)" >&2
    else
        echo "WARN: failed to install DOCKER-USER metadata DROP for $subnet -> $target ($WHAT)" >&2
    fi
}

if [ -n "$SUBNETS" ]; then
    if ! command -v iptables >/dev/null 2>&1; then
        echo "WARN: iptables not found; $WHAT containers can reach $METADATA_IP (cloud metadata) — block it manually, see docs/architecture.md" >&2
    else
        for subnet in $SUBNETS; do
            drop_metadata iptables "$subnet" "$METADATA_IP/32"
        done
    fi
fi
if [ -n "$SUBNETS6" ]; then
    if ! command -v ip6tables >/dev/null 2>&1; then
        echo "WARN: ip6tables not found; $WHAT containers can reach the IPv6 cloud metadata addresses over $SUBNETS6 — block them manually" >&2
    else
        for subnet in $SUBNETS6; do
            for target in $METADATA_IPV6; do
                drop_metadata ip6tables "$subnet" "$target/128"
            done
        done
    fi
fi
exit 0
