extensions:
  docker_observer:
    endpoint: unix:///var/run/docker.sock
    include_all_containers: true
    use_hostname_if_present: true
  file_storage:
    directory: /var/lib/otelcol-contrib/storage

receivers:
  hostmetrics:
    collection_interval: 60s
    scrapers:
      cpu: {}
      load: {}
      memory: {}
      disk: {}
      filesystem:
        exclude_fs_types:
          fs_types: [autofs, binfmt_misc, bpf, cgroup2, configfs, debugfs, devpts, devtmpfs, fusectl, hugetlbfs, mqueue, nsfs, overlay, proc, procfs, pstore, securityfs, selinuxfs, squashfs, sysfs, tracefs, tmpfs]
          match_type: strict
      network: {}
      paging: {}
      processes: {}
      system: {}

  docker_stats:
    endpoint: unix:///var/run/docker.sock
    collection_interval: 60s
    container_labels_to_metric_labels:
      com.docker.compose.service: compose_service
      com.docker.compose.project: compose_project
      agnes.chat-sandbox: agnes_chat_sandbox
    env_vars_to_metric_labels:
      AGNES_VERSION: agnes_version
    metrics:
      container.uptime:
        enabled: true
      container.restarts:
        enabled: true
      container.cpu.limit:
        enabled: true
      container.cpu.throttling_data.periods:
        enabled: true
      container.cpu.throttling_data.throttled_periods:
        enabled: true
      container.cpu.throttling_data.throttled_time:
        enabled: true
      container.pids.count:
        enabled: true

  prometheus/app:
    config:
      scrape_configs:
        - job_name: agnes-app
          scrape_interval: 60s
          static_configs:
            - targets: ["127.0.0.1:8000"]
          metric_relabel_configs:
            - source_labels: [__name__]
              regex: ".*_created"
              action: drop

  httpcheck:
    collection_interval: 60s
    metrics:
      httpcheck.validation.passed:
        enabled: true
      httpcheck.validation.failed:
        enabled: true
    targets:
      - endpoint: ${base_url}/readyz
        method: GET
      - endpoint: ${base_url}/api/health
        method: GET
        validations:
          - json_path: status
            equals: ok
%{ for h in acme_hosts ~}
      - endpoint: http://${h}/
        method: GET
%{ endfor ~}
%{ if length(tls_hosts) > 0 ~}

  tlscheck:
    collection_interval: 900s
    targets:
%{ for h in tls_hosts ~}
      - endpoint: ${h}:443
%{ endfor ~}
%{ endif ~}
%{ if postgres_enabled ~}

  postgresql:
    endpoint: 127.0.0.1:5432
    transport: tcp
    username: datadog
    password: $${env:PG_PASSWORD}
    collection_interval: 60s
    tls:
      insecure: true
    metrics:
      postgresql.blocks_read:
        enabled: false
      postgresql.index.scans:
        enabled: false
      postgresql.index.size:
        enabled: false
      postgresql.operations:
        enabled: false
      postgresql.rows:
        enabled: false
      postgresql.table.size:
        enabled: false
      postgresql.table.vacuum.count:
        enabled: false
      postgresql.blks_hit:
        enabled: true
      postgresql.blks_read:
        enabled: true
      postgresql.deadlocks:
        enabled: true
      postgresql.temp.io:
        enabled: true
      postgresql.temp_files:
        enabled: true
      postgresql.tup_deleted:
        enabled: true
      postgresql.tup_fetched:
        enabled: true
      postgresql.tup_inserted:
        enabled: true
      postgresql.tup_returned:
        enabled: true
      postgresql.tup_updated:
        enabled: true

  sqlquery/pg_xid:
    driver: postgres
    datasource: "host=127.0.0.1 port=5432 user=datadog password=$${env:PG_PASSWORD} dbname=postgres sslmode=disable"
    collection_interval: 300s
    queries:
      - sql: "SELECT datname, 2147483647 - age(datfrozenxid) AS remaining FROM pg_database WHERE datallowconn"
        metrics:
          - metric_name: postgresql.xid.before_wraparound
            value_column: remaining
            attribute_columns: [datname]
            value_type: int
