# Artifacts wiring: which VM gets the reader host, and a per-VM object prefix.
#
# Module variables reach every VM of one call, so a module-wide
# `artifacts_host` written onto every VM would have prod and dev both claim
# one hostname. It applies to prod only; a dev VM names its own.
#
# mock_provider, so the runs need no credentials. The runs that read the
# bucket name apply: its random suffix is known only after apply. Plan-only
# runs come first, because an applied VM keeps its startup script.

mock_provider "google" {}
mock_provider "random" {}

override_resource {
  target = random_id.artifacts_bucket
  values = {
    hex = "0a1b2c3d"
  }
}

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

run "reader_host_and_prefix_are_per_vm" {
  command = apply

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

run "bucket_name_carries_a_random_suffix" {
  command = apply

  assert {
    condition     = google_storage_bucket.artifacts[0].name == "agnes-example-artifacts-0a1b2c3d"
    error_message = "the bucket name must end in the random suffix, so a name held elsewhere in the global namespace cannot block the apply"
  }
}

run "bucket_name_fits_the_limit_for_the_longest_customer_name" {
  command = apply

  variables {
    customer_name = "abcdefghijklmnopqrstu"
  }

  assert {
    condition     = length(google_storage_bucket.artifacts[0].name) <= 63
    error_message = "a bucket name is at most 63 characters"
  }
}
