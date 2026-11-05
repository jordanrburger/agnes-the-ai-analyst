# Sending VM monitoring to an OpenTelemetry backend

The bundled Terraform module (`infra/modules/customer-instance/`) can install an
OpenTelemetry Collector on a GCE-hosted instance and send its monitoring to any
OTLP-compatible backend (Dash0, Grafana Cloud, a self-hosted collector). It runs
next to the Datadog agent, never instead of it, and reads nothing the agent
does not already read.

## Turning it on

Module-wide, where to send: one `otel_collector` object.

```hcl
otel_collector = {
  endpoint     = "ingress.europe-west4.gcp.dash0.com:4317" # OTLP/gRPC host:port
  token_secret = "dash0-ingest-token"                      # Secret Manager secret NAME
  headers      = { "Dash0-Dataset" = "agnes" }             # extra, non-secret headers
}
```

The module grants the VM service account access to the one `token_secret`
secret; its value lands only in a root-only environment file of the collector
service. The `otelcol-contrib` release and the SHA-256 of its `.deb` are pinned
inside the module, and the startup script refuses a package that does not
match; a newer collector arrives with a module release.

Per VM, whether to send: `otel_collector_enabled = true` on its
`prod_instance` / `dev_instances` entry. The collector is installed by the
startup script, so a running VM picks it up only on recreate.

## What it collects

| Signal | Source |
|---|---|
| Host CPU, memory, disk, filesystem, network, load | `hostmetrics` |
| Container CPU, memory, I/O, network, uptime | `docker_stats` (the short-lived migrate/extract containers are dropped) |
| App metrics | the app's `/metrics` on `127.0.0.1:8000` every 30 seconds, every family except `*_created`; the other receivers collect every 60 seconds or slower |
| Readiness, health body (`status == "ok"`), plain-HTTP listener | `httpcheck`, the same three probes as the Datadog `http_check` |
| Certificate expiry of the domain and its alias | `tlscheck` (TLS VMs only) |
| Postgres side-car, database level, plus transactions left before XID wraparound | `postgresql` and one `sqlquery` query, through the monitoring role `agnes-datadog-pg-role.sh` maintains (only with `enable_datadog`) |
| Age of the state-applier, auto-upgrade, backup and watchdog marker files | `filestats`, tagged `agnes.probe` with the Datadog probe names |
| Container logs | one `filelog` per compose container, discovered through the Docker API; chat sandboxes are excluded, as in Datadog. Needs the `json-file` log driver, so not on a VM shipping logs to Cloud Logging |
| Backup, restore, state-applier and watchdog job logs | `journald` (including systemd's own messages about those units) and `/var/log/agnes-watchdog.log` |

Logs are masked before they leave the host with the same four patterns as the
Datadog agent's `processing_rules` (URL credentials, authorization values, known
key shapes, JWTs). JSON lines from the app and Caddy are parsed into a message,
a severity and attributes.

## Tagging

Every signal carries the OpenTelemetry resource attributes a backend groups by:

| Attribute | Value |
|---|---|
| `deployment.environment.name` | the VM's deployment env (`AGNES_DEPLOYMENT_ENV`, the VM name by default) |
| `service.namespace` | `agnes` |
| `service.name` | `agnes-<compose service>`, `agnes-chat-sandbox`, `agnes-postgres`, the host job's unit name, or `agnes-host` |
| `service.version` | the Agnes release for Agnes images, the image tag for third-party images |
| `agnes.role`, `agnes.instance`, `agnes.customer` | the module's identity, as on the Datadog host tags |

## On the VM

- Package `otelcol-contrib`, unit `otelcol-contrib.service`, user
  `otelcol-contrib` (uid 950).
- `/etc/otelcol-contrib/config.yaml` (rendered by Terraform),
  `/etc/otelcol-contrib/otlp.env` (the token, root-only) and
  `/etc/otelcol-contrib/pg.env` (the Postgres password, root-only, rendered by
  `agnes-datadog-pg-role.sh`).
- The unit runs with `CAP_DAC_READ_SEARCH`, to read the root-only container log
  directory, and in the `docker`, `systemd-journal` and `adm` groups.
- Its own metrics: `curl -s 127.0.0.1:8888/metrics | grep otelcol_exporter_sent`.
