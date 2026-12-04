#!/usr/bin/env bash
set -euo pipefail

[ "${GITHUB_ACTIONS:-}" = true ] || { echo "run this only in GitHub Actions (rc-ui-browsers.yml)" >&2; exit 2; }

action="$1"
version="$2"
[[ "${version}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "::error::not a release version: ${version}" >&2; exit 1; }

image="${RC_BROWSER_REPOSITORY}:playwright-${version}"
source="${RC_BROWSER_SOURCE//\{version\}/${version}}"
here="$(cd "$(dirname "$0")" && pwd)"
[[ "${RC_BROWSER_REPOSITORY}" =~ ^ghcr\.io/([a-z0-9-]+)/([a-z0-9._-]+)$ ]] \
  || { echo "::error::not a GHCR repository: ${RC_BROWSER_REPOSITORY}" >&2; exit 1; }
owner="${BASH_REMATCH[1]}"
package="${BASH_REMATCH[2]}"
plugins="$(docker info --format '{{range .ClientInfo.Plugins}}{{if eq .Name "buildx"}}{{.Path}}{{end}}{{end}}')"

DOCKER_CONFIG="$(mktemp -d)"
export DOCKER_CONFIG
trap 'rm -rf "${DOCKER_CONFIG}"' EXIT
if [ -n "${plugins}" ]; then
  mkdir -p "${DOCKER_CONFIG}/cli-plugins"
  ln -s "${plugins}" "${DOCKER_CONFIG}/cli-plugins/docker-buildx"
fi
printf '%s' "${GH_TOKEN}" | docker login ghcr.io --username "${GITHUB_ACTOR}" --password-stdin > /dev/null

digest_of() {
  local out err digest
  out="$(mktemp)"
  err="$(mktemp)"
  if docker buildx imagetools inspect "$1" --format '{{json .Manifest}}' > "${out}" 2> "${err}"; then
    digest="$(jq -er .digest "${out}")" || return 1
    [[ "${digest}" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "$1 has no valid digest: ${digest}" >&2; return 1; }
    echo "${digest}"
    return 0
  fi
  if [ "$(cat "${err}")" = "ERROR: $1: not found" ]; then
    echo missing
    return 0
  fi
  cat "${err}" >&2
  return 1
}

visibility() {
  local out status
  out="$(mktemp)"
  status="$(curl --silent --show-error --connect-timeout 10 --max-time 30 --output "${out}" --write-out '%{http_code}' \
    -H "Authorization: Bearer ${GH_TOKEN}" -H "Accept: application/vnd.github+json" \
    "${GITHUB_API_URL}/orgs/${owner}/packages/container/${package}")" || return 1
  case "${status}" in
    200) jq -er .visibility "${out}" || return 1 ;;
    404) echo absent ;;
    *) echo "the package API answered ${status}" >&2; return 1 ;;
  esac
}

copy() {
  docker buildx imagetools create --prefer-index=false --tag "$1" "$2"
}

case "${action}" in
  check)
    current="$(visibility)"
    if [ "${current}" = absent ]; then
      echo "::error::${image} is not published; run: gh workflow run rc-ui-browsers.yml --ref main -f ref=${LOCK_REF}"
      exit 1
    fi
    [ "${current}" = private ] || { echo "::error::the package ${package} is ${current}, not private"; exit 1; }
    published="$(digest_of "${image}")"
    if [ "${published}" = missing ]; then
      echo "::error::${image} is not published; run: gh workflow run rc-ui-browsers.yml --ref main -f ref=${LOCK_REF}"
      exit 1
    fi
    expected="$(digest_of "${source}")"
    [ "${published}" = "${expected}" ] || { echo "::error::${image} is ${published}, not the source digest ${expected}"; exit 1; }
    "${here}/browser_smoke.sh" "${RC_BROWSER_REPOSITORY}@${published}"
    ;;
  publish)
    before="$(visibility)"
    if [ "${before}" != private ] && [ "${before}" != absent ]; then
      echo "::error::the package ${package} is ${before}; make it private before publishing"
      exit 1
    fi
    digest="$(digest_of "${source}")"
    [ "${digest}" != missing ] || { echo "::error::${source} does not exist"; exit 1; }
    if [ "${before}" = private ]; then
      published="$(digest_of "${image}")"
      if [ "${published}" != missing ]; then
        if [ "${published}" != "${digest}" ]; then
          echo "::error::${image} is ${published}, not the source digest ${digest}"
          exit 1
        fi
        "${here}/browser_smoke.sh" "${RC_BROWSER_REPOSITORY}@${digest}"
        final="$(visibility)"
        [ "${final}" = private ] || { echo "::error::the package ${package} is ${final}, not private"; exit 1; }
        echo "${image} is already published as ${digest}"
        exit 0
      fi
    fi
    copy "${RC_BROWSER_REPOSITORY}:staging-${version}" "${source%:*}@${digest}"
    after="$(visibility)"
    [ "${after}" = private ] || { echo "::error::the package ${package} is ${after}, not private"; exit 1; }
    staged="$(digest_of "${RC_BROWSER_REPOSITORY}:staging-${version}")"
    [ "${staged}" = "${digest}" ] || { echo "::error::the staging copy is ${staged}, not ${digest}"; exit 1; }
    "${here}/browser_smoke.sh" "${RC_BROWSER_REPOSITORY}@${digest}"
    published="$(digest_of "${image}")"
    if [ "${published}" = missing ]; then
      copy "${image}" "${RC_BROWSER_REPOSITORY}@${digest}"
      published="$(digest_of "${image}")"
    fi
    [ "${published}" = "${digest}" ] || { echo "::error::${image} is ${published} after publishing, not ${digest}"; exit 1; }
    final="$(visibility)"
    [ "${final}" = private ] || { echo "::error::the package ${package} is ${final}, not private"; exit 1; }
    echo "${image} published from ${source} (${digest})"
    ;;
  *)
    echo "unknown action ${action}" >&2
    exit 2
    ;;
esac
