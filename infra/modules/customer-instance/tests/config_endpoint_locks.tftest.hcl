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

run "an_ipv6_collector_pin_plans_and_reaches_the_env_quoted" {
  command = plan

  variables {
    config_endpoint_locks = "observability.otlp.endpoint=http://[fd00::5]:4318"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_CONFIG_ENDPOINT_LOCKS=\"observability.otlp.endpoint=http://[fd00::5]:4318\"")
    error_message = "an IPv6 collector pin no longer reaches the app .env, double-quoted"
  }
}

run "a_shell_payload_in_a_pin_is_still_refused" {
  command = plan

  variables {
    config_endpoint_locks = "observability.otlp.endpoint=http://[fd00::5]:4318$(id)"
  }

  expect_failures = [var.config_endpoint_locks]
}
