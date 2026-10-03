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
}

run "running_on_s3" {
  command = apply

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "\"$INSTANCE_YAML\" \"s3\" <<'PY'")
    error_message = "the VM must start on the s3 backend"
  }

  assert {
    condition     = length(google_storage_hmac_key.artifacts) == 1
    error_message = "the s3 backend must hold an HMAC key"
  }
}

run "switching_to_gcs_replaces_the_vm" {
  command = apply

  variables {
    artifacts_store_backend = "gcs"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "\"$INSTANCE_YAML\" \"gcs\" <<'PY'")
    error_message = "the startup script is ignore_changes, so a VM still carrying the s3 script was not replaced"
  }

  assert {
    condition     = length(google_storage_hmac_key.artifacts) == 0 && length(google_secret_manager_secret.artifacts_access_key) == 0
    error_message = "the switch must delete the HMAC key and its secrets in the same apply"
  }
}
