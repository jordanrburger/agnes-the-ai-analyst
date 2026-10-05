mock_provider "google" {}
mock_provider "random" {}

variables {
  gcp_project_id           = "example-project"
  customer_name            = "example"
  seed_admin_email         = "admin@example.com"
  kai_agent_image          = "example.registry/kai-agent:1"
  kai_agent_jwt_secret     = "example-kai-jwt"
  kai_agent_e2b_key_secret = "example-kai-e2b"
  kai_agent_env = {
    HOST_AGENT_IDENTITY = "example"
    CLOUD_LLM_PROVIDER  = "vertex"
  }
  prod_instance = {
    name              = "agnes-prod"
    kai_agent_enabled = true
  }
  dev_instances = [
    {
      name                     = "agnes-dev"
      kai_agent_enabled        = true
      kai_agent_e2b_key_secret = "example-dev-kai-e2b"
    },
    {
      name              = "agnes-other"
      kai_agent_enabled = true
    },
  ]
}

run "per_vm_key_reaches_only_that_vm" {
  command = plan

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "--secret=example-dev-kai-e2b)")
    error_message = "the VM that names its own E2B key secret must fetch that secret at boot"
  }

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-dev"].metadata_startup_script, "--secret=example-kai-e2b)")
    error_message = "the VM with its own E2B key must not also fetch the module-wide one"
  }

  assert {
    condition = alltrue([
      for vm in ["agnes-prod", "agnes-other"] :
      strcontains(google_compute_instance.vm[vm].metadata_startup_script, "--secret=example-kai-e2b)") &&
      !strcontains(google_compute_instance.vm[vm].metadata_startup_script, "example-dev-kai-e2b")
    ])
    error_message = "a VM without its own E2B key must keep the module-wide one and never see another VM's"
  }
}

run "per_vm_key_is_granted_alongside_the_module_key" {
  command = plan

  assert {
    condition     = local.kai_agent_secrets == toset(["example-kai-jwt", "example-kai-e2b", "example-dev-kai-e2b"])
    error_message = "the VM service account must be able to read both the module-wide and the per-VM E2B key secret"
  }
}

run "per_vm_key_alone_satisfies_the_precondition" {
  command = plan

  variables {
    kai_agent_e2b_key_secret = ""
    prod_instance = {
      name                     = "agnes-prod"
      kai_agent_enabled        = true
      kai_agent_e2b_key_secret = "example-prod-kai-e2b"
    }
    dev_instances = [
      {
        name                     = "agnes-dev"
        kai_agent_enabled        = true
        kai_agent_e2b_key_secret = "example-dev-kai-e2b"
      },
    ]
  }

  assert {
    condition     = local.kai_agent_secrets == toset(["example-kai-jwt", "example-prod-kai-e2b", "example-dev-kai-e2b"])
    error_message = "per-VM keys must be granted without a module-wide key"
  }
}

run "an_engine_vm_without_any_e2b_key_is_refused" {
  command = plan

  variables {
    kai_agent_e2b_key_secret = ""
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_disabled_engine_vm_key_is_not_granted" {
  command = plan

  variables {
    dev_instances = [
      {
        name                     = "agnes-dev"
        kai_agent_e2b_key_secret = "example-dev-kai-e2b"
      },
    ]
  }

  assert {
    condition     = !contains(local.kai_agent_secrets, "example-dev-kai-e2b")
    error_message = "a per-VM E2B key on a VM without the engine must not be granted"
  }
}

run "a_module_key_shared_with_the_dispatcher_is_granted_once" {
  command = plan

  variables {
    kai_agent_e2b_key_secret    = "example-shared-key"
    dispatcher_image            = "example.registry/dispatcher:1"
    dispatcher_policies         = "example"
    dispatcher_key_secret       = "example-shared-key"
    dispatcher_vertex_sa_secret = "example-dispatcher-sa"
    dev_instances = [
      {
        name               = "agnes-dev"
        kai_agent_enabled  = true
        dispatcher_enabled = true
      },
    ]
  }

  assert {
    condition     = contains(local.dispatcher_secrets, "example-shared-key") && !contains(local.kai_agent_secrets, "example-shared-key")
    error_message = "a secret the dispatcher already grants must not get a second identical binding from the engine"
  }
}

run "a_per_vm_key_shared_with_the_dispatcher_is_refused" {
  command = plan

  variables {
    dispatcher_image            = "example.registry/dispatcher:1"
    dispatcher_policies         = "example"
    dispatcher_key_secret       = "example-dev-kai-e2b"
    dispatcher_vertex_sa_secret = "example-dispatcher-sa"
    dev_instances = [
      {
        name                     = "agnes-dev"
        kai_agent_enabled        = true
        dispatcher_enabled       = true
        kai_agent_e2b_key_secret = "example-dev-kai-e2b"
      },
    ]
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_per_vm_key_shared_with_a_runtime_secret_is_refused" {
  command = plan

  variables {
    runtime_secret_env = { "example-dev-kai-e2b" = "SOME_APP_SECRET" }
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_per_vm_key_shared_with_another_vm_runtime_secret_is_refused" {
  command = plan

  variables {
    dev_instances = [
      {
        name                     = "agnes-dev"
        kai_agent_enabled        = true
        kai_agent_e2b_key_secret = "example-dev-kai-e2b"
      },
      {
        name               = "agnes-other"
        runtime_secret_env = { "example-dev-kai-e2b" = "SOME_APP_SECRET" }
      },
    ]
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_per_vm_key_shared_with_the_engine_jwt_is_refused" {
  command = plan

  variables {
    dev_instances = [
      {
        name                     = "agnes-dev"
        kai_agent_enabled        = true
        kai_agent_e2b_key_secret = "example-kai-jwt"
      },
    ]
  }

  expect_failures = [google_compute_instance.vm]
}

run "a_per_vm_key_shared_with_an_artifacts_hmac_secret_is_refused" {
  command = plan

  variables {
    artifacts_enabled = true
    artifacts_host    = "hub.agnes.example.com"
    prod_instance = {
      name              = "agnes-prod"
      domain            = "agnes.example.com"
      kai_agent_enabled = true
    }
    dev_instances = [
      {
        name                     = "agnes-dev"
        kai_agent_enabled        = true
        kai_agent_e2b_key_secret = "agnes-example-artifacts-access-key"
      },
    ]
  }

  expect_failures = [google_compute_instance.vm]
}
