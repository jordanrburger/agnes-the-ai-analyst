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
