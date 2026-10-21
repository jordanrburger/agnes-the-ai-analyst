# Incident evidence bundle

Operator playbook for "the app was slow, blank or down for a while and nobody
was watching". It answers, from the VM alone and without credentials, whether
the app restarted, stalled, ran out of memory, or waited on Postgres during a
time window, and packs the evidence into one redacted tarball you can attach
to an issue.

---

## 1. Run it on the VM

The script is part of the app image (`/app/scripts/ops/`) from the release
that added it, but nothing extracts it to the host. Get it onto the VM in
one of two ways, then run it.

The script runs under `sudo`, so it is copied to a directory other local
users cannot write to, never to `/tmp`.

Either fetch it from the running app container into root's home (a release
that carries it) and run it from there:

```bash
gcloud compute ssh <vm> --project <project> --zone <zone> --tunnel-through-iap -- \
  sudo docker cp agnes-app-1:/app/scripts/ops/agnes-incident-bundle.sh /root/agnes-incident-bundle.sh
gcloud compute ssh <vm> --project <project> --zone <zone> --tunnel-through-iap -- \
  sudo bash /root/agnes-incident-bundle.sh --since 2026-10-02T15:45:00Z --until 2026-10-02T16:15:00Z \
       --project <project> --zone <zone> --vm <vm>
```

Or copy it from a checkout of this repository into your own home on the VM
(an older release) and run it from there:

```bash
gcloud compute scp scripts/ops/agnes-incident-bundle.sh <vm>:~/agnes-incident-bundle.sh --project <project> --zone <zone> --tunnel-through-iap
gcloud compute ssh <vm> --project <project> --zone <zone> --tunnel-through-iap -- \
  sudo bash ~/agnes-incident-bundle.sh --since 2026-10-02T15:45:00Z --until 2026-10-02T16:15:00Z \
       --project <project> --zone <zone> --vm <vm>
```

Pick a window that starts 10–15 minutes before the first report and ends
10–15 minutes after recovery. The script prints the bundle directory and the
tarball path on its last lines (default under `/tmp`); copy the tarball back:

```bash
gcloud compute scp <vm>:/tmp/agnes-incident-<stamp>.tar.gz . --project <project> --zone <zone> --tunnel-through-iap
```

Options: `--pre-minutes` (extra log lead-in, default 2), `--out`,
`--compose-dir` (default `/opt/agnes`), `--container-prefix` / `--app` /
`--postgres` / `--caddy` when the compose project is not named `agnes`,
`--slow-seconds` (proxy requests listed as slow, default 2), `--no-redact`
(keep tokens, emails, hostnames and public IPs — only for a bundle that never
leaves the operator), `--json` (print `summary.json` to stdout). Redaction
runs through `perl` when present; without it a `sed` fallback masks every
IPv4 address, private ones included, and the README in the bundle names
which engine ran. The bundle directory is created `0700` and the tarball
`0600`.

## 2. What it reads

Everything is read-only: `docker ps / inspect / events / logs / stats`,
`journalctl`, `dmesg`, `/var/log/agnes-auto-upgrade.log`,
`/var/log/agnes-watchdog.log`, the watchdog's state files, `systemctl
list-timers`, the root crontab, non-secret keys of `/opt/agnes/.env`
(`COMPOSE_FILE`, `AGNES_TAG`, limits, replica counts), the `database:` /
`data_apps:` sections of `instance.yaml`, and one `psql` session inside the
Postgres container with `default_transaction_read_only = on` and a 30 s
statement timeout. Container environment variables are dropped from the
`docker inspect` output; `.env` is never copied; vault rows are never touched.

## 3. Reading the bundle

Start with `summary.json` → `verdict_hints`, then:

| Question | File |
|---|---|
| Did the app container restart or get recreated? | `01-containers.txt` (`started=`), `02-docker-events.txt` (`container die/start`), `03-app-logs-summary.txt` (uvicorn lifecycle lines), `08-host-logs.txt` (`agnes-auto-upgrade` "change detected … recreating containers", `agnes-state-applier`) |
| Did the process stall without restarting? | `03-app-logs-summary.txt` — a minute with zero lines while the healthcheck normally logs two; `05-caddy-summary.txt` — requests still arriving at the proxy with multi-second durations or 502/504 |
| Was the box out of memory or CPU? | `07-host-journal.txt` kernel section (`Out of memory`, `Killed process`), `07-dmesg.txt`, `09-host-now.txt` (`memory.events` per container, `/proc/pressure/*`) |
| Was Postgres the wait? | `04-postgres-logs.txt` (checkpoints, `duration:` lines, lock waits), `10-postgres-stats.txt` (settings, activity, vacuum inside the window) |
| What did admins or schedules do just before? | `10-postgres-stats.txt` audit_log sections (config saves, switch flips, marketplace sync, data-app deploys, sync triggers), `06-other-containers/_summary.txt` (scheduler and worker activity per minute) |
| Did an image pull, deploy or reboot happen? | `02-docker-events.txt` (`image pull`), `07-host-journal.txt` (`google-startup-scripts`, `--list-boots`), `08-host-logs.txt` (`last -x reboot`, auto-upgrade tick) |

`11-next-queries.txt` holds the Cloud Logging, uptime-check and OTLP-trace
queries to run off the VM when the instance exports there.

## 4. Limits

- `docker logs` only reaches what the container's log driver still holds;
  with the `json-file` driver that is the rotated local files, with the
  Cloud Logging overlay the local dual-logging cache. Beyond that, use the
  Cloud Logging query in `11-next-queries.txt`.
- An instance on the DuckDB app-state backend has no Postgres container; the
  audit log then lives in `system.duckdb`, which the script does not open
  (single-writer file). Use `/admin` or the CLI with your own session instead.
- Postgres statistics (`pg_stat_*`) are counters since the last reset or
  restart, not a history of the window; only the audit log and the
  container logs are time-bounded.
