terraform {
  required_version = ">= 1.5"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.0"
    }
  }
}

locals {
  # Normalize all instances into a single list so for_each is uniform across prod + dev.
  # Note: merge({defaults}, d) — d overrides defaults (fix for v1.3.0 bug where
  # defaults overrode user-supplied values).
  dev_defaults = {
    role         = "dev"
    disk_size_gb = 30
    data_disk_gb = 20
    upgrade_mode = "auto"
    tls_mode     = "none" # dev VMs default to plain HTTP; TLS requires domain
    domain       = ""
    domain_alias = ""
    ui_layout    = ""
    theme        = ""
  }
  all_instances = concat(
    [merge(var.prod_instance, { role = "prod" })],
    [for d in var.dev_instances : merge(local.dev_defaults, d)]
  )

  # Watchdog + DB-backup artifacts shipped to every VM via the startup
  # script (base64 — metadata is a single string, so files can't ride
  # along any other way). fileset() means a new file under files/ is
  # delivered automatically; the install/enable lines in the template
  # stay explicit per artifact.
  watchdog_files_b64 = {
    for f in fileset("${path.module}/files", "agnes-*") :
    f => filebase64("${path.module}/files/${f}")
  }
  # The Ops Agent's receiver + parser config. Delivered inline like the
  # watchdog artifacts rather than through the image's /opt/agnes-host
  # bundle: it configures a HOST service, so it must not depend on which
  # app image tag a VM happens to be pinned to.
  ops_agent_config_b64 = filebase64("${path.module}/files/ops-agent-config.yaml")

  # --- Which collector gets the container logs (var.container_logs_destination) ---
  #
  # Exactly one, because Docker allows exactly one log driver per container:
  # Cloud Logging needs `fluentd` (the Ops Agent is what re-parses the JSON
  # line), Datadog needs the default `json-file`. Empty resolves to Datadog
  # when it is on, because an operator who has the metrics and the monitors in
  # Datadog wants the logs next to them; "auto" is accepted as an explicit
  # spelling of the same thing.
  #
  # enable_gcp_logging stays the PERMIT switch (it is what grants the two IAM
  # roles), and these locals are the SELECT. A VM can therefore hold the grants
  # while shipping to Datadog, which makes flipping back a recreate rather than
  # an IAM change.
  container_logs_destination = (
    contains(["cloud_logging", "datadog", "none"], var.container_logs_destination)
    ? var.container_logs_destination
    : var.enable_datadog ? "datadog" : var.enable_gcp_logging ? "cloud_logging" : "none"
  )
  cloud_logging_logs_active = local.container_logs_destination == "cloud_logging"
  datadog_logs_active       = local.container_logs_destination == "datadog"

  # --- Opt-in Datadog host monitoring (var.enable_datadog) ---
  #
  # `env` is the single dimension every caller-side monitor scopes on. It
  # defaults to the GCP project id: unique per deployment, already known here,
  # and the same string the caller can push onto the GCE labels through
  # var.extra_labels so one identifier works in both consoles. coalesce()
  # skips the empty string, so an explicit datadog_env still wins.
  datadog_env = coalesce(var.datadog_env, var.gcp_project_id)

  # A secret already granted through runtime_secret_env / _multiline /
  # runtime_secrets (or to the dispatcher / kai-agent) is subtracted for the
  # reason the kai-agent set documents: two identical (project, secret, role,
  # member) bindings make the second apply fail with "already exists".
  datadog_secrets = var.enable_datadog ? setsubtract(
    toset(compact([var.datadog_api_key_secret])),
    setunion(
      toset(keys(var.runtime_secret_env)),
      toset(keys(var.runtime_secret_env_multiline)),
      toset(var.runtime_secrets),
      local.dispatcher_secrets,
      local.kai_agent_secrets,
      local.per_instance_oauth_secrets,
    ),
  ) : toset([])

  # Listed explicitly rather than swept with fileset(): every artifact has a
  # distinct install target and mode on the VM, so a file that appeared under
  # files/datadog/ without a matching install line would ride along in the
  # metadata blob and never be used.
  datadog_static_files = [
    "conf.d/disk.yaml",
    "conf.d/docker.yaml",
    "conf.d/systemd.yaml",
    "conf.d/directory.yaml",
    "agnes-datadog-pg-role.sh",
    "agnes-datadog-pg-role.service",
    "agnes-datadog-pg-role.timer",
  ]

  # One identity tag list per instance, shared by datadog.yaml and the
  # postgres check template. The postgres check attributes its series to the
  # resolved DB host (the side-car's container IP — a phantom host no host
  # tag ever joins), so the check must carry these tags per instance; a
  # second, diverging list would split the deployment's identity in two.
  datadog_tags = {
    for inst in local.all_instances : inst.name => concat([
      "customer:${var.customer_name}",
      "app:agnes",
      "service:agnes",
      "role:${inst.role}",
      "agnes_instance:${inst.name}",
      "managed:terraform",
    ], var.datadog_extra_tags)
  }

  # Unlike the flat watchdog map, this one is keyed BY INSTANCE: datadog.yaml
  # carries that VM's own tags and the HTTP/TLS checks its own hostnames. The
  # templatefile() call below indexes it with each.value.name.
  datadog_files_b64 = {
    for inst in local.all_instances : inst.name => var.enable_datadog ? merge(
      { for f in local.datadog_static_files : f => filebase64("${path.module}/files/datadog/${f}") },
      {
        "datadog.yaml" = base64encode(templatefile("${path.module}/files/datadog/datadog.yaml.tpl", {
          site        = var.datadog_site
          env         = local.datadog_env
          tags        = local.datadog_tags[inst.name]
          enable_logs = local.datadog_logs_active
        }))

        # Terraform renders the deployment identity (env + the tag list) into
        # the check template; @@DD_PG_PASSWORD@@ stays for the on-host role
        # script, exactly like @@DD_API_KEY@@ in datadog.yaml above. Without
        # the instance tags the check's series land on a phantom container-IP
        # host that no agent-level env/host tag ever joins.
        "postgres.yaml.tpl" = base64encode(templatefile("${path.module}/files/datadog/postgres.yaml.tpl", {
          env  = local.datadog_env
          tags = local.datadog_tags[inst.name]
        }))

        # A TLS VM probes its own public URL, because that is the path its
        # users take (Caddy, certificate and all). Anything else probes the
        # loopback port the app actually listens on — a public-name probe on a
        # VM with no domain would fail forever and mean nothing.
        "conf.d/http_check.yaml" = base64encode(templatefile("${path.module}/files/datadog/http_check.yaml.tpl", {
          base_url   = (inst.tls_mode == "caddy" && inst.domain != "") ? "https://${inst.domain}" : "http://127.0.0.1:8000"
          acme_hosts = (inst.tls_mode == "caddy" && inst.domain != "") ? [inst.domain] : []
        }))

        # An empty string means "remove this check from the VM" (see
        # _dd_install_artifact in the startup script): a VM that stops
        # terminating TLS must stop reporting on a certificate that is no
        # longer its concern, rather than keeping a stale config around.
        "conf.d/tls.yaml" = (inst.tls_mode == "caddy" && inst.domain != "") ? base64encode(templatefile("${path.module}/files/datadog/tls.yaml.tpl", {
          hosts = compact([inst.domain, try(inst.domain_alias, "")])
        })) : ""
      },
    ) : {}
  }

  otel_collector_version     = "0.163.2"
  otel_collector_deb_sha256  = "5a175c93c5a560368c1bdbf0ec25fdc06e7b7d852f424bf7dbc36da6fd495db7"
  otel_collector_any_enabled = anytrue([for inst in local.all_instances : inst.otel_collector_enabled])
  otel_collector_secrets     = local.otel_collector_any_enabled ? setsubtract(toset(compact([var.otel_collector.token_secret])), setunion(toset(keys(var.runtime_secret_env)), toset(keys(var.runtime_secret_env_multiline)), toset(var.runtime_secrets), local.dispatcher_secrets, local.kai_agent_secrets, local.per_instance_oauth_secrets, local.datadog_secrets, toset(flatten([for inst in local.all_instances : keys(inst.runtime_secret_env)])))) : toset([])
  otel_collector_journald_units = [
    "agnes-db-backup.service",
    "agnes-db-restore-full.service",
    "agnes-db-backup-schedule.service",
    "agnes-state-applier.service",
    "agnes-watchdog.service",
  ]
  otel_collector_config_b64 = {
    for inst in local.all_instances : inst.name => inst.otel_collector_enabled ? base64encode(templatefile("${path.module}/files/otel-collector/config.yaml.tpl", {
      env                    = inst.deployment_env != "" ? inst.deployment_env : inst.name
      role                   = inst.role
      instance               = inst.name
      customer               = var.customer_name
      endpoint               = var.otel_collector.endpoint
      headers                = var.otel_collector.headers
      base_url               = (inst.tls_mode == "caddy" && inst.domain != "") ? "https://${inst.domain}" : "http://127.0.0.1:8000"
      acme_hosts             = (inst.tls_mode == "caddy" && inst.domain != "") ? [inst.domain] : []
      tls_hosts              = (inst.tls_mode == "caddy" && inst.domain != "") ? compact([inst.domain, try(inst.domain_alias, "")]) : []
      postgres_enabled       = var.enable_datadog
      container_logs_enabled = !local.cloud_logging_logs_active
      journald_units         = local.otel_collector_journald_units
    })) : ""
  }
  # Per-VM OAuth (Sign-in with Google) secret names, derived from
  # var.oauth_secret_name_template. Empty template -> empty map ->
  # startup-script falls back to legacy `google-oauth-client-{id,secret}`.
  #
  # The {kind}/{role}/{name} substitution is done in HCL so the resolved
  # names are visible to the IAM resource (it needs the literal strings to
  # set secretAccessor on each).
  per_vm_oauth = var.oauth_secret_name_template == "" ? {} : {
    for inst in local.all_instances : inst.name => {
      id = replace(replace(replace(
        var.oauth_secret_name_template,
        "{kind}", "id"),
        "{role}", inst.role),
        "{name}", inst.name
      )
      secret = replace(replace(replace(
        var.oauth_secret_name_template,
        "{kind}", "secret"),
        "{role}", inst.role),
        "{name}", inst.name
      )
    }
  }
  # Deduplicated union — multiple VMs with the same role collapse to the
  # same name when the template uses {role}, and the toset() makes the
  # IAM resource for_each idempotent across those collisions.
  per_instance_oauth_secrets = toset(flatten([
    for k, v in local.per_vm_oauth : [v.id, v.secret]
  ]))

  # Opt-in LLM dispatcher (token-arbitrage PoC): secrets the VM SA needs
  # read access to when ANY instance in this module call enables it. The
  # flag is per-VM (dev-first rollouts), the config is module-wide.
  dispatcher_any_enabled = anytrue([for inst in local.all_instances : inst.dispatcher_enabled])
  dispatcher_secrets = local.dispatcher_any_enabled ? toset(compact([
    var.dispatcher_key_secret,
    var.dispatcher_vertex_sa_secret,
  ])) : toset([])

  # Opt-in embedded kai-agent turn engine: same shape as the dispatcher —
  # per-VM flag, module-wide config, secretAccessor only when some instance
  # actually enables it. Secrets already granted through runtime_secret_env
  # OR runtime_secrets are subtracted: a caller reusing one of the app's own
  # secrets for the engine would otherwise declare the same (project, secret,
  # role, member) IAM binding twice and the second apply errors with
  # "already exists" — the same duplicate-binding trap
  # oauth_secret_name_template documents.
  kai_agent_any_enabled = anytrue([for inst in local.all_instances : inst.kai_agent_enabled])
  kai_agent_secrets = local.kai_agent_any_enabled ? setsubtract(toset(compact([
    var.kai_agent_jwt_secret,
  ])), setunion(toset(keys(var.runtime_secret_env)), toset(keys(var.runtime_secret_env_multiline)), toset(var.runtime_secrets), local.dispatcher_secrets, local.per_instance_oauth_secrets)) : toset([])

  # What each VM's startup script receives as `runtime_secret_env`: the
  # module-wide map plus the instance's own, the latter winning.
  merged_runtime_secret_env = {
    for inst in local.all_instances :
    # local.artifacts_secret_env are the module's own two HMAC entries —
    # module-wide like var.runtime_secret_env, and still overridable by a
    # per-VM map, which is why they sit in the middle of the merge.
    inst.name => merge(var.runtime_secret_env, local.artifacts_secret_env, inst.runtime_secret_env)
  }

  # Per-VM additions to runtime_secret_env: the secret names that appear on
  # some instance's own map and nowhere else this module already grants.
  # Subtracting here rather than teaching every other set about this one
  # keeps the dependency one-directional — the sets below are computed
  # without knowing per-VM maps exist, so adding one can never turn an
  # existing grant into the duplicate (project, secret, role, member)
  # binding that errors the apply with "already exists".
  per_vm_runtime_secret_env_keys = setsubtract(
    toset(flatten([for inst in local.all_instances : keys(inst.runtime_secret_env)])),
    setunion(
      toset(keys(var.runtime_secret_env)),
      toset(keys(var.runtime_secret_env_multiline)),
      toset(var.runtime_secrets),
      local.dispatcher_secrets,
      local.kai_agent_secrets,
      local.per_instance_oauth_secrets,
      local.datadog_secrets,
    ),
  )

  module_owned_secret_ids = toset(concat(
    [
      google_secret_manager_secret.jwt.secret_id,
      google_secret_manager_secret.session.secret_id,
      google_secret_manager_secret.postgres.secret_id,
    ],
    keys(local.artifacts_secret_env),
  ))

  runtime_env_destinations = {
    for inst in local.all_instances :
    inst.name => concat(
      values(local.merged_runtime_secret_env[inst.name]),
      values(var.runtime_secret_env_multiline),
    )
  }

  runtime_env_quoted_helper_collisions = {
    for inst in local.all_instances :
    inst.name => sort([
      for d in distinct(values(local.merged_runtime_secret_env[inst.name])) : d
      if contains(local.runtime_env_destinations[inst.name], "${d}_QUOTED")
    ])
  }

  runtime_env_invalid_destinations = {
    for name, destinations in local.runtime_env_destinations :
    name => sort([for d in distinct(destinations) : d if !can(regex("^[A-Za-z_][A-Za-z0-9_]*$", d))])
  }

  runtime_env_module_owned_secrets = {
    for inst in local.all_instances :
    inst.name => sort(tolist(setintersection(
      toset(concat(
        keys(var.runtime_secret_env),
        keys(inst.runtime_secret_env),
        keys(var.runtime_secret_env_multiline),
      )),
      local.module_owned_secret_ids,
    )))
  }

  # --- Vendor-neutral per-instance branding -> /data/state/instance.yaml ---
  # The startup script seeds instance.yaml on FIRST boot only (it never clobbers
  # an existing file). These locals turn the optional per-VM branding fields into
  # the `instance:` + `theme:` YAML blocks the script appends. Assembled here —
  # not in the shell template — so yamlencode handles the multi-line SVG /
  # custom_scripts HTML escaping + indentation for us, and so an unset caller
  # collapses to "" (no bytes appended -> a byte-for-byte identical file).
  #
  # Each map keeps ONLY the keys the caller actually set (drop null + ""), so
  # partial branding (e.g. a logo but no theme colours) emits exactly its subset.
  #
  # D1 (config-ownership remediation, 2026-08): `theme` (the palette NAME —
  # "blue"/"paper"/etc., not the colour-override `theme:` block below) moved
  # into this seed from an always-wins `.env` line the
  # startup script used to rewrite on EVERY boot, which permanently shadowed
  # the admin UI's `/admin/server-config` control of the same knob. Seeded
  # here instead: Terraform still sets the day-1 value, the admin UI owns it
  # from day 2 onward. Per-instance, like the branding fields above.
  # `home_route` is the same handoff but module-wide (one value for every VM,
  # mirroring its historical `var.home_route` env behavior) rather than
  # per-instance.
  instance_brand_scalars = {
    for inst in local.all_instances : inst.name => {
      for k, v in {
        name        = try(inst.display_name, "")
        logo_svg    = try(inst.logo_svg, "")
        brand       = try(inst.brand, "")
        brand_short = try(inst.brand_short, "")
        subtitle    = try(inst.subtitle, "")
        copyright   = try(inst.copyright, "")
        favicon     = try(inst.favicon, "")
        theme       = try(inst.theme, "")
        slug        = try(inst.instance_slug, "")
        home_route  = var.home_route
      } : k => v if v != null && v != ""
    }
  }
  instance_theme_colors = {
    for inst in local.all_instances : inst.name => {
      for k, v in {
        primary        = try(inst.theme_colors.primary, null)
        primary_dark   = try(inst.theme_colors.primary_dark, null)
        primary_light  = try(inst.theme_colors.primary_light, null)
        background     = try(inst.theme_colors.background, null)
        surface        = try(inst.theme_colors.surface, null)
        border         = try(inst.theme_colors.border, null)
        text_primary   = try(inst.theme_colors.text_primary, null)
        text_secondary = try(inst.theme_colors.text_secondary, null)
        success        = try(inst.theme_colors.success, null)
        warning        = try(inst.theme_colors.warning, null)
        error          = try(inst.theme_colors.error, null)
        font_primary   = try(inst.theme_colors.font_primary, null)
        radius         = try(inst.theme_colors.radius, null)
      } : k => v if v != null && v != ""
    }
  }
  # D1: studio toggle — same first-boot-seed handoff as theme/
  # home_route above, module-wide (studio_enabled applies uniformly to every
  # VM, mirroring its historical `var.studio_enabled` env behavior). Emitted
  # only when explicitly TRUE, and the variable defaults to false: the app's
  # own default flipped to false when the admin cleanup retired the Studio
  # surface, so a non-customized instance's seed stays empty — the rule is
  # "seed nothing when the request matches the app default", and this
  # condition inverted with that default. Leaving it as
  # `var.studio_enabled ? {} : {enabled = false}` would have seeded nothing
  # for an operator asking for `true` and quietly given them a disabled
  # Studio.
  instance_studio_map = var.studio_enabled ? { enabled = true } : {}
  # D1 residual (2026-08): `data_source.type` — the last knob still rewritten
  # by an always-wins `.env` line (`DATA_SOURCE=...`) on every boot, which
  # permanently shadowed the admin UI's `/admin/server-config` control of the
  # same knob (app/instance_config.py::get_data_source_type() now also flips
  # its own precedence to prefer this overlay over a stale env var). Same
  # first-boot-seed handoff as studio_enabled above — module-wide, one value
  # for every VM, mirroring its historical `var.data_source` env behavior.
  instance_data_source_map = var.data_source != "" ? { type = var.data_source } : {}
  # Assemble the top-level YAML map, dropping empty sub-blocks: `instance:` gets
  # the scalar branding keys plus custom_scripts (verbatim); `theme:` gets the
  # set colours; `studio:` gets the toggle above; `data_source:` gets the
  # connector type. base64(yamlencode(...)) — but only when the map is
  # non-empty, so a no-branding VM resolves to "" and the startup script
  # appends nothing.
  instance_llm_vertex = {
    for inst in local.all_instances : inst.name => {
      provider = "vertex"
      vertex = {
        project_id = try(inst.llm_vertex.project_id, "")
        region     = try(inst.llm_vertex.region, "")
      }
    }
  }
  instance_llm_model = {
    for inst in local.all_instances : inst.name => {
      for k, v in { model = try(inst.llm_vertex.model, "") } : k => v if v != ""
    }
  }
  instance_llm_seed = {
    for inst in local.all_instances : inst.name => {
      for section, value in {
        ai = merge(local.instance_llm_vertex[inst.name], local.instance_llm_model[inst.name])
        chat = merge(
          { llm = merge(local.instance_llm_vertex[inst.name], local.instance_llm_model[inst.name]) },
          { for k, v in { vertex_background_model = try(inst.llm_vertex.background_model, "") } : k => v if v != "" },
          { for k, v in { enabled = true } : k => v if try(inst.llm_vertex.chat_enabled, false) }
        )
      } : section => value if try(inst.llm_vertex, null) != null
    }
  }
  instance_branding_map = {
    for inst in local.all_instances : inst.name => merge(
      local.instance_llm_seed[inst.name],
      (length(local.instance_brand_scalars[inst.name]) > 0 || length(try(inst.custom_scripts, [])) > 0) ? {
        instance = merge(
          local.instance_brand_scalars[inst.name],
          length(try(inst.custom_scripts, [])) > 0 ? { custom_scripts = inst.custom_scripts } : {}
        )
      } : {},
      length(local.instance_theme_colors[inst.name]) > 0 ? { theme = local.instance_theme_colors[inst.name] } : {},
      length(local.instance_studio_map) > 0 ? { studio = local.instance_studio_map } : {},
      length(local.instance_data_source_map) > 0 ? { data_source = local.instance_data_source_map } : {}
    )
  }
  instance_branding_b64 = {
    for name, m in local.instance_branding_map :
    name => length(m) > 0 ? base64encode(yamlencode(m)) : ""
  }
}

