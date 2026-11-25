"""The complete variable set the customer-instance startup-script template
needs, at values that exercise the TLS path.

Shared by every test that renders the FULL template through
`tests/_tf_template.py` (which raises on an undefined variable, so a new
template argument fails loudly here instead of rendering something the real
boot would never produce). Add the new argument here, with its default, when
`main.tf`'s `templatefile(...)` call gains one.
"""

from __future__ import annotations

import base64


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


BASE_VARS: dict = {
    "customer_name": "acme",
    "image_repo": "example.registry/agnes",
    "image_tag": "stable",
    # Pinned third-party images; "" keeps the compose defaults.
    "caddy_image": "",
    "postgres_image": "",
    "redis_image": "",
    "redis_image_ref": "redis:7-alpine",
    "app_mem_limit": "4g",
    "scheduler_mem_limit": "1g",
    "postgres_mem_limit": "",
    "caddy_mem_limit": "",
    "app_cpus": "2.0",
    "scheduler_cpus": "0.5",
    "upgrade_mode": "auto",
    "upgrade_schedule": "*/5 * * * *",
    "upgrade_max_defer_seconds": "",
    "tls_mode": "caddy",
    "domain": "agnes.example.com",
    "domain_alias": "alias.example.com",
    "chat_provider": "",
    "instance_branding_b64": "",
    "acme_email": "ops@example.com",
    "data_source": "keboola",
    "keboola_stack_url": "https://connection.example.com",
    # #2515 credential-endpoint egress. Both default to "" in the module, and
    # empty is the unconfigured shape the rendered `.env` must omit entirely —
    # `tests/test_credential_endpoint_egress.py` renders both shapes.
    "config_endpoint_locks": "",
    "llm_base_url_host_allowlist": "",
    "seed_admin_email": "admin@example.com",
    "seed_admin_password": "",
    "role": "prod",
    "oauth_client_id_secret_name": "google-oauth-client-id",
    "oauth_client_secret_secret_name": "google-oauth-client-secret",
    "runtime_secret_env": {},
    "runtime_secret_env_multiline": {},
    "data_apps_enabled": False,
    "data_apps_subdomain_base": "",
    "data_apps_runtime_image": "example/runtime:1",
    # Artifacts: "" host = the feature is off on this VM (no .env lines).
    "artifacts_host": "",
    "artifacts_bucket": "",
    "artifacts_prefix": "",
    "artifacts_store_backend": "s3",
    "enable_watchdog": True,
    "cloud_logging_logs_active": True,
    "alert_webhook_url": "",
    "watchdog_files_b64": {"agnes-watchdog.sh": _b64("#!/bin/bash\n")},
    "ops_agent_config_b64": _b64("logging: {}\n"),
    "dispatcher_enabled": False,
    "dispatcher_image": "",
    "dispatcher_key_secret": "",
    "dispatcher_vertex_sa_secret": "",
    "dispatcher_policies_b64": "",
    "kai_agent_enabled": False,
    "kai_agent_mem_limit": "2g",
    "kai_agent_cpus": "1.0",
    "kai_agent_pg_mem_limit": "1g",
    "kai_agent_broker_mcp_enabled": False,
    "kai_agent_broker_otlp_enabled": False,
    "deployment_env": "agnes-test",
    "kai_agent_image": "",
    "kai_agent_jwt_secret": "",
    "kai_agent_model": "claude-opus-5-5",
    "kai_agent_utility_model": "claude-haiku-5-5",
    "extraction_worker_enabled": False,
    "extraction_worker_enables_sharepoint": True,
    "extraction_worker_image": "",
    "extraction_worker_mem_limit": "1g",
    "extraction_worker_cpus": "0.5",
    "extraction_worker_replicas": 1,
    "kai_agent_env_b64": "",
    # Engine sandbox backend (per-VM) + the image its docker backend runs.
    "kai_sandbox_backend": "e2b",
    "kai_sandbox_image": "",
    # Resolved in main.tf: follows the backend unless pinned.
    "kai_sandbox_gateway_enabled": False,
    "kai_sandbox_warm_pool": 0,
}
