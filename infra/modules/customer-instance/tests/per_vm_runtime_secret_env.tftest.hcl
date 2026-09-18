# Per-VM `runtime_secret_env`: a secret that lands on ONE instance's
# /opt/agnes/.env, not on every VM this module call builds.
#
# The module-wide map is a single input for the whole call, so a secret only
# one VM should hold could previously only be added by switching it on
# everywhere — prod included — under one shared value. These runs assert on
# the rendered startup script, which is the artifact that decides it.
#
# `command = plan` + mock_provider, so the runs need no credentials.

mock_provider "google" {}
mock_provider "random" {}

variables {
  gcp_project_id   = "example-project"
  customer_name    = "example"
  seed_admin_email = "admin@example.com"
  prod_instance = {
    name = "agnes-prod"
  }
  dev_instances = [
    {
      name               = "agnes-dev"
      runtime_secret_env = { "example-push-secret" = "AGNES_SUPPORT_PUSH_SECRET" }
    },
    {
      name = "agnes-other"
    },
  ]
}

run "per_vm_secret_reaches_only_that_vm" {
  command = plan

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "--secret=example-push-secret")
    error_message = "the VM that names the secret must fetch it at boot"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "AGNES_SUPPORT_PUSH_SECRET=")
    error_message = "the VM that names the secret must get the .env line"
  }

  # The whole point: the other dev VM and prod must be byte-unaffected. A
  # per-VM map that leaked would switch the receiver on for production as a
  # side effect, under a credential shared with a dev box.
  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-other"].metadata_startup_script, "AGNES_SUPPORT_PUSH_SECRET=")
    error_message = "a per-VM secret must not reach another dev VM in the same module call"
  }

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_SUPPORT_PUSH_SECRET=")
    error_message = "a per-VM secret must not reach prod"
  }
}

run "module_wide_map_still_reaches_every_vm" {
  command = plan

  variables {
    runtime_secret_env = { "anthropic-api-key" = "ANTHROPIC_API_KEY" }
  }

  # Merging must not shadow the fleet default on the VM that also has its own
  # map — that VM needs BOTH lines.
  assert {
    condition = alltrue([
      for vm in ["agnes-prod", "agnes-dev", "agnes-other"] :
      strcontains(google_compute_instance.vm[vm].metadata_startup_script, "ANTHROPIC_API_KEY=")
    ])
    error_message = "the module-wide map must still land on every VM, including one with its own per-VM map"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "AGNES_SUPPORT_PUSH_SECRET=")
    error_message = "the per-VM entry must survive the merge with the module-wide map"
  }
}

run "per_vm_entry_wins_a_key_collision" {
  command = plan

  variables {
    runtime_secret_env = { "example-push-secret" = "FLEET_WIDE_NAME" }
  }

  # Same secret NAME in both maps: the instance's own mapping is the
  # deliberate exception and decides the env var on that VM.
  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "AGNES_SUPPORT_PUSH_SECRET=")
    error_message = "the per-VM mapping must win on the VM that declares it"
  }

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "FLEET_WIDE_NAME=")
    error_message = "the module-wide mapping for the same secret must not also be written on that VM"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "FLEET_WIDE_NAME=")
    error_message = "a VM with no per-VM entry must keep the module-wide mapping"
  }

  # The IAM binding must be declared exactly once for a secret named in both
  # maps — two identical (project, secret, role, member) bindings fail the
  # apply with "already exists".
  assert {
    condition     = length(local.per_vm_runtime_secret_env_keys) == 0
    error_message = "a secret already granted through the module-wide map must not be granted a second time"
  }
}

run "per_vm_only_secret_is_granted_once" {
  command = plan

  assert {
    condition     = local.per_vm_runtime_secret_env_keys == toset(["example-push-secret"])
    error_message = "a secret named only in a per-VM map must get its own secretAccessor binding"
  }
}

# A secret a per-VM map shares with the OTLP headers or the multiline map is
# deduplicated AWAY from vm_runtime_env_per_vm, so the grant is owned by
# vm_otlp / vm_runtime_env_multiline instead. That is correct — a second
# binding would fail the apply — but it means the VM must depend on those two
# as well, or the plain fetch loop can run before the grant exists and persist
# an empty value.
run "a_secret_shared_with_otlp_is_granted_elsewhere_not_twice" {
  command = plan

  variables {
    dev_instances = [
      {
        name                = "agnes-dev"
        otlp_endpoint       = "https://collector.example.com"
        otlp_headers_secret = "example-push-secret"
        runtime_secret_env  = { "example-push-secret" = "AGNES_SUPPORT_PUSH_SECRET" }
      },
    ]
  }

  assert {
    condition     = length(local.per_vm_runtime_secret_env_keys) == 0
    error_message = "a secret the OTLP path already grants must not get a second binding"
  }

  assert {
    condition     = local.otlp_secrets == toset(["example-push-secret"])
    error_message = "the OTLP path must be the one that owns the grant here"
  }
}

run "two_secrets_targeting_one_env_var_are_refused" {
  command = plan

  variables {
    runtime_secret_env = {
      "one-secret" = "SHARED_DESTINATION"
      "two-secret" = "SHARED_DESTINATION"
    }
  }

  expect_failures = [google_compute_instance.vm]
}

# The accepted limit of this design: a per-VM entry overrides by SECRET NAME,
# not by destination. Pointing a dev-only secret at an env var the fleet map
# already writes is refused rather than resolved — the fetch block names its
# shell variables after the destination, so silently resolving it would pick a
# winner by the secret names' alphabetical order. Nothing needs it today;
# whoever does gets a plan error, not a wrong value.
run "a_per_vm_override_of_a_fleet_destination_is_refused" {
  command = plan

  variables {
    runtime_secret_env = { "fleet-secret" = "AGNES_SUPPORT_PUSH_SECRET" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "plain_and_multiline_may_not_share_a_destination" {
  command = plan

  variables {
    runtime_secret_env           = { "plain-secret" = "SHARED_DESTINATION" }
    runtime_secret_env_multiline = { "pem-secret" = "SHARED_DESTINATION" }
  }

  expect_failures = [google_compute_instance.vm]
}