# --- Secrets ---

resource "google_secret_manager_secret" "jwt" {
  secret_id = "agnes-${var.customer_name}-jwt-secret"
  project   = var.gcp_project_id
  replication {
    auto {}
  }
}

resource "random_password" "jwt" {
  length  = 48
  special = false
}

resource "google_secret_manager_secret_version" "jwt" {
  secret      = google_secret_manager_secret.jwt.id
  secret_data = random_password.jwt.result
}

# SESSION_SECRET — signs the app's session cookies (app/secrets.py::get_session_secret).
# Single-node deployments fall back to a per-node generated-and-persisted file, but a
# role-split (multi-process) deployment needs every process to agree on the same value,
# so this module provisions it the same way as the JWT secret: minted once here, fetched
# fresh from Secret Manager on every boot (no on-VM fallback generation).
resource "google_secret_manager_secret" "session" {
  secret_id = "agnes-${var.customer_name}-session-secret"
  project   = var.gcp_project_id
  replication {
    auto {}
  }
}

resource "random_password" "session" {
  length  = 48
  special = false
}

resource "google_secret_manager_secret_version" "session" {
  secret      = google_secret_manager_secret.session.id
  secret_data = random_password.session.result
}

# Postgres password for the side-car postgres:16-alpine container.
# Startup-script pulls this and writes POSTGRES_PASSWORD + DATABASE_URL
# into /opt/agnes/.env before docker compose up.
resource "google_secret_manager_secret" "postgres" {
  secret_id = "agnes-${var.customer_name}-postgres-password"
  project   = var.gcp_project_id
  replication {
    auto {}
  }
}

