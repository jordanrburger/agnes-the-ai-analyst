# `caddy_image` / `postgres_image` pin the reverse proxy and the Postgres
# side-cars to exact references. Unset, the startup script writes no .env key
# and compose keeps its literal defaults. A value lands verbatim in
# /opt/agnes/.env, which bash sources and compose interpolates, so anything
# that is not a plain image reference with a tag or a digest is refused at plan
# time. tests/test_third_party_image_pins.py covers the rendered script.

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

run "tag_only_pins_are_accepted" {
  command = plan

  variables {
    caddy_image    = "caddy:2.8.4-alpine"
    postgres_image = "postgres:16.4-alpine"
  }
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
    caddy_image    = "caddy:2-alpine extra"
    postgres_image = "postgres:16-alpine\nDATABASE_URL=postgresql://attacker"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "shell_and_compose_metacharacters_are_refused" {
  command = plan

  variables {
    caddy_image    = "caddy:$TAG"
    postgres_image = "\"postgres:16-alpine\""
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}

run "uppercase_leading_dash_and_empty_tag_are_refused" {
  command = plan

  variables {
    caddy_image    = "Registry.example/Caddy:2"
    postgres_image = "-postgres:"
  }

  expect_failures = [var.caddy_image, var.postgres_image]
}
