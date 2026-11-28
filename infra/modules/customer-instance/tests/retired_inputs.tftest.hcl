# A root written before the module dropped `prod_instance.experience`,
# `dev_instances[].experience` and `theme_colors.font_url` still passes them.
# Terraform discards attributes absent from an object type during conversion,
# so such a caller must keep planning, and the first-boot instance.yaml seed
# must carry neither key (the app ignores both).

mock_provider "google" {}
mock_provider "random" {}

variables {
  gcp_project_id   = "example-project"
  customer_name    = "example"
  seed_admin_email = "admin@example.com"
}

run "retired_fields_in_caller_objects_plan_and_seed_nothing" {
  command = plan

  variables {
    prod_instance = {
      name       = "agnes-prod"
      theme      = "paper"
      experience = "redesign"
      theme_colors = {
        primary  = "#0073D1"
        font_url = "https://fonts.example.com/inter.css"
      }
    }
    dev_instances = [{
      name       = "agnes-dev"
      experience = "classic"
      theme_colors = {
        font_url = "https://fonts.example.com/inter.css"
      }
    }]
  }

  # Non-vacuous: the fields that still exist keep flowing into the seed.
  assert {
    condition     = local.instance_brand_scalars["agnes-prod"]["theme"] == "paper"
    error_message = "prod_instance.theme no longer reaches the first-boot seed"
  }

  assert {
    condition     = local.instance_theme_colors["agnes-prod"]["primary"] == "#0073D1"
    error_message = "theme_colors.primary no longer reaches the first-boot seed"
  }

  assert {
    condition     = !contains(keys(local.instance_brand_scalars["agnes-prod"]), "experience")
    error_message = "a leftover prod_instance.experience reached the first-boot seed"
  }

  assert {
    condition     = !contains(keys(local.instance_theme_colors["agnes-prod"]), "font_url")
    error_message = "a leftover theme_colors.font_url reached the first-boot seed"
  }

  assert {
    condition = alltrue([
      for name in ["agnes-prod", "agnes-dev"] :
      !strcontains(base64decode(local.instance_branding_b64[name]), "experience")
      && !strcontains(base64decode(local.instance_branding_b64[name]), "font_url")
    ])
    error_message = "the rendered first-boot seed still carries experience or font_url"
  }
}

run "retired_otlp_fields_in_caller_objects_plan_and_reach_nothing" {
  command = plan

  variables {
    prod_instance = {
      name                 = "agnes-prod"
      deployment_env       = "agnes-prod-label"
      otlp_endpoint        = "https://collector.example.com/base"
      otlp_headers_secret  = "example-otlp-headers"
      otlp_capture_content = true
    }
    dev_instances = [{
      name                 = "agnes-dev"
      otlp_endpoint        = "https://collector.example.com/base"
      otlp_headers_secret  = "example-otlp-headers"
      otlp_capture_content = true
    }]
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_DEPLOYMENT_ENV=agnes-prod-label")
    error_message = "deployment_env no longer reaches the app .env"
  }

  assert {
    condition = alltrue([
      for name in ["agnes-prod", "agnes-dev"] :
      !strcontains(google_compute_instance.vm[name].metadata_startup_script, "OTEL_EXPORTER_OTLP")
      && !strcontains(google_compute_instance.vm[name].metadata_startup_script, "AGNES_OTEL_CAPTURE_CONTENT")
      && !strcontains(google_compute_instance.vm[name].metadata_startup_script, "example-otlp-headers")
    ])
    error_message = "a retired otlp_* field still reaches a startup script"
  }
}

run "retired_kai_engine_inputs_plan_and_reach_nothing" {
  command = plan

  variables {
    prod_instance = {
      name                          = "agnes-prod"
      chat_provider                 = "docker"
      kai_agent_enabled             = true
      kai_sandbox_backend           = "docker"
      kai_sandbox_gateway_enabled   = true
      kai_sandbox_warm_pool         = 2
      kai_agent_image               = "example.registry/kai-agent:2"
      kai_agent_mem_limit           = "4g"
      kai_agent_broker_mcp_enabled  = true
      kai_agent_broker_otlp_enabled = true
      kai_agent_e2b_key_secret      = "old"
    }
    dev_instances = [{
      name              = "agnes-dev"
      kai_agent_enabled = true
    }]
    kai_agent_image         = "example.registry/kai-agent:1"
    kai_agent_jwt_secret    = "example-kai-jwt"
    kai_sandbox_image       = "example.registry/kai-sandbox:1"
    kai_agent_model         = "example-model"
    kai_agent_utility_model = "example-utility-model"
    kai_agent_env = {
      HOST_AGENT_IDENTITY = "agnes"
      CLOUD_LLM_PROVIDER  = "vertex"
    }
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_CHAT_PROVIDER=docker")
    error_message = "chat_provider no longer reaches the app .env"
  }

  assert {
    condition = alltrue([
      for name in ["agnes-prod", "agnes-dev"] :
      !strcontains(google_compute_instance.vm[name].metadata_startup_script, "docker-compose.kai-agent.yml")
      && !strcontains(google_compute_instance.vm[name].metadata_startup_script, "KAI_")
      && !strcontains(google_compute_instance.vm[name].metadata_startup_script, "example-kai-jwt")
      && !strcontains(google_compute_instance.vm[name].metadata_startup_script, "example.registry/kai")
    ])
    error_message = "a retired Kai engine input still reaches a startup script"
  }

  assert {
    condition     = keys(google_secret_manager_secret_iam_member.vm_kai_agent) == ["example-kai-jwt"]
    error_message = "the VM service account lost read access to the Kai JWT secret that a VM created by an earlier release reads at boot"
  }
}

run "retired_kai_agent_chat_provider_fails_the_plan" {
  command = plan

  variables {
    prod_instance = {
      name          = "agnes-prod"
      chat_provider = "kai-agent"
    }
  }

  expect_failures = [var.prod_instance]
}
