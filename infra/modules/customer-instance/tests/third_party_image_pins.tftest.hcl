# `caddy_image` / `postgres_image` pin the reverse proxy and the Postgres
# side-cars to exact references. Unset, the startup script writes no .env key
# and compose keeps its literal defaults. A value lands verbatim in
# /opt/agnes/.env, which bash sources and compose interpolates, so anything
# that is not a lowercase Docker reference is refused at plan time.
# tests/test_third_party_image_pins.py covers the rendered script.
#
# Three rules: the reference grammar, a required sha256 digest (a moved tag
# would be pulled but never deployed) and, for postgres_image, the repository
# name. A refusal run's values carry a digest and a `postgres` repository
# unless that is the rule the run exercises, so the named rule alone refuses.
# The exception is the four path_component_* runs, which set postgres_image to
# the caddy_image value; their postgres_grammar_* twins isolate the grammar.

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

run "unset_pins_write_no_env_keys" {
  command = plan

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_CADDY_IMAGE=")
    error_message = "an unset caddy_image must not write AGNES_CADDY_IMAGE into .env"
  }

  assert {
    condition     = !strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "AGNES_POSTGRES_IMAGE=")
    error_message = "an unset postgres_image must not write AGNES_POSTGRES_IMAGE into .env"
  }
}

run "digest_and_tag_pins_are_accepted_and_reach_dot_env" {
  command = plan

  variables {
    caddy_image    = "europe-west1-docker.pkg.dev/example-project/mirror/caddy@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "registry.example:5000/mirror/postgres:16-alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "\nAGNES_CADDY_IMAGE=europe-west1-docker.pkg.dev/example-project/mirror/caddy@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n")
    error_message = "caddy_image must reach .env as AGNES_CADDY_IMAGE"
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "\nAGNES_POSTGRES_IMAGE=registry.example:5000/mirror/postgres:16-alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n")
    error_message = "postgres_image must reach .env as AGNES_POSTGRES_IMAGE"
  }
}

run "unset_redis_pin_keeps_the_docker_hub_default" {
  command = plan

  variables {
    prod_instance = {
      name                      = "agnes-prod"
      extraction_worker_enabled = true
    }
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "\n    image: redis:7-alpine\n")
    error_message = "an unset redis_image must keep redis:7-alpine in the extraction overlay"
  }
}

run "redis_pin_reaches_the_extraction_overlay" {
  command = plan

  variables {
    redis_image = "europe-west1-docker.pkg.dev/example-project/mirror/redis:7.4.12-alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    prod_instance = {
      name                      = "agnes-prod"
      extraction_worker_enabled = true
    }
  }

  assert {
    condition     = strcontains(google_compute_instance.vm["agnes-prod"].metadata_startup_script, "\n    image: europe-west1-docker.pkg.dev/example-project/mirror/redis:7.4.12-alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n")
    error_message = "redis_image must replace redis:7-alpine in the extraction overlay"
  }
}

run "tag_only_redis_pin_is_refused" {
  command = plan

  variables {
    redis_image = "registry.example/redis:7-alpine"
  }

  expect_failures = [var.redis_image]
}

run "tag_and_digest_pins_are_accepted" {
  command = plan

  variables {
    caddy_image    = "caddy:2.8.4-alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "postgres:16.4-alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }
}

run "tag_only_pins_are_refused" {
  command = plan

  variables {
    caddy_image    = "registry.example/caddy:2-alpine"
    postgres_image = "localhost:5000/team_a/db.mirror/postgres:16-alpine"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "digest_only_postgres_pin_is_accepted" {
  command = plan

  variables {
    postgres_image = "registry.example/mirror/postgres@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }
}

run "every_docker_separator_is_accepted" {
  command = plan

  variables {
    caddy_image    = "my-registry.example.com:443/team__a/web---proxy.v2/caddy:2.8.4_alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "localhost:5000/team_a/db.mirror/postgres:16-alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }
}

run "postgres_repository_named_otherwise_is_refused" {
  command = plan

  variables {
    postgres_image = "registry.example/hardened-postgres:16@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.postgres_image]
}

run "path_component_ending_in_a_hyphen_is_refused" {
  command = plan

  variables {
    caddy_image    = "foo/bar-:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "foo/bar-:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "path_component_with_consecutive_dots_is_refused" {
  command = plan

  variables {
    caddy_image    = "foo/bar..baz:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "foo/bar..baz:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "path_component_starting_with_a_hyphen_is_refused" {
  command = plan

  variables {
    caddy_image    = "foo/-bar:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "foo/-bar:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "path_component_ending_in_an_underscore_is_refused" {
  command = plan

  variables {
    caddy_image    = "foo/bar_:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "foo/bar_:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "postgres_grammar_hyphen_end_is_refused_by_the_grammar_alone" {
  command = plan

  variables {
    postgres_image = "foo/bar-/postgres:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.postgres_image]
}

run "postgres_grammar_consecutive_dots_are_refused_by_the_grammar_alone" {
  command = plan

  variables {
    postgres_image = "foo/bar..baz/postgres:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.postgres_image]
}

run "postgres_grammar_hyphen_start_is_refused_by_the_grammar_alone" {
  command = plan

  variables {
    postgres_image = "foo/-bar/postgres:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.postgres_image]
}

run "postgres_grammar_underscore_end_is_refused_by_the_grammar_alone" {
  command = plan

  variables {
    postgres_image = "foo/bar_/postgres:tag@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.postgres_image]
}

run "registry_host_component_ending_in_a_hyphen_is_refused" {
  command = plan

  variables {
    caddy_image    = "registry-.example/caddy:2@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "registry-.example/postgres:16@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "reference_without_tag_or_digest_is_refused" {
  command = plan

  variables {
    caddy_image    = "registry.example/mirror/caddy"
    postgres_image = "registry.example:5000/mirror/postgres"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "truncated_or_foreign_digest_is_refused" {
  command = plan

  variables {
    caddy_image    = "registry.example/mirror/caddy@sha256:0123456789abcdef"
    postgres_image = "registry.example/mirror/postgres@sha512:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "whitespace_and_newlines_are_refused" {
  command = plan

  variables {
    caddy_image    = "caddy:2-alpine extra@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "postgres:16-alpine\nDATABASE_URL=x@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "shell_and_compose_metacharacters_are_refused" {
  command = plan

  variables {
    caddy_image    = "\"caddy\"@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "postgres:$TAG@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "uppercase_leading_dash_and_empty_tag_are_refused" {
  command = plan

  variables {
    caddy_image    = "-caddy:@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    postgres_image = "registry.example/Mirror/postgres:16@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}
