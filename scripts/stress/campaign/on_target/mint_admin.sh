#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
HOURS=${1:?usage: mint_admin.sh <hours-valid>}
python3 -c 'import math,sys; from datetime import timedelta; h=float(sys.argv[1]); sys.exit(0 if math.isfinite(h) and timedelta(minutes=1) <= timedelta(hours=h) <= timedelta(hours=72) else 1)' "$HOURS" \
  || { echo "hours-valid must be between one minute and 72 hours" >&2; exit 1; }
API=$(service_container api1)
SEED=$(docker exec "$API" python -c '
import os
from src.repositories import users_repo
from src.user_identity import normalize_email
email = normalize_email(os.environ.get("SEED_ADMIN_EMAIL"))
user = users_repo().get_by_email_ci(email) if email else None
if user:
    print(user.get("id"), user.get("email"))
')
USER_ID=${SEED%% *}
EMAIL=${SEED#* }
[ -n "$SEED" ] || { echo "no user for the seed admin address (SEED_ADMIN_EMAIL) in $API" >&2; exit 1; }
umask 077
mkdir -p "$STATE"
docker exec -e U="$USER_ID" -e E="$EMAIL" -e H="$HOURS" "$API" python -c '
import os, sys
from datetime import timedelta
from app.auth.jwt import create_access_token
sys.stdout.write(create_access_token(os.environ["U"], os.environ["E"], expires_delta=timedelta(hours=float(os.environ["H"]))))
' > "$ADMIN_JWT"
echo "admin session token written to $ADMIN_JWT ($(wc -c < "$ADMIN_JWT") bytes, valid ${HOURS} h)"
