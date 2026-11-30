mock_provider "google" {}
mock_provider "random" {}

variables {
  gcp_project_id   = "example-project"
  customer_name    = "example"
  seed_admin_email = "admin@example.com"
  prod_instance = {
    name = "agnes-prod"
  }
  dev_instances = [{
    name              = "agnes-dev"
    computers_disk_gb = 100
  }]
}

run "only_an_instance_that_asks_gets_a_computers_disk" {
  command = plan

  assert {
    condition     = google_compute_disk.computers["agnes-dev"].size == 100 && length(google_compute_disk.computers) == 1
    error_message = "the computers disk must exist only for the instance that sets computers_disk_gb"
  }

  assert {
    condition     = length([for d in google_compute_instance.vm["agnes-dev"].attached_disk : d if d.device_name == "agnes-computers"]) == 1
    error_message = "the computers disk must be attached under the agnes-computers device name"
  }

  assert {
    condition     = length(google_compute_instance.vm["agnes-prod"].attached_disk) == 1
    error_message = "an instance without computers_disk_gb keeps only its data disk"
  }
}