resource "random_password" "postgres" {
  length  = 32
  special = false # PG-friendly; avoids shell-quoting in startup-script
}

resource "google_secret_manager_secret_version" "postgres" {
  secret      = google_secret_manager_secret.postgres.id
  secret_data = random_password.postgres.result
}

# --- VM service account (dedicated, read-only on specific secrets only) ---

resource "google_service_account" "vm" {
  account_id   = "agnes-${var.customer_name}-vm"
  display_name = "Agnes VM runtime SA (${var.customer_name})"
  project      = var.gcp_project_id
}

# --- Artifacts (docs/artifacts.md; spec 2026-09-15) ---------------
#
# Off by default (var.artifacts_enabled). A dedicated bucket — never the
# distribution mirror's — because artifact blobs are author content with
# their own retention (versioned, 30-day soft delete, noncurrent versions
# purged after 30 days) and their own access story (an HMAC key scoped to
# THIS bucket only, not the VM SA's general storage.objectAdmin, which does
# not exist).

resource "random_id" "artifacts_bucket" {
  count       = var.artifacts_enabled || var.artifacts_keep_bucket ? 1 : 0
  byte_length = 4
}

resource "google_storage_bucket" "artifacts" {
  count                       = var.artifacts_enabled || var.artifacts_keep_bucket ? 1 : 0
  name                        = "agnes-${var.customer_name}-artifacts-${random_id.artifacts_bucket[0].hex}"
  project                     = var.gcp_project_id
  location                    = var.region
  uniform_bucket_level_access = true

  lifecycle {
    # A bucket created before the random suffix keeps its name; dropping this
    # would replace it, and the replacement destroys every stored artifact.
    ignore_changes = [name]

    precondition {
      condition     = !var.artifacts_enabled || length(local.artifacts_hosts_in_use) > 0
      error_message = "artifacts_enabled = true needs a reader host on at least one VM — give the prod VM a domain (its host is then artifacts.<domain>), or set artifacts_host (prod) or an instance's own artifacts_host; the reader host has no same-origin fallback."
    }
    precondition {
      condition     = !var.artifacts_enabled || length(distinct(local.artifacts_hosts_canonical)) == length(local.artifacts_hosts_canonical)
      error_message = "two VMs resolve to the same artifacts_host — each instance needs its own reader hostname (DNS can point a name at only one of them)."
    }
    precondition {
      condition     = length(setintersection(toset(local.artifacts_hosts_canonical), toset(local.primary_hostnames_canonical))) == 0
      error_message = "an artifacts_host equals a VM's domain or domain_alias — the reader host must be a separate hostname, and two Caddy site blocks sharing one address stop Caddy from starting (DNS also points a name at only one VM)."
    }
  }

  versioning {
    enabled = true
  }

  # Belt-and-suspenders retention: soft delete recovers a HARD delete (bucket
  # or object) for 30 days; the lifecycle rule below only ever removes
  # NONCURRENT versions the two-phase blob-delete outbox has already
  # superseded, never a live object.
  soft_delete_policy {
    retention_duration_seconds = 2592000 # 30 days
  }

  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 30
    }
    action {
      type = "Delete"
    }
  }
}