%{ endif ~}

  filestats/state_applier:
    include: /data/state/agnes-state-applier.tick
    collection_interval: 60s
    resource_attributes:
      file.path:
        enabled: true
  filestats/auto_upgrade:
    include: /var/lib/agnes/auto-upgrade.tick
    collection_interval: 60s
    resource_attributes:
      file.path:
        enabled: true
  filestats/backup:
    include: /data/backups/system-duckdb/*/STATUS
    collection_interval: 300s
    resource_attributes:
      file.path:
        enabled: true
  filestats/watchdog:
    include: /var/lib/agnes-watchdog/markers/*
    collection_interval: 60s
    resource_attributes:
      file.path:
        enabled: true

  journald:
    start_at: end
    storage: file_storage
    priority: info
    matches:
%{ for u in journald_units ~}
      - _SYSTEMD_UNIT: ${u}
      - UNIT: ${u}
%{ endfor ~}

  filelog/watchdog:
    include: [/var/log/agnes-watchdog.log]
    start_at: end
    storage: file_storage
%{ if container_logs_enabled ~}

  receiver_creator/logs:
    watch_observers: [docker_observer]
    receivers:
      filelog:
        rule: type == "container" && port == 0 && labels["com.docker.compose.project"] == "agnes" && labels["agnes.chat-sandbox"] == "" && labels["com.docker.compose.service"] != ""
        config:
          include: ["/var/lib/docker/containers/`container_id`/`container_id`-json.log"]
          start_at: end
          storage: file_storage
          operators:
            - type: container
              format: docker
              add_metadata_from_filepath: false
        resource_attributes:
          compose_service: '`labels["com.docker.compose.service"]`'
          container_image_tag: '`tag`'
          container_image_version: '`labels["org.opencontainers.image.version"]`'
%{ endif ~}

processors:
  memory_limiter:
    check_interval: 1s
    limit_mib: 400
    spike_limit_mib: 100

  resourcedetection:
    detectors: [gcp, system]
    system:
      hostname_sources: [os]
    timeout: 5s
    override: false

  resource/agnes:
    attributes:
      - { key: deployment.environment.name, value: "${env}", action: upsert }
      - { key: service.namespace, value: agnes, action: upsert }
      - { key: agnes.role, value: "${role}", action: upsert }
      - { key: agnes.instance, value: "${instance}", action: upsert }
      - { key: agnes.customer, value: "${customer}", action: upsert }

  resource/postgres:
    attributes:
      - { key: service.name, value: agnes-postgres, action: upsert }

  filter/oneshot:
    error_mode: ignore
    metrics:
      metric:
        - IsMatch(resource.attributes["container.name"], "^agnes-(migrate|data-migrate|kai-agent-migrate|extract)-[0-9]+$")

  transform/service:
    error_mode: ignore
    metric_statements:
      - context: resource
        statements:
          - set(attributes["service.name"], Concat(["agnes", attributes["compose_service"]], "-")) where attributes["compose_service"] != nil
          - set(attributes["service.name"], "agnes-chat-sandbox") where attributes["agnes_chat_sandbox"] != nil
          - set(attributes["service.name"], "agnes-host") where attributes["service.name"] == nil
          - set(attributes["service.version"], attributes["agnes_version"]) where attributes["agnes_version"] != nil
          - set(attributes["service.version"], attributes["container.image.name"]) where attributes["service.version"] == nil and attributes["container.image.name"] != nil and not IsMatch(attributes["container.image.name"], "agnes-the-ai-analyst|agnes-chat-sandbox")
          - replace_pattern(attributes["service.version"], "^.*:", "") where attributes["agnes_version"] == nil
    log_statements:
      - context: resource
        statements:
          - set(attributes["service.name"], Concat(["agnes", attributes["compose_service"]], "-")) where attributes["compose_service"] != nil
          - set(attributes["service.version"], attributes["container_image_tag"]) where attributes["container_image_tag"] != nil and attributes["container.image.name"] != nil and not IsMatch(attributes["container.image.name"], "agnes-the-ai-analyst")
          - set(attributes["service.version"], attributes["container_image_version"]) where attributes["container_image_version"] != nil and attributes["container_image_version"] != ""
          - delete_key(attributes, "container_image_tag")
          - delete_key(attributes, "container_image_version")

  transform/files:
    error_mode: ignore
    metric_statements:
      - context: resource
        statements:
          - set(attributes["agnes.probe"], "state_applier") where IsMatch(attributes["file.path"], "agnes-state-applier\\.tick$")
          - set(attributes["agnes.probe"], "auto_upgrade") where IsMatch(attributes["file.path"], "auto-upgrade\\.tick$")
          - set(attributes["agnes.probe"], "backup") where IsMatch(attributes["file.path"], "/system-duckdb/.*/STATUS$")
          - set(attributes["agnes.probe"], "watchdog") where IsMatch(attributes["file.path"], "/agnes-watchdog/markers/")
          - set(attributes["service.name"], "agnes-host")

  transform/journald:
    error_mode: ignore
    log_statements:
      - context: log
        statements:
          - set(resource.attributes["service.name"], "agnes-watchdog") where attributes["log.file.name"] == "agnes-watchdog.log"
          - set(cache["unit"], body["UNIT"]) where IsMap(body) and body["UNIT"] != nil
          - set(cache["unit"], body["_SYSTEMD_UNIT"]) where IsMap(body) and cache["unit"] == nil and body["_SYSTEMD_UNIT"] != nil
          - set(resource.attributes["service.name"], cache["unit"]) where cache["unit"] != nil
          - replace_pattern(resource.attributes["service.name"], "\\.service$", "")
          - set(attributes["systemd.unit"], cache["unit"]) where cache["unit"] != nil
          - set(severity_number, SEVERITY_NUMBER_ERROR) where IsMap(body) and body["PRIORITY"] != nil and Int(body["PRIORITY"]) <= 3
          - set(severity_number, SEVERITY_NUMBER_WARN) where IsMap(body) and body["PRIORITY"] == "4"
          - set(severity_number, SEVERITY_NUMBER_INFO) where IsMap(body) and body["PRIORITY"] != nil and Int(body["PRIORITY"]) >= 5
          - set(body, body["MESSAGE"]) where IsMap(body) and body["MESSAGE"] != nil
          - set(resource.attributes["service.name"], "agnes-host") where resource.attributes["service.name"] == nil

  transform/mask:
    error_mode: ignore
    log_statements:
      - context: log
        statements:
          - replace_pattern(body, "([a-zA-Z][a-zA-Z0-9+.\\-]*)://[^\\s/:@]*:[^\\s/@]+@", "$$1://***:***@")
          - replace_pattern(body, "(?i)((?:authorization|x-api-key|x-storageapi-token)[\"']?\\s*[:=]\\s*[\"']?\\s*)(?:bearer|basic|token)?\\s*[A-Za-z0-9._~+/-]{12,}", "$$1***")
          - replace_pattern(body, "(sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{20,})", "***")
          - replace_pattern(body, "eyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{2,}\\.[A-Za-z0-9_-]{8,}", "***")

  transform/parse:
    error_mode: ignore
    log_statements:
      - context: log
        statements:
          - merge_maps(attributes, ParseJSON(body), "upsert") where IsString(body) and IsMatch(body, "^\\s*\\{")
          - set(body, attributes["message"]) where attributes["message"] != nil
          - set(body, attributes["msg"]) where attributes["msg"] != nil
          - set(severity_text, attributes["severity"]) where attributes["severity"] != nil
          - set(severity_text, ConvertCase(attributes["level"], "upper")) where attributes["level"] != nil
          - set(severity_number, SEVERITY_NUMBER_DEBUG) where severity_text == "DEBUG"
          - set(severity_number, SEVERITY_NUMBER_INFO) where severity_text == "INFO"
          - set(severity_number, SEVERITY_NUMBER_WARN) where severity_text == "WARNING" or severity_text == "WARN"
          - set(severity_number, SEVERITY_NUMBER_ERROR) where severity_text == "ERROR"
          - set(severity_number, SEVERITY_NUMBER_FATAL) where severity_text == "CRITICAL" or severity_text == "FATAL"
          - delete_matching_keys(attributes, "^(message|msg|severity|level|time|ts|env|service)$")
          - replace_all_patterns(attributes, "value", "([a-zA-Z][a-zA-Z0-9+.\\-]*)://[^\\s/:@]*:[^\\s/@]+@", "$$1://***:***@")
          - replace_all_patterns(attributes, "value", "(?i)((?:authorization|x-api-key|x-storageapi-token)[\"']?\\s*[:=]\\s*[\"']?\\s*)(?:bearer|basic|token)?\\s*[A-Za-z0-9._~+/-]{12,}", "$$1***")
          - replace_all_patterns(attributes, "value", "(sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{20,})", "***")
          - replace_all_patterns(attributes, "value", "eyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{2,}\\.[A-Za-z0-9_-]{8,}", "***")

  batch: {}

