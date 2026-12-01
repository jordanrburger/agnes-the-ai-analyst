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
    condition     = length(setintersection(keys(local.instance_branding_map["agnes-prod"]), ["instance", "ai", "chat", "search"])) == 0
    error_message = "an instance that sets neither instance_slug, llm_vertex nor search_models must add no instance, ai, chat or search section to the seed"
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

run "every_new_instance_starts_with_the_first_time_set" {
  command = plan

  assert {
    condition = { for k, v in yamldecode(base64decode(local.instance_branding_b64["agnes-prod"])) : k => v if contains(["features", "graph", "extraction"], k) } == {
      features = {
        better_search               = true
        graph_auto_reconcile        = true
        graph_merge_tools           = true
        graph_word_order_key        = true
        graph_write_time_resolution = true
        library_knowledge_map       = true
        search_index_mirror         = true
      }
      graph = {
        document_status        = true
        exact_answers          = true
        record_organisations   = true
        record_route           = true
        record_unknown_sources = true
        source_anchors         = true
        typed_values           = true
      }
      extraction = { facts = { coverage_manifest_enabled = true } }
    }
    error_message = "the first-boot seed must switch on exactly the first-time set and leave bge_m3_default and fact extraction to the application default"
  }
}

run "search_models_seed_the_endpoint_without_a_key" {
  command = plan

  variables {
    llm_base_url_host_allowlist = "models.example.com:443"
    prod_instance = {
      name = "agnes-prod"
      search_models = {
        embeddings_url   = "https://models.example.com/v1/embeddings"
        embeddings_model = "BAAI/bge-m3"
      }
    }
    dev_instances = [{
      name = "agnes-dev"
      search_models = {
        embeddings_url           = "https://models.example.com/v1/embeddings"
        embeddings_model         = "BAAI/bge-m3"
        reranker_url             = "https://models.example.com/v1/rerank"
        reranker_model           = "Qwen/Qwen3-Reranker-4B"
        reranker_prompt_template = "qwen3"
        timeout_ms               = 3000
      }
    }]
  }

  assert {
    condition = yamldecode(base64decode(local.instance_branding_b64["agnes-prod"])).search == {
      embeddings = { url = "https://models.example.com/v1/embeddings", model = "BAAI/bge-m3" }
    }
    error_message = "search_models without a reranker_url must seed search.embeddings only, with no key and no value the caller left unset"
  }

  assert {
    condition = yamldecode(base64decode(local.instance_branding_b64["agnes-dev"])).search == {
      embeddings = { url = "https://models.example.com/v1/embeddings", model = "BAAI/bge-m3", timeout_ms = 3000 }
      reranker   = { url = "https://models.example.com/v1/rerank", model = "Qwen/Qwen3-Reranker-4B", prompt_template = "qwen3", timeout_ms = 3000 }
    }
    error_message = "search_models with a reranker_url must seed search.reranker with the given model, prompt template and timeout, also on a dev instance"
  }
}

run "a_reranker_url_without_a_model_is_refused" {
  command = plan

  variables {
    prod_instance = {
      name = "agnes-prod"
      search_models = {
        embeddings_url   = "https://models.example.com/v1/embeddings"
        embeddings_model = "BAAI/bge-m3"
        reranker_url     = "https://models.example.com/v1/rerank"
      }
    }
  }

  expect_failures = [var.prod_instance]
}

run "a_search_model_host_off_the_allowlist_is_refused" {
  command = plan

  variables {
    llm_base_url_host_allowlist = "models.example.com:8443"
    prod_instance = {
      name = "agnes-prod"
      search_models = {
        embeddings_url   = "https://models.example.com/v1/embeddings"
        embeddings_model = "BAAI/bge-m3"
      }
    }
  }

  expect_failures = [google_compute_instance.vm]
}
