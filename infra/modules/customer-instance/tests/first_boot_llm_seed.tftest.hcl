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

run "an_instance_without_the_seed_inputs_seeds_nothing" {
  command = plan

  assert {
    condition     = length(setintersection(keys(local.instance_branding_map["agnes-prod"]), ["instance", "ai", "chat"])) == 0
    error_message = "an instance that sets neither instance_slug nor llm_vertex must add no instance, ai or chat section to the seed"
  }
}

run "the_seed_matches_what_llm_provisioning_writes" {
  command = plan

  variables {
    prod_instance = {
      name          = "agnes-prod"
      chat_provider = "docker"
      instance_slug = "alpha"
      llm_vertex = {
        project_id       = "shared-vertex"
        region           = "eu"
        model            = "claude-opus-5-5"
        background_model = "claude-haiku-5-5"
        chat_enabled     = true
      }
    }
  }

  assert {
    condition = { for k, v in yamldecode(base64decode(local.instance_branding_b64["agnes-prod"])) : k => v if contains(["instance", "ai", "chat"], k) } == {
      instance = { slug = "alpha" }
      ai = {
        provider = "vertex"
        model    = "claude-opus-5-5"
        vertex   = { project_id = "shared-vertex", region = "eu" }
      }
      chat = {
        enabled                 = true
        vertex_background_model = "claude-haiku-5-5"
        llm = {
          provider = "vertex"
          model    = "claude-opus-5-5"
          vertex   = { project_id = "shared-vertex", region = "eu" }
        }
      }
    }
    error_message = "the first-boot seed must hold instance.slug, ai and chat exactly as POST /auth/llm/provision stores them"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, local.instance_branding_b64["agnes-prod"])
    error_message = "the seed no longer reaches the startup script"
  }
}

run "a_seed_without_chat_or_models_leaves_them_out" {
  command = plan

  variables {
    prod_instance = {
      name = "agnes-prod"
      llm_vertex = {
        project_id = "shared-vertex"
        region     = "eu"
      }
    }
  }

  assert {
    condition = { for k, v in yamldecode(base64decode(local.instance_branding_b64["agnes-prod"])) : k => v if contains(["instance", "ai", "chat"], k) } == {
      ai   = { provider = "vertex", vertex = { project_id = "shared-vertex", region = "eu" } }
      chat = { llm = { provider = "vertex", vertex = { project_id = "shared-vertex", region = "eu" } } }
    }
    error_message = "chat.enabled and the models must be absent unless asked for, so an administrator's later choice is not pre-empted"
  }
}

run "chat_enabled_without_docker_chat_is_refused" {
  command = plan

  variables {
    prod_instance = {
      name              = "agnes-prod"
      kai_agent_enabled = true
      llm_vertex = {
        project_id   = "shared-vertex"
        region       = "eu"
        chat_enabled = true
      }
    }
  }

  expect_failures = [var.prod_instance]
}

run "a_region_the_application_would_refuse_is_refused_at_plan" {
  command = plan

  variables {
    prod_instance = {
      name = "agnes-prod"
      llm_vertex = {
        project_id = "shared-vertex"
        region     = "not a region"
      }
    }
  }

  expect_failures = [var.prod_instance]
}

run "every_new_instance_starts_with_better_search_and_bge_m3_on" {
  command = plan

  assert {
    condition     = yamldecode(base64decode(local.instance_branding_b64["agnes-prod"])).features == { better_search = true, bge_m3_default = true }
    error_message = "the first-boot seed must switch better_search and bge_m3_default on"
  }
}