# HMAC key on the VM's own service account — this is what
# artifacts.object_store.access_key_env / secret_key_env resolve to (S3
# SigV4 credentials for the GCS S3-interop endpoint). Scoped access below
# (vm_artifacts_bucket) is what actually limits what the key can reach;
# the key itself carries no permissions of its own.
resource "google_storage_hmac_key" "artifacts" {
  count                 = local.artifacts_hmac ? 1 : 0
  project               = var.gcp_project_id
  service_account_email = google_service_account.vm.email
}

resource "google_secret_manager_secret" "artifacts_access_key" {
  count     = local.artifacts_hmac ? 1 : 0
  secret_id = "agnes-${var.customer_name}-artifacts-access-key"
  project   = var.gcp_project_id
  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "artifacts_access_key" {
  count       = local.artifacts_hmac ? 1 : 0
  secret      = google_secret_manager_secret.artifacts_access_key[0].id
  secret_data = google_storage_hmac_key.artifacts[0].access_id
}

resource "google_secret_manager_secret" "artifacts_secret_key" {
  count     = local.artifacts_hmac ? 1 : 0
  secret_id = "agnes-${var.customer_name}-artifacts-secret-key"
  project   = var.gcp_project_id
  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "artifacts_secret_key" {
  count       = local.artifacts_hmac ? 1 : 0
  secret      = google_secret_manager_secret.artifacts_secret_key[0].id
  secret_data = google_storage_hmac_key.artifacts[0].secret
}

# roles/storage.objectAdmin scoped to the artifacts bucket ONLY — the VM
# service account otherwise has no bucket-level storage grant at all, so this
# is strictly additive and cannot reach any other bucket in the project.
resource "google_storage_bucket_iam_member" "vm_artifacts_bucket" {
  count  = var.artifacts_enabled ? 1 : 0
  bucket = google_storage_bucket.artifacts[0].name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.vm.email}"
}

# Grant read access only to the JWT secret this module owns.
# Not project-wide — if the customer adds unrelated secrets (e.g. Stripe key)
# to the same project, Agnes VM must NOT be able to read them.
resource "google_secret_manager_secret_iam_member" "vm_jwt" {
  project   = var.gcp_project_id
  secret_id = google_secret_manager_secret.jwt.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# Same scoped read access for the session secret — mirrors vm_jwt above.
resource "google_secret_manager_secret_iam_member" "vm_session" {
  project   = var.gcp_project_id
  secret_id = google_secret_manager_secret.session.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# Same scoped read access for the postgres password secret.
resource "google_secret_manager_secret_iam_member" "vm_postgres" {
  project   = var.gcp_project_id
  secret_id = google_secret_manager_secret.postgres.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# Grant read access to additional secrets the app needs (e.g. keboola-storage-token).
# Caller specifies these via var.runtime_secrets. Each secret must already exist.
resource "google_secret_manager_secret_iam_member" "vm_runtime" {
  for_each  = toset(var.runtime_secrets)
  project   = var.gcp_project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# The artifacts HMAC credentials ride the SAME runtime_secret_env
# mechanism as every other app-level secret (Anthropic, Slack, ...) rather
# than a bespoke template variable — the module merges its own two entries
# into the caller-supplied map, so the generic IAM grant below and the
# generic startup-script env-injection loop pick them up unmodified.
locals {
  artifacts_hmac = var.artifacts_enabled && var.artifacts_store_backend == "s3"
  artifacts_secret_env = local.artifacts_hmac ? {
    (google_secret_manager_secret.artifacts_access_key[0].secret_id) = "AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY"
    (google_secret_manager_secret.artifacts_secret_key[0].secret_id) = "AGNES_ARTIFACTS_OBJECT_STORE_SECRET_KEY"
  } : {}
  runtime_secret_env_effective = merge(var.runtime_secret_env, local.artifacts_secret_env)

  artifacts_host_by_vm = {
    for inst in local.all_instances : inst.name => (
      !var.artifacts_enabled ? "" :
      try(inst.artifacts_host, "") != "" ? inst.artifacts_host :
      inst.name != var.prod_instance.name ? "" :
      var.artifacts_host != "" ? var.artifacts_host :
      var.prod_instance.domain != "" ? "artifacts.${var.prod_instance.domain}" : ""
    )
  }
  artifacts_hosts_in_use    = compact(values(local.artifacts_host_by_vm))
  artifacts_hosts_canonical = [for h in local.artifacts_hosts_in_use : lower(trimsuffix(h, "."))]
  primary_hostnames_canonical = [
    for h in compact(flatten([for inst in local.all_instances : [inst.domain, try(inst.domain_alias, "")]])) :
    lower(trimsuffix(h, "."))
  ]
}

# Grant read access to secrets that get auto-injected as .env entries (Anthropic,
# Anthropic, Slack, etc.) per var.runtime_secret_env (plus the artifacts
# entries merged in above). The startup script iterates this map and writes
# one `<env_var>=$(gcloud secrets ...)` line per entry to /opt/agnes/.env.
resource "google_secret_manager_secret_iam_member" "vm_runtime_env" {
  for_each  = local.runtime_secret_env_effective
  project   = var.gcp_project_id
  secret_id = each.key
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# Same grant for secret names that only a per-VM `runtime_secret_env` map
# names. The shared VM SA means the grant is module-wide even though the
# .env line is not — per-VM scopes which instance HOLDS the value, not which
# one could read it (see the OAuth note below).
resource "google_secret_manager_secret_iam_member" "vm_runtime_env_per_vm" {
  for_each  = local.per_vm_runtime_secret_env_keys
  project   = var.gcp_project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# Same grant for the multiline map (base64 transport — see the variable's
# description). A secret name also present in runtime_secret_env is skipped:
# declaring the identical (project, secret, role, member) binding twice
# errors the apply with "already exists" — the documented duplicate-binding
# trap.
resource "google_secret_manager_secret_iam_member" "vm_runtime_env_multiline" {
  for_each  = { for k, v in var.runtime_secret_env_multiline : k => v if !contains(keys(var.runtime_secret_env), k) }
  project   = var.gcp_project_id
  secret_id = each.key
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# Dispatcher secrets (API key + Vertex SA key JSON) — read-only, and only
# when some instance actually enables the dispatcher. Both secrets must
# already exist (created out-of-band, like the OAuth clients above).
resource "google_secret_manager_secret_iam_member" "vm_dispatcher" {
  for_each  = local.dispatcher_secrets
  project   = var.gcp_project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

resource "google_secret_manager_secret_iam_member" "vm_kai_agent" {
  for_each  = local.kai_agent_secrets
  project   = var.gcp_project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# Per-VM OAuth client secrets, expanded from var.oauth_secret_name_template.
# Granted to the same shared VM SA (all VMs in this module call use one SA, so
# every per-VM OAuth secret is technically readable from every VM — isolation
# comes from distinct OAuth clients with different redirect URIs at Google's
# end, not from at-rest read scoping). A per-VM SA refactor is tracked
# separately. When the template is empty the local resolves to an empty set
# and this resource is a noop (legacy `google-oauth-client-{id,secret}` are
# still listed by the caller in var.runtime_secrets and bound there).
resource "google_secret_manager_secret_iam_member" "vm_oauth" {
  for_each  = local.per_instance_oauth_secrets
  project   = var.gcp_project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# Datadog agent API key. One secret, granted only when monitoring is enabled.
# Kept out of runtime_secret_env on purpose: that path lands the value in
# /opt/agnes/.env, which every container reads. The startup script fetches this
# one at boot and writes it only into /etc/datadog-agent/datadog.yaml.
resource "google_secret_manager_secret_iam_member" "vm_datadog" {
  for_each  = local.datadog_secrets
  project   = var.gcp_project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

resource "google_secret_manager_secret_iam_member" "vm_otel_collector" {
  for_each  = local.otel_collector_secrets
  project   = var.gcp_project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# Cloud Logging writer for the Ops Agent that receives the containers' logs
# over Docker's fluentd driver (docker-compose.gcp-logging.yml, permitted by
# var.enable_gcp_logging). The agent authenticates as the VM's service
# account — the dedicated SA above, attached to every instance below — and
# without this role every flush fails. It no longer takes the instance down:
# the driver is async, so a collector that cannot authenticate costs log
# lines and nothing else (it used to, which is what #1557 was). The startup
# script's boot-time probe then leaves the overlay disarmed with a loud
# warning and the logs stay local; this binding is what makes the
# default-on feature actually work. Unlike the secret grants above this one is
# project-level: roles/logging.logWriter only permits writing log entries,
# and the driver's log target has no narrower resource to bind on. The
# identity running `terraform apply` must be able to modify project IAM
# policy (e.g. roles/resourcemanager.projectIamAdmin) — if it cannot, the
# apply fails visibly here, which beats a latent VM that dies on a cron
# tick; either grant the role out-of-band or set enable_gcp_logging=false.
resource "google_project_iam_member" "vm_log_writer" {
  count   = var.enable_gcp_logging ? 1 : 0
  project = var.gcp_project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.vm.email}"
}

# The Ops Agent the logging feature installs runs a second sub-agent, an
# OpenTelemetry collector, which cannot be switched off — only emptied. With
# no receivers on its metrics pipeline (files/ops-agent-config.yaml) it still
# exports the agent's own agent.googleapis.com/agent/* self-metrics, and
# without this role every export cycle fails and floods the serial console
# with monitoring.timeSeries.create PermissionDenied. The role therefore buys
# silence, not ingestion: the host metrics Cloud Monitoring would charge for
# are off in the config, because enable_datadog is what collects those.
resource "google_project_iam_member" "vm_metric_writer" {
  count   = var.enable_gcp_logging ? 1 : 0
  project = var.gcp_project_id
  role    = "roles/monitoring.metricWriter"
  member  = "serviceAccount:${google_service_account.vm.email}"
}

# --- Network ---

# Web firewall: 80/443 for Caddy (TLS), 8000 only when TLS is disabled (direct HTTP).
# Separate rule for SSH (port 22) — default restricted to IAP tunnel range.
locals {
  # Security audit F12: raw :8000 must be exposed PER-INSTANCE, gated on THAT
  # VM's own tls_mode — never fleet-wide. The previous `anytrue(...)` over a
  # shared tag opened :8000 on the TLS-fronted prod VM as soon as any dev VM
  # defaulted to tls_mode="none", letting an on-path attacker reach the prod
  # app in cleartext on :8000. The shared web rule now only carries 80/443; a
  # separate rule opens 8000 solely for VMs tagged raw-http (see below).
  raw_http_instance_names = [for inst in local.all_instances : inst.name if inst.tls_mode != "caddy"]
  expose_raw_http_port    = length(local.raw_http_instance_names) > 0
  raw_http_tag            = "agnes-${var.customer_name}-rawhttp"
}

resource "google_compute_firewall" "web" {
  name    = "agnes-${var.customer_name}-allow-web"
  project = var.gcp_project_id
  network = "default"

  allow {
    protocol = "tcp"
    ports    = ["80", "443"]
  }

  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["agnes-${var.customer_name}"]
}

# Raw :8000 — only VMs whose OWN tls_mode != "caddy" carry the raw-http tag, so
# a TLS-fronted (caddy) VM never exposes plaintext :8000 even when a sibling dev
# VM does. Created only when at least one instance needs it.
resource "google_compute_firewall" "web_raw" {
  count   = local.expose_raw_http_port ? 1 : 0
  name    = "agnes-${var.customer_name}-allow-web-raw"
  project = var.gcp_project_id
  network = "default"

  allow {
    protocol = "tcp"
    ports    = ["8000"]
  }

  source_ranges = ["0.0.0.0/0"]
  target_tags   = [local.raw_http_tag]
}

resource "google_compute_firewall" "ssh" {
  name    = "agnes-${var.customer_name}-allow-ssh"
  project = var.gcp_project_id
  network = "default"

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }

  source_ranges = var.firewall_ssh_source_ranges
  target_tags   = ["agnes-${var.customer_name}"]
}

# --- Backup policy: daily snapshot with 30-day retention ---

resource "google_compute_resource_policy" "daily_backup" {
  name    = "agnes-${var.customer_name}-daily-backup"
  project = var.gcp_project_id
  region  = var.region

  snapshot_schedule_policy {
    schedule {
      daily_schedule {
        days_in_cycle = 1
        start_time    = "02:00"
      }
    }
    retention_policy {
      max_retention_days    = 30
      on_source_disk_delete = "KEEP_AUTO_SNAPSHOTS"
    }
    snapshot_properties {
      labels = {
        app      = "agnes"
        customer = var.customer_name
      }
    }
  }
}

# --- Persistent data disks + VMs (prod + dev) ---

resource "google_compute_disk" "data" {
  for_each = { for inst in local.all_instances : inst.name => inst }

  name    = "${each.value.name}-data"
  project = var.gcp_project_id
  zone    = var.zone
  size    = each.value.data_disk_gb
  type    = "pd-ssd"

  labels = merge(var.extra_labels, {
    app      = "agnes"
    customer = var.customer_name
    role     = each.value.role
    managed  = "terraform"
  })
}

# Attach daily backup policy to data disks (boot disks are ephemeral,
# app code lives in the image so no need to snapshot them)
resource "google_compute_disk_resource_policy_attachment" "data_backup" {
  for_each = { for inst in local.all_instances : inst.name => inst }

  project = var.gcp_project_id
  zone    = var.zone
  disk    = google_compute_disk.data[each.key].name
  name    = google_compute_resource_policy.daily_backup.name
}

resource "google_compute_address" "ip" {
  for_each = { for inst in local.all_instances : inst.name => inst }

  name    = "${each.value.name}-ip"
  project = var.gcp_project_id
  region  = var.region

  labels = merge(var.extra_labels, {
    app      = "agnes"
    customer = var.customer_name
    role     = each.value.role
    managed  = "terraform"
  })
}

locals {
  capacity_reservations = {
    for inst in local.all_instances : "${inst.name}-${reverse(split("/", inst.machine_type))[0]}" => merge(inst, {
      reserved_machine_type = reverse(split("/", inst.machine_type))[0]
    })
    if inst.capacity_reservation
  }
  capacity_reservation_name_by_vm = { for name, inst in local.capacity_reservations : inst.name => name }
}

resource "google_compute_reservation" "vm" {
  for_each = local.capacity_reservations

  name                          = each.key
  project                       = var.gcp_project_id
  zone                          = var.zone
  description                   = "Standing capacity for the Agnes VM ${each.value.name}"
  specific_reservation_required = true

  specific_reservation {
    count = 1
    instance_properties {
      machine_type = each.value.reserved_machine_type
    }
  }

  lifecycle {
    precondition {
      condition     = length(each.key) <= 63
      error_message = "The capacity reservation name ${each.key} (VM name + machine type) is longer than the 63 characters GCE allows; shorten the VM name."
    }
  }
}

resource "terraform_data" "artifacts_store_backend" {
  for_each         = { for inst in local.all_instances : inst.name => inst }
  triggers_replace = local.artifacts_host_by_vm[each.key] != "" ? var.artifacts_store_backend : ""
}

resource "google_compute_instance" "vm" {
  for_each = { for inst in local.all_instances : inst.name => inst }

  name         = each.value.name
  project      = var.gcp_project_id
  machine_type = each.value.machine_type
  zone         = var.zone
  # F12: the raw-http tag (opens :8000) is attached ONLY to VMs whose own
  # tls_mode != "caddy", so a caddy/TLS VM never exposes plaintext :8000.
  tags = concat(
    ["agnes-${var.customer_name}"],
    each.value.tls_mode != "caddy" ? [local.raw_http_tag] : [],
  )

  # Without this, a `machine_type` change in TF triggers a full
  # ForceNew (destroy + recreate) of the VM. The data disk would
  # survive (it's a separate `attached_disk`), but VM-local state
  # — fingerprints, journald, ephemeral caches — would not. With
  # `true`, the provider stops the VM, mutates the field, and
  # restarts it in place, which is what an operator resizing a
  # running deployment actually wants.
  allow_stopping_for_update = true

  dynamic "reservation_affinity" {
    for_each = contains(keys(local.capacity_reservation_name_by_vm), each.key) ? [google_compute_reservation.vm[local.capacity_reservation_name_by_vm[each.key]].name] : []
    content {
      type = "SPECIFIC_RESERVATION"
      specific_reservation {
        key    = "compute.googleapis.com/reservation-name"
        values = [reservation_affinity.value]
      }
    }
  }

  # Opt-in per VM. Until this was wired, a deployment could only set the flag
  # out of band, and the provider's own `false` default silently reverted it on
  # the next apply — the module never sent the attribute, so every plan
  # proposed turning the protection back off.
  deletion_protection = each.value.deletion_protection

  boot_disk {
    initialize_params {
      image = var.boot_image
      size  = each.value.disk_size_gb
      type  = "pd-ssd"
    }
  }

  attached_disk {
    source      = google_compute_disk.data[each.key].self_link
    device_name = "data"
  }

  network_interface {
    network = "default"
    access_config {
      nat_ip = google_compute_address.ip[each.key].address
    }
  }

  metadata = {
    enable-oslogin = "TRUE"
  }

  metadata_startup_script = templatefile("${path.module}/startup-script.sh.tpl", {
    customer_name             = var.customer_name
    image_repo                = var.image_repo
    caddy_image               = var.caddy_image
    postgres_image            = var.postgres_image
    redis_image               = var.redis_image
    redis_image_ref           = var.redis_image != "" ? var.redis_image : "redis:7-alpine"
    image_tag                 = each.value.image_tag
    app_mem_limit             = each.value.app_mem_limit
    scheduler_mem_limit       = each.value.scheduler_mem_limit
    postgres_mem_limit        = each.value.postgres_mem_limit
    caddy_mem_limit           = each.value.caddy_mem_limit
    app_cpus                  = each.value.app_cpus
    scheduler_cpus            = each.value.scheduler_cpus
    upgrade_mode              = each.value.upgrade_mode
    upgrade_schedule          = each.value.upgrade_schedule
    upgrade_max_defer_seconds = each.value.upgrade_max_defer_seconds
    tls_mode                  = each.value.tls_mode
    domain                    = each.value.domain
    domain_alias              = each.value.domain_alias
    # ui_layout is deliberately NOT forwarded: the rail chrome is
    # unconditional in the app (Wave 0, 2026-08), so there is no env line to
    # write. The variable stays declared + validated in variables.tf so a root
    # still asking for "topnav" fails the plan instead of silently getting rail.
    #
    # theme is likewise NOT forwarded as a separate template var
    # (D1, 2026-08): they ride the `instance_branding_b64` first-boot seed
    # blob below instead of an always-wins `.env` line — see
    # `instance_brand_scalars` above.
    # Web-chat provider pin (AGNES_CHAT_PROVIDER) — "" writes no env line and
    # the instance follows instance.yaml / the app default. Unlike theme
    # above, this ONE stays an env line: it pins deployment-
    # provisioned backing (the kai-agent sidecar / apps-runner), not a pure
    # presentation choice, so it is out of scope for the D1 handoff.
    chat_provider = each.value.chat_provider
    # Vendor-neutral branding for the FIRST-boot instance.yaml (logo/brand/
    # theme colours/custom_scripts), pre-rendered to a base64'd YAML fragment —
    # "" when the caller set no branding on this VM.
    instance_branding_b64 = local.instance_branding_b64[each.value.name]
    acme_email            = var.acme_email != "" ? var.acme_email : var.seed_admin_email
    # `data_source` still reaches the startup script (used ONLY for the
    # boot-time "do we need the keboola-storage-token secret?" gate) but no
    # longer writes a `DATA_SOURCE=...` line into `.env` (D1 residual,
    # 2026-08) — the app-visible value rides `instance_branding_b64`'s
    # `data_source.type` first-boot seed instead. See
    # `instance_data_source_map` above.
    data_source       = var.data_source
    keboola_stack_url = var.keboola_stack_url
    # #2515 credential-endpoint egress. Assembled here rather than in the
    # shell so "which leaves are pinned" is reviewable in the plan diff, and
    # so an instance with no `keboola_stack_url` renders an empty string
    # (= nothing pinned) instead of three locks pointing at "".
    config_endpoint_locks = join(",", compact(concat(
      var.pin_keboola_endpoints && var.keboola_stack_url != "" ? [
        "data_source.keboola.stack_url=${var.keboola_stack_url}",
        "auth.keboola.stack_url=${var.keboola_stack_url}",
        "auth.keboola.oauth_host=${var.keboola_stack_url}",
      ] : [],
      [var.config_endpoint_locks],
    )))
    llm_base_url_host_allowlist     = var.llm_base_url_host_allowlist
    seed_admin_email                = var.seed_admin_email
    seed_admin_password             = var.enable_seed_password ? var.seed_admin_password : ""
    role                            = each.value.role
    oauth_client_id_secret_name     = try(local.per_vm_oauth[each.value.name].id, "")
    oauth_client_secret_secret_name = try(local.per_vm_oauth[each.value.name].secret, "")
    # Per-VM entries win, by secret name AND by destination env var — see
    # local.merged_runtime_secret_env for why the second half is not free.
    runtime_secret_env           = local.merged_runtime_secret_env[each.value.name]
    runtime_secret_env_multiline = var.runtime_secret_env_multiline
    # home_route / studio_enabled are likewise NOT forwarded as separate
    # template vars (D1, 2026-08) — see the theme note above; both
    # ride instance_branding_b64 now.
    data_apps_enabled        = each.value.data_apps_enabled
    data_apps_subdomain_base = each.value.data_apps_subdomain_base
    data_apps_runtime_image  = var.data_apps_runtime_image
    # Artifacts: "" host renders no .env lines (feature off on this VM).
    artifacts_host                = local.artifacts_host_by_vm[each.value.name]
    artifacts_bucket              = var.artifacts_enabled ? try(google_storage_bucket.artifacts[0].name, "") : ""
    artifacts_prefix              = "agnes/artifacts/${each.value.name}"
    artifacts_store_backend       = var.artifacts_store_backend
    enable_watchdog               = var.enable_watchdog
    cloud_logging_logs_active     = local.cloud_logging_logs_active
    alert_webhook_url             = var.alert_webhook_url
    watchdog_files_b64            = local.watchdog_files_b64
    ops_agent_config_b64          = local.ops_agent_config_b64
    enable_datadog                = var.enable_datadog
    datadog_api_key_secret        = var.datadog_api_key_secret
    datadog_agent_version         = var.datadog_agent_version
    datadog_files_b64             = local.datadog_files_b64[each.value.name]
    otel_collector_enabled        = each.value.otel_collector_enabled
    otel_collector_config_b64     = local.otel_collector_config_b64[each.value.name]
    otel_collector_version        = local.otel_collector_version
    otel_collector_deb_sha256     = local.otel_collector_deb_sha256
    otel_collector_token_secret   = var.otel_collector.token_secret
    dispatcher_enabled            = each.value.dispatcher_enabled
    dispatcher_image              = var.dispatcher_image
    dispatcher_key_secret         = var.dispatcher_key_secret
    dispatcher_vertex_sa_secret   = var.dispatcher_vertex_sa_secret
    dispatcher_policies_b64       = base64encode(var.dispatcher_policies)
    kai_agent_enabled             = each.value.kai_agent_enabled
    kai_agent_mem_limit           = each.value.kai_agent_mem_limit
    kai_agent_cpus                = each.value.kai_agent_cpus
    kai_agent_pg_mem_limit        = each.value.kai_agent_pg_mem_limit
    kai_agent_broker_mcp_enabled  = each.value.kai_agent_broker_mcp_enabled
    kai_agent_broker_otlp_enabled = each.value.kai_agent_broker_otlp_enabled
    # Per-VM sandbox backend for the engine ("e2b" | "docker") + the image the
    # docker backend runs; validated together in the precondition below.
    kai_sandbox_backend = each.value.kai_sandbox_backend
    kai_sandbox_image   = var.kai_sandbox_image
    # The gateway follows the backend unless pinned explicitly — a VM rolling
    # its DEFAULT back to e2b keeps the gateway (and every chat already on it)
    # by setting kai_sandbox_gateway_enabled = true alongside.
    kai_sandbox_gateway_enabled = each.value.kai_sandbox_gateway_enabled == null ? each.value.kai_sandbox_backend == "docker" : each.value.kai_sandbox_gateway_enabled
    # Pre-started spares the gateway keeps ready. A TF field and not an .env
    # hand-edit for the reason kai_agent_mem_limit is one: the startup script
    # rewrites .env from scratch on every boot, so a hand-set value would
    # silently drop back to 0 at the next one.
    kai_sandbox_warm_pool = each.value.kai_sandbox_warm_pool
    deployment_env        = each.value.deployment_env != "" ? each.value.deployment_env : each.value.name
    # Per-VM override first, module-wide pin otherwise (see the instance
    # object's kai_agent_image field).
    kai_agent_image             = each.value.kai_agent_image != "" ? each.value.kai_agent_image : var.kai_agent_image
    kai_agent_jwt_secret        = var.kai_agent_jwt_secret
    kai_agent_model             = var.kai_agent_model
    kai_agent_utility_model     = var.kai_agent_utility_model
    extraction_worker_enabled   = each.value.extraction_worker_enabled
    extraction_worker_image     = var.extraction_worker_image
    extraction_worker_mem_limit = each.value.extraction_worker_mem_limit
    extraction_worker_cpus      = each.value.extraction_worker_cpus
    extraction_worker_replicas  = each.value.extraction_worker_replicas

    extraction_worker_enables_sharepoint = each.value.extraction_worker_enables_sharepoint

    # Rendered to KEY=VALUE lines, base64'd like dispatcher_policies so no
    # value can break the template or the shell heredoc quoting.
    kai_agent_env_b64 = base64encode(join("\n", [
      for k, v in var.kai_agent_env : "${k}=${v}"
    ]))
  })

  service_account {
    email  = google_service_account.vm.email
    scopes = ["cloud-platform"]
  }

  # var.extra_labels first, module keys second: the module's four keys always
  # win. Log filters, cron selectors and the ops runbooks all key off them, so
  # a caller must not be able to re-label a VM out from under them.
  labels = merge(var.extra_labels, {
    app      = "agnes"
    customer = var.customer_name
    role     = each.value.role
    managed  = "terraform"
  })

  # Startup script changes do not modify running VMs (script only runs on boot).
  # To propagate module changes, use:
  #   terraform apply -replace='module.agnes.google_compute_instance.vm["agnes-prod"]'
  lifecycle {
    ignore_changes       = [metadata_startup_script]
    replace_triggered_by = [terraform_data.artifacts_store_backend[each.key]]

    # Enabling the dispatcher without its module-wide config would boot a VM
    # whose startup script fails loudly halfway (missing secret name renders
    # an empty --secret= arg). Catch it at plan time instead.
    precondition {
      condition = !each.value.dispatcher_enabled || (
        var.dispatcher_image != "" &&
        var.dispatcher_policies != "" &&
        var.dispatcher_key_secret != "" &&
        var.dispatcher_vertex_sa_secret != ""
      )
      error_message = "dispatcher_enabled=true on instance ${each.value.name} requires dispatcher_image, dispatcher_policies, dispatcher_key_secret and dispatcher_vertex_sa_secret to be set on the module."
    }

    # Monitoring that cannot authenticate is worse than none: the agent
    # installs, starts, fails every flush and the caller sees an absent host
    # rather than an error. Catch the missing secret name at plan time.
    precondition {
      condition     = !var.enable_datadog || var.datadog_api_key_secret != ""
      error_message = "enable_datadog = true requires datadog_api_key_secret (the Secret Manager secret NAME holding the agent's API key)."
    }
    precondition {
      condition     = !each.value.otel_collector_enabled || (var.otel_collector.endpoint != "" && var.otel_collector.token_secret != "")
      error_message = "otel_collector_enabled = true requires otel_collector.endpoint and otel_collector.token_secret."
    }

    # Asking for a destination whose collector was never provisioned is the
    # silent-failure shape again: the VM boots, the agent reports healthy, and
    # nothing ships. Terraform's variable validation cannot see a second
    # variable, so the cross-check lives here with the module's others.
    precondition {
      condition     = local.container_logs_destination != "datadog" || var.enable_datadog
      error_message = "container_logs_destination = \"datadog\" requires enable_datadog = true — the log collector is the host agent that variable installs, not a separate component."
    }

    precondition {
      condition     = local.container_logs_destination != "cloud_logging" || var.enable_gcp_logging
      error_message = "container_logs_destination = \"cloud_logging\" requires enable_gcp_logging = true — that variable is what grants the VM service account roles/logging.logWriter and installs the Ops Agent."
    }

    # Same plan-time catch for the kai-agent engine: an enabled VM without
    # the module-wide config would fail loudly halfway through boot — and an
    # enabled VM whose kai_agent_env is missing the keys the engine's own
    # env validation requires (HOST_AGENT_IDENTITY always; the
    # ANTHROPIC_UPSTREAM_* pair when CLOUD_LLM_PROVIDER=anthropic) would
    # plan and apply cleanly and then crash-loop at runtime — the same
    # silent-fallback class the dispatcher's policies check exists to catch.
    precondition {
      condition = !each.value.kai_agent_enabled || (
        (each.value.kai_agent_image != "" || var.kai_agent_image != "") &&
        var.kai_agent_jwt_secret != "" &&
        contains(keys(var.kai_agent_env), "HOST_AGENT_IDENTITY") &&
        contains(keys(var.kai_agent_env), "CLOUD_LLM_PROVIDER") &&
        (lookup(var.kai_agent_env, "CLOUD_LLM_PROVIDER", "") != "anthropic" || (
          contains(keys(var.kai_agent_env), "ANTHROPIC_UPSTREAM_URL") &&
          contains(keys(var.kai_agent_env), "ANTHROPIC_UPSTREAM_API_KEY")
        ))
      )
      error_message = "kai_agent_enabled=true on instance ${each.value.name} requires an engine image (the instance's own kai_agent_image or the module's), plus kai_agent_jwt_secret on the module, plus kai_agent_env carrying HOST_AGENT_IDENTITY and CLOUD_LLM_PROVIDER (and the ANTHROPIC_UPSTREAM_URL/ANTHROPIC_UPSTREAM_API_KEY pair when the provider is anthropic) — the engine's env validation refuses to boot without them."
    }

    # The docker sandbox backend has two halves that only work together: the
    # engine env that selects it and the sidecar that serves it. Both are
    # rendered by the startup script off these values, so catch a VM that
    # selects the backend with nothing to run (no engine, or no image) at
    # plan time rather than as a 503 on the first chat.
    precondition {
      condition     = contains(["e2b", "docker"], each.value.kai_sandbox_backend)
      error_message = "kai_sandbox_backend on instance ${each.value.name} must be \"e2b\" or \"docker\"."
    }

    precondition {
      condition = !coalesce(each.value.kai_sandbox_gateway_enabled, each.value.kai_sandbox_backend == "docker") || (
        each.value.kai_agent_enabled && var.kai_sandbox_image != ""
      )
      error_message = "the kai sandbox gateway on instance ${each.value.name} (kai_sandbox_backend = \"docker\", or kai_sandbox_gateway_enabled = true) requires kai_agent_enabled = true on the same VM and kai_sandbox_image on the module — the sidecar gateway would have no image to run and the engine nothing to point at."
    }

    precondition {
      condition     = !(each.value.kai_sandbox_backend == "docker" && each.value.kai_sandbox_gateway_enabled == false)
      error_message = "kai_sandbox_backend = \"docker\" on instance ${each.value.name} cannot be combined with kai_sandbox_gateway_enabled = false — new chats would be sent to a gateway this VM does not run."
    }

    # A pool nothing reads is a memory ceiling an operator believes they set.
    precondition {
      condition = each.value.kai_sandbox_warm_pool == 0 || coalesce(
        each.value.kai_sandbox_gateway_enabled, each.value.kai_sandbox_backend == "docker"
      )
      error_message = "kai_sandbox_warm_pool on instance ${each.value.name} needs the local sandbox gateway (kai_sandbox_backend = \"docker\", or kai_sandbox_gateway_enabled = true) — without it nothing reads the setting and no spare is ever started."
    }

    # 64 is the gateway's own ceiling (`_env_float(..., maximum=64)`), and it
    # falls back to the DEFAULT when a value is out of range — so 100 would not
    # clamp to 64, it would silently turn the pool off. Refuse it here, where
    # the operator can still see why.
    precondition {
      condition     = each.value.kai_sandbox_warm_pool >= 0 && each.value.kai_sandbox_warm_pool <= 64 && floor(each.value.kai_sandbox_warm_pool) == each.value.kai_sandbox_warm_pool
      error_message = "kai_sandbox_warm_pool on instance ${each.value.name} must be a whole number of containers between zero and 64 — the gateway reads anything outside that range as 0 and runs no pool at all."
    }

    # Two secrets may not target one env var on the same VM. The plain and
    # multiline maps write into one .env namespace, and the fetch block names
    # its shell variables after the destination — so the later fetch wins and
    # both emitted lines carry it, ordered by the secret names rather than by
    # any stated precedence. Refused rather than resolved: neither has a
    # defensible winner.
    precondition {
      condition = length(concat(
        values(local.merged_runtime_secret_env[each.value.name]),
        values(var.runtime_secret_env_multiline),
        )) == length(distinct(concat(
          values(local.merged_runtime_secret_env[each.value.name]),
          values(var.runtime_secret_env_multiline),
      )))
      error_message = "Two secrets target the same env var on instance ${each.value.name}. runtime_secret_env (module-wide + per-VM) and runtime_secret_env_multiline share one .env namespace, so every destination across all three must be distinct."
    }

    precondition {
      condition     = length(local.runtime_env_quoted_helper_collisions[each.value.name]) == 0
      error_message = "On instance ${each.value.name}, the env var name(s) ${join(", ", local.runtime_env_quoted_helper_collisions[each.value.name])} also have a sibling destination named with a _QUOTED suffix. The startup script keeps each single-line value's escaped copy in a shell variable named <ENV_VAR>_QUOTED, so the two secrets would share one variable and the .env line could receive the other secret's raw value. Rename one of the destinations in runtime_secret_env or runtime_secret_env_multiline."
    }

    precondition {
      condition     = length(local.runtime_env_invalid_destinations[each.value.name]) == 0
      error_message = "On instance ${each.value.name}, runtime_secret_env / runtime_secret_env_multiline destination(s) ${join(", ", local.runtime_env_invalid_destinations[each.value.name])} are not valid shell identifiers. The startup script assigns each destination as a shell variable before writing /opt/agnes/.env, so every destination must match ^[A-Za-z_][A-Za-z0-9_]*$ (letters, digits and underscores, not starting with a digit)."
    }

    precondition {
      condition     = length(local.runtime_env_module_owned_secrets[each.value.name]) == 0
      error_message = "On instance ${each.value.name}, runtime_secret_env / runtime_secret_env_multiline name secret(s) the module itself creates and grants: ${join(", ", local.runtime_env_module_owned_secrets[each.value.name])}. The module already writes those values to /opt/agnes/.env, and mapping one again declares its secretAccessor binding twice, which fails the apply with \"already exists\". Remove the entry from the runtime map."
    }
  }

  # Ensure VM SA has read access to required secrets BEFORE the VM boots — otherwise
  # the startup script's `gcloud secrets versions access` can 403 due to IAM lag.
  depends_on = [
    google_secret_manager_secret_iam_member.vm_jwt,
    google_secret_manager_secret_iam_member.vm_session,
    google_secret_manager_secret_iam_member.vm_runtime,
    google_secret_manager_secret_iam_member.vm_runtime_env,
    google_secret_manager_secret_iam_member.vm_runtime_env_per_vm,
    google_secret_manager_secret_iam_member.vm_runtime_env_multiline,
    google_secret_manager_secret_iam_member.vm_oauth,
    google_secret_manager_secret_iam_member.vm_dispatcher,
    google_secret_manager_secret_iam_member.vm_kai_agent,
    google_secret_manager_secret_iam_member.vm_datadog,
    google_secret_manager_secret_iam_member.vm_otel_collector,
    google_secret_manager_secret_version.jwt,
    google_secret_manager_secret_version.session,
    google_secret_manager_secret_version.artifacts_access_key,
    google_secret_manager_secret_version.artifacts_secret_key,
    google_storage_bucket_iam_member.vm_artifacts_bucket,
  ]
}

# --- Monitoring: uptime check on each VM's /api/health endpoint ---

resource "google_monitoring_uptime_check_config" "health" {
  for_each = var.enable_monitoring ? { for inst in local.all_instances : inst.name => inst } : {}

  project      = var.gcp_project_id
  display_name = "agnes-${var.customer_name}-${each.value.name}-health"
  timeout      = "10s"
  period       = "60s"

  http_check {
    path         = "/api/health"
    port         = "8000"
    use_ssl      = false
    validate_ssl = false
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.gcp_project_id
      host       = google_compute_address.ip[each.key].address
    }
  }
}

# --- Monitoring: alert when health fails for > 5 min ---

resource "google_monitoring_alert_policy" "health_failure" {
  for_each = var.enable_monitoring ? { for inst in local.all_instances : inst.name => inst } : {}

  project      = var.gcp_project_id
  display_name = "agnes-${var.customer_name}-${each.value.name}-health-failure"
  combiner     = "OR"

  conditions {
    display_name = "Uptime check failed > 5 min"
    condition_threshold {
      filter   = "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\" AND metric.labels.check_id=\"${google_monitoring_uptime_check_config.health[each.key].uptime_check_id}\" AND resource.type=\"uptime_url\""
      duration = "300s"
      # ALIGN_FRACTION_TRUE yields fraction of checks that returned true.
      # If the fraction stays < 1 (i.e. any probe failed) for 5 min → alert.
      comparison      = "COMPARISON_LT"
      threshold_value = 1

      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_FRACTION_TRUE"
      }

      trigger {
        count = 1
      }
    }
  }

  notification_channels = var.notification_channel_ids
  enabled               = true
}
