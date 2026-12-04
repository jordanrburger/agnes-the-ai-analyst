#!/usr/bin/env bash
set -euo pipefail

action="$1"
version="$2"
[[ "${version}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "::error::not a release version: ${version}" >&2; exit 1; }

image="${RC_BROWSER_REPOSITORY}:playwright-${version}"
source="${RC_BROWSER_SOURCE//\{version\}/${version}}"
here="$(cd "$(dirname "$0")" && pwd)"

trap 'docker logout ghcr.io > /dev/null' EXIT
printf '%s' "${GH_TOKEN}" | docker login ghcr.io --username "${GITHUB_ACTOR}" --password-stdin > /dev/null

digest_of() {
  local out err
  out="$(mktemp)"
  err="$(mktemp)"
  if docker buildx imagetools inspect "$1" --format '{{json .Manifest}}' > "${out}" 2> "${err}"; then
    jq -er .digest "${out}"
    return 0
  fi
  if grep -qF "$1: not found" "${err}"; then
    echo missing
    return 0
  fi
  cat "${err}" >&2
  return 1
}

visibility() {
  local out err
  out="$(mktemp)"
  err="$(mktemp)"
  if gh api "/orgs/${GITHUB_REPOSITORY_OWNER}/packages/container/${RC_BROWSER_PACKAGE}" --jq .visibility > "${out}" 2> "${err}"; then
    cat "${out}"
    return 0
  fi
  if grep -q "HTTP 404" "${err}"; then
    echo absent
    return 0
  fi
  cat "${err}" >&2
  return 1
}

case "${action}" in
  check)
    published="$(digest_of "${image}")"
    if [ "${published}" = missing ]; then
      echo "::error::${image} is not published; run: gh workflow run rc-ui-browsers.yml --ref main -f ref=${LOCK_REF}"
      exit 1
    fi
    "${here}/browser_smoke.sh" "${RC_BROWSER_REPOSITORY}@${published}"
    ;;
  publish)
    before="$(visibility)"
    if [ "${before}" != private ] && [ "${before}" != absent ]; then
      echo "::error::the package ${RC_BROWSER_PACKAGE} is ${before}; make it private before publishing"
      exit 1
    fi
    digest="$(digest_of "${source}")"
    [[ "${digest}" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "::error::${source} has no digest (${digest})"; exit 1; }
    published="$(digest_of "${image}")"
    if [ "${published}" != missing ]; then
      if [ "${published}" != "${digest}" ]; then
        echo "::error::${image} is ${published}, not the source digest ${digest}"
        exit 1
      fi
      echo "${image} is already published as ${digest}"
      exit 0
    fi
    docker buildx imagetools create --tag "${RC_BROWSER_REPOSITORY}:staging-${version}" "${source%:*}@${digest}"
    [ "$(visibility)" = private ] || { echo "::error::the package ${RC_BROWSER_PACKAGE} is not private"; exit 1; }
    [ "$(digest_of "${RC_BROWSER_REPOSITORY}:staging-${version}")" = "${digest}" ] || { echo "::error::the staging copy has another digest"; exit 1; }
    "${here}/browser_smoke.sh" "${RC_BROWSER_REPOSITORY}@${digest}"
    docker buildx imagetools create --tag "${image}" "${RC_BROWSER_REPOSITORY}@${digest}"
    [ "$(digest_of "${image}")" = "${digest}" ] || { echo "::error::${image} has another digest after publishing"; exit 1; }
    echo "${image} published from ${source} (${digest})"
    ;;
  *)
    echo "unknown action ${action}" >&2
    exit 2
    ;;
esac
