# Artifacts wiring: which VM gets the reader host, and a per-VM object prefix.
#
# Module variables reach every VM of one call, so a module-wide
# `artifacts_host` written onto every VM would have prod and dev both claim
# one hostname. It applies to prod only; a dev VM names its own.
#
# mock_provider, so the runs need no credentials. A run that reads the
# startup script applies, because the bucket name in it is known only then;
# those runs come last, since the applied state carries into later runs.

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

run "a_derived_host_equal_to_another_vms_domain_is_refused" {
  command = plan

  variables {
    artifacts_host = ""
    dev_instances = [
      {
        name   = "agnes-dev"
        domain = "Artifacts.agnes.example.com."
      },
    ]
  }

  expect_failures = [google_storage_bucket.artifacts]
}

run "an_unset_host_derives_from_each_vms_domain" {
  command = plan

  variables {
    artifacts_host = ""
    dev_instances = [
      {
        name           = "agnes-dev"
        domain         = "dev.agnes.example.com"
        artifacts_host = "hub.dev.agnes.example.com"
      },
      {
        name   = "agnes-stage"
        domain = "stage.agnes.example.com"
      },
      {
        name = "agnes-other"
      },
    ]
  }

  assert {
    condition = output.artifacts_hosts == {
      "agnes-prod"  = "artifacts.agnes.example.com"
      "agnes-dev"   = "hub.dev.agnes.example.com"
      "agnes-stage" = "artifacts.stage.agnes.example.com"
      "agnes-other" = ""
    }
    error_message = "an explicit host must win, a VM with a domain must derive artifacts.<domain>, and a VM without one must stay off"
  }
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

run "s3_backend_mints_the_hmac_key_and_its_secrets" {
  command = plan

  assert {
    condition     = length(google_storage_hmac_key.artifacts) == 1 && length(google_secret_manager_secret.artifacts_access_key) == 1 && length(google_secret_manager_secret.artifacts_secret_key) == 1
    error_message = "the default s3 backend must keep minting the HMAC key and both secrets"
  }
}

run "gcs_backend_mints_no_key_and_no_secret" {
  command = plan

  variables {
    artifacts_store_backend = "gcs"
  }

  assert {
    condition     = length(google_storage_hmac_key.artifacts) == 0 && length(google_secret_manager_secret.artifacts_access_key) == 0 && length(google_secret_manager_secret.artifacts_secret_key) == 0
    error_message = "the gcs backend must create no HMAC key and no Secret Manager secret"
  }

  assert {
    condition     = length(google_storage_bucket.artifacts) == 1 && length(google_storage_bucket_iam_member.vm_artifacts_bucket) == 1
    error_message = "the gcs backend still needs the bucket and the VM's objectAdmin grant on it"
  }

  assert {
    condition     = length([for k in keys(google_secret_manager_secret_iam_member.vm_runtime_env) : k if strcontains(k, "artifacts")]) == 0
    error_message = "the gcs backend must grant the VM no artifacts secret"
  }
}

run "unknown_backend_is_refused" {
  command = plan

  variables {
    artifacts_store_backend = "azure"
  }

  expect_failures = [var.artifacts_store_backend]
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

run "disabled_without_keep_has_no_bucket" {
  command = plan

  variables {
    artifacts_enabled = false
    artifacts_host    = ""
  }

  assert {
    condition     = length(google_storage_bucket.artifacts) == 0
    error_message = "disabled Artifacts without artifacts_keep_bucket must plan no bucket"
  }
}

run "disabled_with_keep_retains_only_the_bucket" {
  command = plan

  variables {
    artifacts_enabled     = false
    artifacts_keep_bucket = true
    artifacts_host        = ""
  }

  assert {
    condition     = length(google_storage_bucket.artifacts) == 1
    error_message = "artifacts_keep_bucket must keep the bucket when Artifacts is disabled"
  }

  assert {
    condition     = length(google_storage_hmac_key.artifacts) == 0 && length(google_storage_bucket_iam_member.vm_artifacts_bucket) == 0
    error_message = "disabling Artifacts must still remove the HMAC key and the bucket grant"
  }
}

run "bucket_name_carries_a_random_suffix" {
  command = apply

  assert {
    condition     = google_storage_bucket.artifacts[0].name == "agnes-example-artifacts-${random_id.artifacts_bucket[0].hex}"
    error_message = "the bucket name must be agnes-<customer_name>-artifacts-<random hex>"
  }

  assert {
    condition     = random_id.artifacts_bucket[0].byte_length == 4
    error_message = "the suffix must stay 8 hex characters so the longest customer_name still fits the 63-character bucket-name limit"
  }

  assert {
    condition     = output.artifacts_bucket_name == google_storage_bucket.artifacts[0].name
    error_message = "the artifacts_bucket_name output must report the suffixed name"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_ARTIFACTS_OBJECT_STORE_BUCKET=${google_storage_bucket.artifacts[0].name}\n")
    error_message = "the VM's .env must carry the suffixed bucket name"
  }
}

run "s3_backend_writes_the_key_indirection_and_the_backend" {
  command = apply

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY_ENV=AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY\n")
    error_message = "the s3 backend must point the app at the HMAC pair"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "\"$INSTANCE_YAML\" \"s3\" <<'PY'")
    error_message = "the s3 backend must be written into instance.yaml"
  }
}

run "a_backend_switch_replaces_only_the_vms_that_serve_artifacts" {
  command = plan

  variables {
    artifacts_store_backend = "gcs"
  }

  assert {
    condition     = terraform_data.artifacts_store_backend["agnes-prod"].triggers_replace == "gcs" && terraform_data.artifacts_store_backend["agnes-dev"].triggers_replace == "gcs"
    error_message = "a VM that serves Artifacts must key its replacement on the backend"
  }

  assert {
    condition     = terraform_data.artifacts_store_backend["agnes-other"].triggers_replace == ""
    error_message = "a VM that serves no Artifacts must not be replaced when the backend changes"
  }
}
