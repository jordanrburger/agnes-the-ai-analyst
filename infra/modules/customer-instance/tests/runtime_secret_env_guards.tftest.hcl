mock_provider "google" {}
mock_provider "random" {}

variables {
  gcp_project_id   = "example-project"
  customer_name    = "example"
  seed_admin_email = "admin@example.com"
  prod_instance = {
    name = "agnes-prod"
  }
  dev_instances = [
    {
      name = "agnes-dev"
    },
  ]
}

run "a_valid_configuration_plans_and_renders_every_destination" {
  command = plan

  variables {
    runtime_secret_env = {
      "anthropic-api-key"              = "ANTHROPIC_API_KEY"
      "token-a"                        = "TOKEN"
      "token-b"                        = "TOKEN_OTHER"
      "agnes-example-jwt-secret-extra" = "_LEADING_UNDERSCORE9"
    }
    runtime_secret_env_multiline = {
      "pem-secret" = "SHAREPOINT_CERT_PRIVATE_KEY"
    }
    dev_instances = [
      {
        name               = "agnes-dev"
        runtime_secret_env = { "dev-only-secret" = "DEV_ONLY_TOKEN" }
      },
    ]
  }

  assert {
    condition = alltrue([
      for vm in ["agnes-prod", "agnes-dev"] :
      strcontains(google_compute_instance.vm[vm].metadata_startup_script, "TOKEN_OTHER=")
    ])
    error_message = "a destination that merely starts with another destination's name must be accepted on every VM"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "DEV_ONLY_TOKEN=")
    error_message = "a valid per-VM destination must reach the VM that declares it"
  }

  assert {
    condition = alltrue([
      for vm in ["agnes-prod", "agnes-dev"] :
      length(local.runtime_env_quoted_helper_collisions[vm]) == 0
      && length(local.runtime_env_invalid_destinations[vm]) == 0
      && length(local.runtime_env_module_owned_secrets[vm]) == 0
    ])
    error_message = "a valid configuration must report no offending destination or secret on any VM"
  }
}

run "a_destination_named_after_another_quoted_helper_is_refused" {
  command = plan

  variables {
    runtime_secret_env = {
      "a-secret" = "TOKEN"
      "b-secret" = "TOKEN_QUOTED"
    }
  }

  expect_failures = [google_compute_instance.vm]
}

run "the_quoted_helper_collision_is_named_in_the_offender_list" {
  command = plan

  variables {
    runtime_secret_env = {
      "a-secret" = "TOKEN"
      "b-secret" = "TOKEN_QUOTED"
    }
  }

  expect_failures = [google_compute_instance.vm]

  assert {
    condition     = join(",", local.runtime_env_quoted_helper_collisions["agnes-prod"]) == "TOKEN"
    error_message = "the collision list must name the destination whose helper is shadowed"
  }
}

run "two_multiline_destinations_create_no_quoted_helper_and_plan" {
  command = plan

  variables {
    runtime_secret_env_multiline = {
      "pem-a" = "TOKEN"
      "pem-b" = "TOKEN_QUOTED"
    }
  }

  assert {
    condition     = length(local.runtime_env_quoted_helper_collisions["agnes-prod"]) == 0
    error_message = "multiline destinations get no _QUOTED helper, so TOKEN beside TOKEN_QUOTED in the multiline map must plan"
  }
}

run "a_plain_quoted_named_destination_beside_a_multiline_base_name_plans" {
  command = plan

  variables {
    runtime_secret_env           = { "a-secret" = "TOKEN_QUOTED" }
    runtime_secret_env_multiline = { "pem-secret" = "TOKEN" }
  }

  assert {
    condition     = length(local.runtime_env_quoted_helper_collisions["agnes-prod"]) == 0
    error_message = "only a plain destination owns a _QUOTED helper; a multiline TOKEN beside a plain TOKEN_QUOTED does not collide"
  }
}

