# Artifacts wiring: which VM gets the reader host, and a per-VM object prefix.
#
# Module variables reach every VM of one call, so a module-wide
# `artifacts_host` written onto every VM would have prod and dev both claim
# one hostname. It applies to prod only; a dev VM names its own.
#
# `command = plan` + mock_provider, so the runs need no credentials.

mock_provider "google" {}
mock_provider "random" {}

variables {
  gcp_project_id    = "example-project"
  customer_name     = "example"
  seed_admin_email  = "admin@example.com"
  artifacts_enabled = true
  artifacts_host    = "hub.agnes.example.com"
  prod_instance = {
    name   = "agnes-prod"
    domain = "agnes.example.com"
  }
  dev_instances = [
    {
      name           = "agnes-dev"
      domain         = "dev.agnes.example.com"
      artifacts_host = "hub.dev.agnes.example.com"
    },
    {
      name = "agnes-other"
    },
  ]
}

run "reader_host_and_prefix_are_per_vm" {
  command = plan

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_ARTIFACTS_HOST=hub.agnes.example.com\n")
    error_message = "prod must get the module-wide artifacts_host"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_ARTIFACTS_OBJECT_STORE_PREFIX=agnes/artifacts/agnes-prod\n")
    error_message = "prod's object prefix must carry its VM name"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "AGNES_ARTIFACTS_HOST=hub.dev.agnes.example.com\n")
    error_message = "a dev VM with its own artifacts_host must get it"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "AGNES_ARTIFACTS_OBJECT_STORE_PREFIX=agnes/artifacts/agnes-dev\n")
    error_message = "the dev VM's object prefix must differ from prod's"
  }

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-other"].metadata_startup_script, "AGNES_ARTIFACTS_ENABLED=")
    error_message = "a dev VM without its own artifacts_host must not inherit prod's"
  }

  assert {
    condition     = output.artifacts_hosts["agnes-other"] == ""
    error_message = "the per-VM output must report Artifacts off on a VM with no host"
  }
}

run "shared_host_is_refused" {
  command = plan

  variables {
    dev_instances = [
      {
        name           = "agnes-dev"
        artifacts_host = "hub.agnes.example.com"
      },
    ]
  }

  expect_failures = [google_storage_bucket.artifacts]
}

run "host_equal_to_domain_is_refused" {
  command = plan

  variables {
    artifacts_host = "agnes.example.com"
  }

  expect_failures = [google_storage_bucket.artifacts]
}

run "disabled_writes_nothing" {
  command = plan

  variables {
    artifacts_enabled = false
  }

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_ARTIFACTS_HOST=")
    error_message = "artifacts_enabled = false must write no Artifacts env lines"
  }
}
