#!/usr/bin/env bash
# Attach a colleague's PUBLIC certificate to an app registration they will use.
# They generate the key pair themselves and send only the .crt; the private key
# never leaves their machine.
#
# Usage: TENANT_ID=<guid> ./attach-cert.sh <appId> <file.crt>
source "$(dirname "$0")/common.sh"
require_tenant
APP_ID=${1:?appId}; CRT=${2:?certificate file}

if grep -q "PRIVATE KEY" "$CRT"; then
  echo "$CRT contains a private key. Ask for the .crt only and have them generate a new pair." >&2; exit 1
fi
openssl x509 -in "$CRT" -noout -subject -enddate >/dev/null || { echo "$CRT is not a PEM X.509 certificate" >&2; exit 1; }
thumb=$(openssl x509 -in "$CRT" -noout -fingerprint -sha1 | sed 's/.*=//; s/://g')
obj=$(m365 request --url "https://graph.microsoft.com/v1.0/applications?\$filter=appId eq '$APP_ID'&\$select=id,displayName,keyCredentials" --output json)
obj_id=$(jq -r '.value[0].id // empty' <<<"$obj")
[[ -n "$obj_id" ]] || { echo "no app with appId $APP_ID in $TENANT_ID" >&2; exit 1; }
# PATCH replaces keyCredentials wholesale and existing entries cannot be re-sent
# (their key material is not returned), so only attach to an app with no keys.
if [[ "$(jq '.value[0].keyCredentials | length' <<<"$obj")" != "0" ]]; then
  echo "app already has a certificate; add another in Entra portal → App registrations → Certificates & secrets" >&2; exit 1
fi
key=$(openssl x509 -in "$CRT" -outform der | base64 -w0)
body=$(jq -nc --arg k "$key" --arg n "$(openssl x509 -in "$CRT" -noout -subject | sed 's/subject=//; s/ //g')" \
  '{keyCredentials:[{type:"AsymmetricX509Cert",usage:"Verify",key:$k,displayName:$n}]}')
m365 request --method patch --url "https://graph.microsoft.com/v1.0/applications/$obj_id" --content-type application/json --body "$body" >/dev/null
got=$(m365 request --url "https://graph.microsoft.com/v1.0/applications/$obj_id?\$select=keyCredentials" --output json | jq -r '.keyCredentials[0].customKeyIdentifier')
[[ "$got" == "$thumb" ]] || { echo "attached key thumbprint $got != $thumb" >&2; exit 1; }
echo "attached: thumbprint $thumb, expires $(openssl x509 -in "$CRT" -noout -enddate | sed 's/notAfter=//')"
