# The Artifacts bucket name for the longest customer_name the module accepts.
# A file of its own: every file gets fresh state, and the bucket ignores name
# changes after creation, so a run after another file's apply would read the
# earlier name.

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
  customer_name     = "abcdefghijklmnopqrstu"
  seed_admin_email  = "admin@example.com"
  artifacts_enabled = true
  artifacts_host    = "hub.agnes.example.com"
  prod_instance = {
    name   = "agnes-prod"
    domain = "agnes.example.com"
  }
}

run "bucket_name_fits_the_limit_for_the_longest_customer_name" {
  command = apply

  assert {
    condition     = google_storage_bucket.artifacts[0].name == "agnes-abcdefghijklmnopqrstu-artifacts-0a1b2c3d"
    error_message = "the bucket name must carry the full customer_name and the random suffix"
  }

  assert {
    condition     = length(google_storage_bucket.artifacts[0].name) <= 63
    error_message = "a bucket name is at most 63 characters"
  }
}
