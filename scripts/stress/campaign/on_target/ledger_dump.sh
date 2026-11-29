#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
SINCE=${1:?usage: ledger_dump.sh <since-iso-utc>}
pg_query -v since="$SINCE" <<'SQL'
COPY (select to_char(minute at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI') as minute, replica, signal, outcome, requests, wait_ms_sum, wait_ms_max, busy_ms_sum, ingest_ms_sum, ingest_ms_max from otlp_outcome_minutes where minute >= :'since'::timestamptz order by 1, 2) to stdout with csv header;
SQL
