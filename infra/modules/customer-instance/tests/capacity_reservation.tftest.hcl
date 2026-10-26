mock_provider "google" {}
mock_provider "random" {}

variables {
  gcp_project_id   = "example-project"
  customer_name    = "example"
  seed_admin_email = "admin@example.com"
  prod_instance = {
    name                 = "agnes-prod"
    machine_type         = "n2d-standard-32"
    capacity_reservation = true
  }
  dev_instances = [{
    name = "agnes-dev"
  }]
}

run "an_opted_in_vm_consumes_its_own_reservation" {
  command = plan

  assert {
    condition     = google_compute_reservation.vm["agnes-prod-n2d-standard-32"].specific_reservation[0].instance_properties[0].machine_type == "n2d-standard-32"
    error_message = "the reservation must hold the VM's machine type"
  }

  assert {
    condition     = google_compute_reservation.vm["agnes-prod-n2d-standard-32"].specific_reservation_required
    error_message = "only VMs naming the reservation may consume it"
  }

  assert {
    condition     = google_compute_instance.vm["agnes-prod"].reservation_affinity[0].specific_reservation[0].values[0] == "agnes-prod-n2d-standard-32"
    error_message = "the VM must target its own reservation"
  }

  assert {
    condition     = length(google_compute_instance.vm["agnes-dev"].reservation_affinity) == 0 && length(google_compute_reservation.vm) == 1
    error_message = "a VM that did not opt in gets no reservation and no affinity"
  }
}

run "a_machine_type_path_reserves_its_last_segment" {
  command = plan

  variables {
    prod_instance = {
      name                 = "agnes-prod"
      machine_type         = "zones/europe-west1-b/machineTypes/n2d-standard-32"
      capacity_reservation = true
    }
  }

  assert {
    condition     = google_compute_reservation.vm["agnes-prod-n2d-standard-32"].specific_reservation[0].instance_properties[0].machine_type == "n2d-standard-32"
    error_message = "a machine type given as a path must reserve its last segment"
  }
}

run "a_reservation_name_longer_than_gce_allows_is_refused" {
  command = plan

  variables {
    prod_instance = {
      name                 = "agnes-prod-with-a-very-long-name-for-one-vm-abcdef"
      machine_type         = "n2d-standard-32"
      capacity_reservation = true
    }
  }

  expect_failures = [google_compute_reservation.vm]
}
