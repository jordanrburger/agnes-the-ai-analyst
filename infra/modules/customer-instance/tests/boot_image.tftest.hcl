mock_provider "google" {}
mock_provider "random" {}

variables {
  gcp_project_id   = "example-project"
  customer_name    = "example"
  seed_admin_email = "admin@example.com"
  prod_instance = {
    name = "agnes-prod"
  }
}

run "unset_boot_image_keeps_the_family" {
  command = plan

  assert {
    condition     = google_compute_instance.vm["agnes-prod"].boot_disk[0].initialize_params[0].image == "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
    error_message = "an unset boot_image must keep the Ubuntu 24.04 LTS family"
  }
}

run "an_exact_image_is_used_as_given" {
  command = plan

  variables {
    boot_image = "ubuntu-os-cloud/ubuntu-2404-noble-amd64-v20260918"
  }

  assert {
    condition     = google_compute_instance.vm["agnes-prod"].boot_disk[0].initialize_params[0].image == "ubuntu-os-cloud/ubuntu-2404-noble-amd64-v20260918"
    error_message = "boot_image must reach the boot disk unchanged"
  }
}

run "a_thirty_character_project_is_accepted" {
  command = plan

  variables {
    boot_image = "example-project-99999999999999/ubuntu-2404-noble-amd64-v20260918"
  }

  assert {
    condition     = google_compute_instance.vm["agnes-prod"].boot_disk[0].initialize_params[0].image == "example-project-99999999999999/ubuntu-2404-noble-amd64-v20260918"
    error_message = "a 30-character project must be accepted — GCP allows up to 30"
  }
}

run "a_reference_without_a_project_is_refused" {
  command = plan

  variables {
    boot_image = "ubuntu-2404-noble-amd64-v20260918"
  }

  expect_failures = [var.boot_image]
}

run "a_project_longer_than_gcp_allows_is_refused" {
  command = plan

  variables {
    boot_image = "example-project-999999999999999/ubuntu-2404-noble-amd64-v20260918"
  }

  expect_failures = [var.boot_image]
}

run "a_url_is_refused" {
  command = plan

  variables {
    boot_image = "https://www.googleapis.com/compute/v1/projects/ubuntu-os-cloud/global/images/ubuntu-2404-noble-amd64-v20260918"
  }

  expect_failures = [var.boot_image]
}