run "a_multiline_destination_named_after_a_plain_quoted_helper_is_refused" {
  command = plan

  variables {
    runtime_secret_env           = { "a-secret" = "TOKEN" }
    runtime_secret_env_multiline = { "pem-secret" = "TOKEN_QUOTED" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_per_vm_destination_named_after_a_module_wide_quoted_helper_is_refused" {
  command = plan

  variables {
    runtime_secret_env = { "a-secret" = "TOKEN" }
    dev_instances = [
      {
        name               = "agnes-dev"
        runtime_secret_env = { "b-secret" = "TOKEN_QUOTED" }
      },
    ]
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_destination_that_is_not_a_shell_identifier_is_refused" {
  command = plan

  variables {
    runtime_secret_env = { "a-secret" = "NOT-A-VALID-NAME" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_destination_starting_with_a_digit_is_refused" {
  command = plan

  variables {
    runtime_secret_env = { "a-secret" = "1TOKEN" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_destination_carrying_shell_syntax_is_refused" {
  command = plan

  variables {
    runtime_secret_env = { "a-secret" = "TOKEN=$(id)" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_multiline_destination_that_is_not_a_shell_identifier_is_refused" {
  command = plan

  variables {
    runtime_secret_env_multiline = { "pem-secret" = "BAD NAME" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_per_vm_destination_that_is_not_a_shell_identifier_is_refused" {
  command = plan

  variables {
    dev_instances = [
      {
        name               = "agnes-dev"
        runtime_secret_env = { "a-secret" = "BAD.NAME" }
      },
    ]
  }

  expect_failures = [google_compute_instance.vm]
}

run "the_module_jwt_secret_in_the_module_wide_map_is_refused" {
  command = plan

  variables {
    runtime_secret_env = { "agnes-example-jwt-secret" = "CUSTOM_JWT" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "the_module_session_secret_in_the_module_wide_map_is_refused" {
  command = plan

  variables {
    runtime_secret_env = { "agnes-example-session-secret" = "CUSTOM_SESSION" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "the_module_postgres_secret_in_the_multiline_map_is_refused" {
  command = plan

  variables {
    runtime_secret_env_multiline = { "agnes-example-postgres-password" = "CUSTOM_PG" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "the_module_postgres_secret_in_a_per_vm_map_is_refused" {
  command = plan

  variables {
    dev_instances = [
      {
        name               = "agnes-dev"
        runtime_secret_env = { "agnes-example-postgres-password" = "CUSTOM_PG" }
      },
    ]
  }

  expect_failures = [google_compute_instance.vm]

  assert {
    condition     = join(",", local.runtime_env_module_owned_secrets["agnes-dev"]) == "agnes-example-postgres-password"
    error_message = "the offender list must name the module-owned secret on the VM that maps it"
  }

  assert {
    condition     = length(local.runtime_env_module_owned_secrets["agnes-prod"]) == 0
    error_message = "a VM that does not map the module-owned secret must not be reported"
  }
}

run "the_module_artifacts_secret_in_a_per_vm_map_is_refused" {
  command = plan

  variables {
    artifacts_enabled = true
    artifacts_host    = "hub.agnes.example.com"
    prod_instance = {
      name   = "agnes-prod"
      domain = "agnes.example.com"
    }
    dev_instances = [
      {
        name               = "agnes-dev"
        runtime_secret_env = { "agnes-example-artifacts-access-key" = "CUSTOM_ACCESS" }
      },
    ]
  }

  expect_failures = [google_compute_instance.vm]
}

run "an_artifacts_secret_name_is_free_while_the_module_does_not_own_it" {
  command = plan

  variables {
    runtime_secret_env = { "agnes-example-artifacts-access-key" = "CUSTOM_ACCESS" }
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "CUSTOM_ACCESS=")
    error_message = "with Artifacts off the module owns no artifacts secret, so the name is an ordinary runtime secret"
  }
}
