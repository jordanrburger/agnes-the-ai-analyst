#!/usr/bin/env bash
set -euo pipefail

readonly TEMP_PREFIX="agnes-capacity-guard-"

usage() {
  cat >&2 <<'USAGE'
Usage:
  capacity-guard.sh targets <plan.json>
      Print one -target= argument per reservation the plan creates. Apply those
      targets on their own before the full apply, then plan again.
  capacity-guard.sh reserve <plan.json>
      For every VM the plan creates, replaces or resizes, confirm its specific
      reservation exists with the planned machine type, or hold capacity for
      it in a temporary reservation. Exits non-zero, with nothing held, when
      GCE refuses; do not apply then.
  capacity-guard.sh release <plan.json>
      Delete the temporary reservations in every project and zone the plan's
      VMs live in. Run it after the apply, also when the apply failed.

<plan.json> is the output of `terraform show -json <planfile>`.
USAGE
  exit 2
}

vms_needing_capacity() {
  jq -c '
    .resource_changes[]?
    | select(.type == "google_compute_instance" and .mode == "managed")
    | select(
        (.change.actions | index("create"))
        or (.change.actions == ["update"] and .change.before.machine_type != .change.after.machine_type)
      )
    | {
        address,
        project: .change.after.project,
        zone: .change.after.zone,
        machine_type: (.change.after.machine_type | split("/") | last),
        reservation: (
          (.change.after.reservation_affinity // [])[0] // {}
          | if .type == "SPECIFIC_RESERVATION" then .specific_reservation[0].values[0] else null end
        )
      }
  ' "$1"
}

vm_locations() {
  jq -r '
    [.resource_changes[]?
      | select(.type == "google_compute_instance" and .mode == "managed")
      | (.change.after // .change.before)
      | select(. != null)
      | "\(.project) \(.zone)"]
    | unique[]
  ' "$1"
}

print_targets() {
  jq -r '
    .resource_changes[]?
    | select(.type == "google_compute_reservation" and .mode == "managed")
    | select(.change.actions | index("create"))
    | "-target=\(.address)"
  ' "$1"
}

created=()

delete_reservation() {
  gcloud compute reservations delete "$1" --project="$2" --zone="$3" --quiet
}

roll_back() {
  local entry name project zone
  for entry in "${created[@]+"${created[@]}"}"; do
    read -r name project zone <<<"$entry"
    delete_reservation "$name" "$project" "$zone" || echo "capacity-guard: could not delete $name in $project/$zone; delete it by hand, it is billed as a running VM" >&2
  done
}

check_specific_reservation() {
  local address=$1 project=$2 zone=$3 machine_type=$4 reservation=$5 reserved_type
  if ! reserved_type=$(gcloud compute reservations describe "$reservation" --project="$project" --zone="$zone" \
    --format='value(specificReservation.instanceProperties.machineType)' 2>/dev/null); then
    echo "capacity-guard: $address targets reservation $reservation, which does not exist in $project/$zone. Apply the reservation first (capacity-guard.sh targets), then plan again." >&2
    return 1
  fi
  reserved_type=${reserved_type##*/}
  if [[ "$reserved_type" != "$machine_type" ]]; then
    echo "capacity-guard: $address needs $machine_type, but reservation $reservation holds $reserved_type." >&2
    return 1
  fi
  echo "capacity-guard: $address is covered by reservation $reservation ($machine_type in $zone)." >&2
}

hold_capacity() {
  local address=$1 project=$2 zone=$3 machine_type=$4 index=$5 name
  name="${TEMP_PREFIX}$(date -u +%Y%m%d%H%M%S)-${index}"
  if ! gcloud compute reservations create "$name" --project="$project" --zone="$zone" \
    --machine-type="$machine_type" --vm-count=1 \
    --description="Temporary capacity for $address during a Terraform apply" >&2; then
    echo "capacity-guard: GCE has no capacity or quota for $machine_type in $project/$zone, needed by $address. Do not apply." >&2
    return 1
  fi
  created+=("$name $project $zone")
  echo "capacity-guard: holding $machine_type in $zone for $address as $name." >&2
}

reserve() {
  local plan=$1 vms vm address project zone machine_type reservation index=0
  vms=$(vms_needing_capacity "$plan")
  while IFS= read -r vm; do
    [[ -n "$vm" ]] || continue
    address=$(jq -r .address <<<"$vm")
    project=$(jq -r .project <<<"$vm")
    zone=$(jq -r .zone <<<"$vm")
    machine_type=$(jq -r .machine_type <<<"$vm")
    reservation=$(jq -r '.reservation // ""' <<<"$vm")
    if [[ -n "$reservation" ]]; then
      check_specific_reservation "$address" "$project" "$zone" "$machine_type" "$reservation" || { roll_back; return 1; }
    else
      index=$((index + 1))
      hold_capacity "$address" "$project" "$zone" "$machine_type" "$index" || { roll_back; return 1; }
    fi
  done <<<"$vms"
}

release() {
  local plan=$1 locations project zone names name failed=0
  locations=$(vm_locations "$plan")
  while read -r project zone; do
    [[ -n "$project" ]] || continue
    if ! names=$(gcloud compute reservations list --project="$project" --zones="$zone" \
      --filter="name ~ ^${TEMP_PREFIX}" --format='value(name)'); then
      echo "capacity-guard: could not list reservations in $project/$zone; check for ${TEMP_PREFIX}* by hand, they are billed as running VMs" >&2
      failed=1
      continue
    fi
    while IFS= read -r name; do
      [[ -n "$name" ]] || continue
      if delete_reservation "$name" "$project" "$zone"; then
        echo "capacity-guard: released $name in $project/$zone." >&2
      else
        echo "capacity-guard: could not delete $name in $project/$zone; delete it by hand, it is billed as a running VM" >&2
        failed=1
      fi
    done <<<"$names"
  done <<<"$locations"
  return "$failed"
}

[[ $# -eq 2 && -f "$2" ]] || usage

case "$1" in
  targets) print_targets "$2" ;;
  reserve) reserve "$2" ;;
  release) release "$2" ;;
  *) usage ;;
esac