exporters:
  otlp_grpc:
    endpoint: ${endpoint}
    headers:
      Authorization: "Bearer $${env:OTLP_TOKEN}"
%{ for k, v in headers ~}
      ${k}: "${v}"
%{ endfor ~}
    compression: gzip

service:
  extensions: [docker_observer, file_storage]
  telemetry:
    metrics:
      level: basic
      readers:
        - pull:
            exporter:
              prometheus:
                host: 127.0.0.1
                port: 8888
  pipelines:
    metrics:
      receivers: [hostmetrics, docker_stats, prometheus/app, httpcheck${length(tls_hosts) > 0 ? ", tlscheck" : ""}]
      processors: [memory_limiter, filter/oneshot, resourcedetection, resource/agnes, transform/service, batch]
      exporters: [otlp_grpc]
%{ if postgres_enabled ~}
    metrics/postgres:
      receivers: [postgresql, sqlquery/pg_xid]
      processors: [memory_limiter, resource/postgres, resourcedetection, resource/agnes, transform/service, batch]
      exporters: [otlp_grpc]
%{ endif ~}
    metrics/files:
      receivers: [filestats/state_applier, filestats/auto_upgrade, filestats/backup, filestats/watchdog]
      processors: [memory_limiter, transform/files, resourcedetection, resource/agnes, batch]
      exporters: [otlp_grpc]
    logs/host:
      receivers: [journald, filelog/watchdog]
      processors: [memory_limiter, transform/journald, transform/mask, resourcedetection, resource/agnes, batch]
      exporters: [otlp_grpc]
%{ if container_logs_enabled ~}
    logs:
      receivers: [receiver_creator/logs]
      processors: [memory_limiter, transform/mask, transform/parse, resourcedetection, resource/agnes, transform/service, batch]
      exporters: [otlp_grpc]
%{ endif ~}
