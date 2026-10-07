mock_provider "google" {}
mock_provider "random" {}

variables {
  gcp_project_id          = "example-project"
  customer_name           = "example"
  seed_admin_email        = "admin@example.com"
  artifacts_enabled       = true
  artifacts_store_backend = "gcs"
  artifacts_host          = "hub.agnes.example.com"
  prod_instance = {
    name   = "agnes-prod"
    domain = "agnes.example.com"
  }
  dev_instances = [
    {
      name = "agnes-other"
    },
  ]
}

run "gcs_backend_writes_no_key_and_sets_the_backend" {
  command = apply

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY")
    error_message = "the gcs backend must write no HMAC key and no key indirection into .env"
  }

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_ARTIFACTS_OBJECT_STORE_ENDPOINT_URL=")
    error_message = "the gcs backend ignores the S3 endpoint, so it must not be written"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "\"$INSTANCE_YAML\" \"gcs\" <<'PY'")
    error_message = "the gcs backend must be written into instance.yaml"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_ARTIFACTS_OBJECT_STORE_BUCKET=${google_storage_bucket.artifacts[0].name}\n")
    error_message = "the gcs backend still needs the bucket in .env"
  }

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-other"].metadata_startup_script, "artifacts.object_store.backend")
    error_message = "a VM that serves no Artifacts must not touch the backend"
  }
}
