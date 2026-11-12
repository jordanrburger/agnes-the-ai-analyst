#!/usr/bin/env bash
set -euo pipefail

readonly TEMP_PREFIX="agnes-capacity-guard-"
created=()
reserved=0

usage() {
  cat >&2 <<'USAGE'
Usage:
  capacity-guard.sh targets <plan.json>
      Print one -target= argument per reservation the plan creates. Plan those
      targets on their own, check that plan with `only-reservations`, apply
      it, then plan the full change again.
  capacity-guard.sh only-reservations <plan.json>
      Exit non-zero when the plan changes anything but reservations.
  capacity-guard.sh reserve <plan.json>
      For every customer-instance VM the plan creates, replaces or resizes
      (other VMs, and new VMs in a project not known at plan time, are
      listed and skipped), confirm its specific
      reservation exists with the planned machine type, or hold capacity for
      it in a temporary reservation. Exits non-zero when GCE refuses, after
      deleting what it created; do not apply then, and still run `release`.
  capacity-guard.sh release <plan.json>
      Delete the temporary reservations `reserve` created for this plan. Run it
      after the apply, also when the apply failed.

<plan.json> is the output of `terraform show -json <planfile>`.
USAGE
  exit 2
}

# shellcheck disable=SC2016
readonly MODULE_VMS_JQ='
  def customer_instance_calls($prefix):
    (.module_calls // {}) | to_entries[]
    | ($prefix + "module." + .key) as $path
    | (if (.value.source // "" | sub("[?].*$"; "") | test("(^|/)modules/customer-instance/?$")) then $path else empty end),
      (.value.module // {} | customer_instance_calls($path + "."));
  [.configuration.root_module // {} | customer_instance_calls("")] as $modules
  | [.resource_changes[]?
      | select(.type == "google_compute_instance" and .mode == "managed")
      | . + {module_vm: (
          .name == "vm"
          and ((.module_address // "" | gsub("\\[(\"([^\"\\\\]|\\\\.)*\"|[0-9]+)\\]"; "")) as $module_path | $modules | index($module_path)) != null
        )}]
'

readonly CHANGING_VMS_JQ='
  | .[]
  | select(
      (.change.actions | index("create"))
      or (.change.actions == ["update"] and .change.before.machine_type != .change.after.machine_type)
    )
'

skipped_vms() {
  jq -r "${MODULE_VMS_JQ}${CHANGING_VMS_JQ}"'| select(.module_vm | not) | .address' "$1"
}

vms_needing_capacity() {
  jq -c "${MODULE_VMS_JQ}${CHANGING_VMS_JQ}"'
    | select(.module_vm)
    | ((.change.after.reservation_affinity // [])[0] // null) as $affinity
    | (.change.after_unknown.reservation_affinity // false) as $unknown
    | {
        address,
        project_unknown: ((.change.after_unknown.project // false) == true),
        replaces_nothing: (.change.actions == ["create"] and .change.before == null),
        project: .change.after.project,
        zone: .change.after.zone,
        machine_type: (.change.after.machine_type | split("/") | last),
        affinity: (
          if $unknown == true and $affinity == null then "ANY_RESERVATION"
          elif ([$unknown | .. | select(. == true)] | length) > 0 then "UNKNOWN"
          elif $affinity == null then "ANY_RESERVATION"
          else $affinity.type end
        ),
        reservation: (
          if $affinity != null and $affinity.type == "SPECIFIC_RESERVATION"
          then ($affinity.specific_reservation[0].values // [])[0]
          else null end
        )
      }
  ' "$1"
}

vm_locations() {
  jq -r "$MODULE_VMS_JQ"'
    | [.[]
      | select(.module_vm)
      | (.change.after // .change.before)
      | select(. != null and (.project | type) == "string")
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

only_reservations() {
  local others
  others=$(jq -r '
    .resource_changes[]?
    | select(.mode == "managed" and .type != "google_compute_reservation")
    | select(.change.actions != ["no-op"] and .change.actions != ["read"])
    | .address
  ' "$1")
  if [[ -n "$others" ]]; then
    echo "capacity-guard: the targeted plan changes more than reservations: ${others//$'\n'/, }. Do not apply it." >&2
    return 1
  fi
}

run_id() {
  if command -v sha256sum >/dev/null; then
    sha256sum "$1" | cut -c1-12
  else
    shasum -a 256 "$1" | cut -c1-12
  fi
}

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
  local address=$1 project=$2 zone=$3 machine_type=$4 name=$5
  if ! gcloud compute reservations create "$name" --project="$project" --zone="$zone" \
    --machine-type="$machine_type" --vm-count=1 \
    --description="Temporary capacity for $address during a Terraform apply" >&2; then
    echo "capacity-guard: GCE has no capacity or quota for $machine_type in $project/$zone, needed by $address. Do not apply." >&2
    return 1
  fi
  created+=("$name $project $zone")
  echo "capacity-guard: holding $machine_type in $zone for $address as $name." >&2
}

roll_back_unless_reserved() {
  [[ "$reserved" -eq 1 ]] || roll_back
}

reserve() {
  local plan=$1 id skipped vms vm address project zone machine_type affinity reservation index=0
  id=$(run_id "$plan")
  skipped=$(skipped_vms "$plan")
  vms=$(vms_needing_capacity "$plan")
  while IFS= read -r address; do
    [[ -n "$address" ]] && echo "capacity-guard: $address is not a customer-instance VM; it is not checked." >&2
  done <<<"$skipped"
  trap roll_back_unless_reserved EXIT
  trap 'exit 130' INT TERM
  while IFS= read -r vm; do
    [[ -n "$vm" ]] || continue
    address=$(jq -r .address <<<"$vm")
    if [[ $(jq -r .project_unknown <<<"$vm") == true ]]; then
      if [[ $(jq -r .replaces_nothing <<<"$vm") != true ]]; then
        echo "capacity-guard: $address replaces or resizes a VM in a project not known at plan time, so no capacity can be held for it." >&2
        return 1
      fi
      echo "capacity-guard: $address is created, replacing no VM, in a project not known at plan time, such as one this plan creates; it is not checked." >&2
      continue
    fi
    project=$(jq -r .project <<<"$vm")
    zone=$(jq -r .zone <<<"$vm")
    machine_type=$(jq -r .machine_type <<<"$vm")
    affinity=$(jq -r .affinity <<<"$vm")
    reservation=$(jq -r '.reservation // ""' <<<"$vm")
    case "$affinity" in
      SPECIFIC_RESERVATION)
        if [[ -z "$reservation" ]]; then
          echo "capacity-guard: $address targets a specific reservation whose name is not known at plan time." >&2
          return 1
        fi
        check_specific_reservation "$address" "$project" "$zone" "$machine_type" "$reservation" || return 1
        ;;
      ANY_RESERVATION)
        index=$((index + 1))
        hold_capacity "$address" "$project" "$zone" "$machine_type" "${TEMP_PREFIX}${id}-${index}" || return 1
        ;;
      *)
        echo "capacity-guard: $address has reservation affinity $affinity, which no reservation can cover." >&2
        return 1
        ;;
    esac
  done <<<"$vms"
  reserved=1
}

release() {
  local plan=$1 prefix locations project zone names name failed=0
  prefix="${TEMP_PREFIX}$(run_id "$plan")-"
  locations=$(vm_locations "$plan")
  while read -r project zone; do
    [[ -n "$project" ]] || continue
    if ! names=$(gcloud compute reservations list --project="$project" --zones="$zone" \
      --filter="name ~ ^${prefix}" --format='value(name)'); then
      echo "capacity-guard: could not list reservations in $project/$zone; check for ${prefix}* by hand, they are billed as running VMs" >&2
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
  only-reservations) only_reservations "$2" ;;
  reserve) reserve "$2" ;;
  release) release "$2" ;;
  *) usage ;;
esac
