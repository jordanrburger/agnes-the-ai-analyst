if ! command -v initdb >/dev/null; then
  for pg_bin in /usr/lib/postgresql/*/bin /opt/homebrew/opt/postgresql@*/bin /usr/local/opt/postgresql@*/bin; do
    if [[ -x "$pg_bin/initdb" ]]; then PATH="$pg_bin:$PATH"; fi
  done
fi
AS_PG=()
if [[ "$(id -u)" == 0 ]]; then AS_PG=(runuser -u postgres --); fi
