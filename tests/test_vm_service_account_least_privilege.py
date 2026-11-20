import re
from fnmatch import fnmatchcase
from pathlib import Path
from pprint import pformat

import hcl2
import pytest
from hcl2.utils import SerializationOptions

MODULE = Path(__file__).resolve().parents[1] / "infra/modules/customer-instance"
HCL_OPTIONS = SerializationOptions(
    strip_string_quotes=True,
    with_comments=False,
    explicit_blocks=False,
    preserve_heredocs=False,
)
VM_SA = "google_service_account.vm"
REVIEW_MESSAGE = (
    "an IAM change in the customer-instance module needs a security review; "
    "update the expected inventory in this test and, for the VM service account, "
    "the decision in agnes-fleet docs/decisions/identities-and-fleet-infra.md (T10); "
    "variable values supplied by callers are outside this inventory"
)
REACH_ATTRIBUTES = {
    "account_id",
    "role",
    "member",
    "members",
    "policy_data",
    "bucket",
    "secret_id",
    "project",
    "service_account_id",
    "service_account_email",
    "count",
    "for_each",
    "condition",
    "binding",
    "audit_config",
    "audit_log_config",
    "dynamic",
    "permissions",
    "role_id",
    "org_id",
    "folder",
}
FORBIDDEN_ROLES = {
    "roles/owner",
    "roles/editor",
    "roles/iam.serviceAccountTokenCreator",
    "roles/iam.serviceAccountUser",
    "roles/iam.serviceAccountKeyAdmin",
    "roles/resourcemanager.projectIamAdmin",
    "roles/secretmanager.admin",
}
EXPECTED_SERVICE_ACCOUNTS = {
    ("main.tf", "resource", "google_service_account", "vm"): {
        "account_id": "agnes-${var.customer_name}-vm",
        "project": "${var.gcp_project_id}",
    }
}
EXPECTED_MODULE_CALLS = {}
EXPECTED_RESOURCE_TYPES = frozenset(
    {
        "google_compute_address",
        "google_compute_disk",
        "google_compute_disk_resource_policy_attachment",
        "google_compute_firewall",
        "google_compute_reservation",
        "google_compute_instance",
        "google_compute_resource_policy",
        "google_monitoring_alert_policy",
        "google_monitoring_uptime_check_config",
        "google_project_iam_member",
        "google_secret_manager_secret",
        "google_secret_manager_secret_iam_member",
        "google_secret_manager_secret_version",
        "google_service_account",
        "google_storage_bucket",
        "google_storage_bucket_iam_member",
        "google_storage_hmac_key",
        "random_id",
        "random_password",
        "terraform_data",
    }
)
EXPECTED_COMPUTE_INSTANCES = {
    ("main.tf", "resource", "google_compute_instance", "vm"): {
        "count": None,
        "for_each": "${{for inst in local.all_instances : inst.name => inst}}",
    },
}
IDENTITY_ATTRIBUTES = {
    "google_storage_bucket": {"name", "project"},
    "google_secret_manager_secret": {"secret_id", "project"},
}
REFERENCES = re.compile(
    r"\b(?:local|var|data\.google_iam_policy|google_storage_bucket|google_secret_manager_secret)\.[\w-]+"
)
EXPECTED = {
    ("main.tf", "resource", "google_storage_hmac_key", "artifacts"): {
        "count": "${local.artifacts_hmac ? 1 : 0}",
        "project": "${var.gcp_project_id}",
        "service_account_email": "${google_service_account.vm.email}",
    },
    ("main.tf", "resource", "google_storage_bucket_iam_member", "vm_artifacts_bucket"): {
        "bucket": "${google_storage_bucket.artifacts[0].name}",
        "count": "${var.artifacts_enabled ? 1 : 0}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "role": "roles/storage.objectAdmin",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_jwt"): {
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${google_secret_manager_secret.jwt.secret_id}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_session"): {
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${google_secret_manager_secret.session.secret_id}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_postgres"): {
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${google_secret_manager_secret.postgres.secret_id}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_runtime"): {
        "for_each": "${toset(var.runtime_secrets)}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${each.value}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_runtime_env"): {
        "for_each": "${local.runtime_secret_env_effective}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${each.key}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_runtime_env_per_vm"): {
        "for_each": "${local.per_vm_runtime_secret_env_keys}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${each.value}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_runtime_env_multiline"): {
        "for_each": (
            "${{for k, v in var.runtime_secret_env_multiline : k => v if !contains(keys(var.runtime_secret_env), k)}}"
        ),
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${each.key}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_dispatcher"): {
        "for_each": "${local.dispatcher_secrets}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${each.value}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_kai_agent"): {
        "for_each": "${local.kai_agent_secrets}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${each.value}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_oauth"): {
        "for_each": "${local.per_instance_oauth_secrets}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${each.value}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_datadog"): {
        "for_each": "${local.datadog_secrets}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${each.value}",
    },
    ("main.tf", "resource", "google_secret_manager_secret_iam_member", "vm_otel_collector"): {
        "for_each": "${local.otel_collector_secrets}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/secretmanager.secretAccessor",
        "secret_id": "${each.value}",
    },
    ("main.tf", "resource", "google_project_iam_member", "vm_log_writer"): {
        "count": "${var.enable_gcp_logging ? 1 : 0}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/logging.logWriter",
    },
    ("main.tf", "resource", "google_project_iam_member", "vm_metric_writer"): {
        "count": "${var.enable_gcp_logging ? 1 : 0}",
        "member": "serviceAccount:${google_service_account.vm.email}",
        "project": "${var.gcp_project_id}",
        "role": "roles/monitoring.metricWriter",
    },
}

EXPECTED_DEFINITIONS = {
    (".", "google_secret_manager_secret.artifacts_access_key"): {
        "project": "${var.gcp_project_id}",
        "secret_id": "agnes-${var.customer_name}-artifacts-access-key",
    },
    (".", "google_secret_manager_secret.artifacts_secret_key"): {
        "project": "${var.gcp_project_id}",
        "secret_id": "agnes-${var.customer_name}-artifacts-secret-key",
    },
    (".", "google_secret_manager_secret.jwt"): {
        "project": "${var.gcp_project_id}",
        "secret_id": "agnes-${var.customer_name}-jwt-secret",
    },
    (".", "google_secret_manager_secret.postgres"): {
        "project": "${var.gcp_project_id}",
        "secret_id": "agnes-${var.customer_name}-postgres-password",
    },
    (".", "google_secret_manager_secret.session"): {
        "project": "${var.gcp_project_id}",
        "secret_id": "agnes-${var.customer_name}-session-secret",
    },
    (".", "google_storage_bucket.artifacts"): {
        "name": "agnes-${var.customer_name}-artifacts-${random_id.artifacts_bucket[0].hex}",
        "project": "${var.gcp_project_id}",
    },
    (".", "local.all_instances"): '${concat([merge(var.prod_instance, {role = "prod"})], [for d in '
    "var.dev_instances : merge(local.dev_defaults, d)])}",
    (".", "local.artifacts_hmac"): '${var.artifacts_enabled && var.artifacts_store_backend == "s3"}',
    (".", "local.artifacts_secret_env"): "${local.artifacts_hmac ? "
    "{(google_secret_manager_secret.artifacts_access_key[0].secret_id) = "
    '"AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY", '
    "(google_secret_manager_secret.artifacts_secret_key[0].secret_id) = "
    '"AGNES_ARTIFACTS_OBJECT_STORE_SECRET_KEY"} : {}}',
    (".", "local.datadog_secrets"): "${var.enable_datadog ? "
    "setsubtract(toset(compact([var.datadog_api_key_secret])), "
    "setunion(toset(keys(var.runtime_secret_env)), "
    "toset(keys(var.runtime_secret_env_multiline)), toset(var.runtime_secrets), "
    "local.dispatcher_secrets, local.kai_agent_secrets, "
    "local.per_instance_oauth_secrets)) : toset([])}",
    (".", "local.dev_defaults"): {
        "data_disk_gb": 20,
        "disk_size_gb": 30,
        "domain": "",
        "domain_alias": "",
        "role": "dev",
        "theme": "",
        "tls_mode": "none",
        "ui_layout": "",
        "upgrade_mode": "auto",
    },
    (".", "local.dispatcher_any_enabled"): "${anytrue([for inst in local.all_instances : inst.dispatcher_enabled])}",
    (".", "local.dispatcher_secrets"): "${local.dispatcher_any_enabled ? "
    "toset(compact([var.dispatcher_key_secret, "
    "var.dispatcher_vertex_sa_secret])) : toset([])}",
    (".", "local.kai_agent_any_enabled"): "${anytrue([for inst in local.all_instances : inst.kai_agent_enabled])}",
    (".", "local.kai_agent_secrets"): "${local.kai_agent_any_enabled ? "
    "setsubtract(toset(compact([var.kai_agent_jwt_secret])), "
    "setunion(toset(keys(var.runtime_secret_env)), "
    "toset(keys(var.runtime_secret_env_multiline)), "
    "toset(var.runtime_secrets), local.dispatcher_secrets, "
    "local.per_instance_oauth_secrets)) : toset([])}",
    (
        ".",
        "local.otel_collector_any_enabled",
    ): "${anytrue([for inst in local.all_instances : inst.otel_collector_enabled])}",
    (".", "local.otel_collector_secrets"): "${local.otel_collector_any_enabled ? "
    "setsubtract(toset(compact([var.otel_collector.token_secret])), "
    "setunion(toset(keys(var.runtime_secret_env)), "
    "toset(keys(var.runtime_secret_env_multiline)), toset(var.runtime_secrets), "
    "local.dispatcher_secrets, local.kai_agent_secrets, "
    "local.per_instance_oauth_secrets, local.datadog_secrets, "
    "toset(flatten([for inst in local.all_instances : keys(inst.runtime_secret_env)])))) : toset([])}",
    (".", "local.per_instance_oauth_secrets"): "${toset(flatten([for k, v in local.per_vm_oauth : [v.id, v.secret]]))}",
    (".", "local.per_vm_oauth"): '${var.oauth_secret_name_template == "" ? {} : {for inst in '
    "local.all_instances : inst.name => {id = "
    'replace(replace(replace(var.oauth_secret_name_template, "{kind}", "id"), '
    '"{role}", inst.role), "{name}", inst.name), secret = '
    'replace(replace(replace(var.oauth_secret_name_template, "{kind}", "secret"), '
    '"{role}", inst.role), "{name}", inst.name)}}}',
    (".", "local.per_vm_runtime_secret_env_keys"): "${setsubtract(toset(flatten([for inst in "
    "local.all_instances : keys(inst.runtime_secret_env)])), "
    "setunion(toset(keys(var.runtime_secret_env)), "
    "toset(keys(var.runtime_secret_env_multiline)), "
    "toset(var.runtime_secrets), local.dispatcher_secrets, "
    "local.kai_agent_secrets, local.per_instance_oauth_secrets, "
    "local.datadog_secrets))}",
    (".", "local.runtime_secret_env_effective"): "${merge(var.runtime_secret_env, local.artifacts_secret_env)}",
    (".", "var.artifacts_enabled"): {"default": False, "type": "bool"},
    (".", "var.artifacts_store_backend"): {"default": "s3", "type": "string"},
    (".", "var.customer_name"): {"type": "string"},
    (".", "var.datadog_api_key_secret"): {"default": "", "type": "string"},
    (".", "var.otel_collector"): {
        "default": {},
        "type": '${object({endpoint = optional(string, ""), token_secret = '
        'optional(string, ""), headers = optional(map(string), {})})}',
    },
    (".", "var.dev_instances"): {
        "default": [],
        "type": "${list(object({name = string, machine_type = optional(string, "
        '"e2-small"), disk_size_gb = optional(number, 30), data_disk_gb = '
        'optional(number, 20), image_tag = optional(string, "dev"), '
        'tls_mode = optional(string, "none"), domain = optional(string, '
        '""), deletion_protection = optional(bool, false), '
        "capacity_reservation = optional(bool, false), domain_alias = "
        'optional(string, ""), ui_layout = optional(string, ""), theme = '
        'optional(string, ""), role = optional(string, "dev"), '
        'app_mem_limit = optional(string, "auto"), scheduler_mem_limit = '
        'optional(string, "auto"), postgres_mem_limit = optional(string, '
        '""), caddy_mem_limit = optional(string, ""), app_cpus = '
        'optional(string, "2.0"), scheduler_cpus = optional(string, '
        '"1.0"), dispatcher_enabled = optional(bool, false), '
        "data_apps_enabled = optional(bool, false), "
        'data_apps_subdomain_base = optional(string, ""), artifacts_host = '
        'optional(string, ""), kai_agent_enabled = optional(bool, false), '
        'kai_sandbox_backend = optional(string, "e2b"), '
        "kai_sandbox_gateway_enabled = optional(bool), "
        "kai_sandbox_warm_pool = optional(number, 0), kai_agent_image = "
        'optional(string, ""), kai_agent_mem_limit = optional(string, '
        '"2g"), kai_agent_cpus = optional(string, "1.0"), '
        'kai_agent_pg_mem_limit = optional(string, "1g"), '
        "kai_agent_broker_mcp_enabled = optional(bool, false), "
        "kai_agent_broker_otlp_enabled = optional(bool, false), "
        'deployment_env = optional(string, ""), otel_collector_enabled = '
        "optional(bool, false), runtime_secret_env = optional(map(string), "
        "{}), extraction_worker_enabled = optional(bool, false), "
        'extraction_worker_mem_limit = optional(string, "auto"), '
        'extraction_worker_cpus = optional(string, "2.0"), '
        "extraction_worker_replicas = optional(number, 1), chat_provider = "
        'optional(string, ""), upgrade_schedule = optional(string, "*/5 * '
        '* * *"), upgrade_max_defer_seconds = optional(string, ""), '
        'display_name = optional(string, ""), logo_svg = optional(string, '
        '""), brand = optional(string, ""), brand_short = optional(string, '
        '""), subtitle = optional(string, ""), copyright = '
        'optional(string, ""), favicon = optional(string, ""), '
        'instance_slug = optional(string, ""), llm_vertex = '
        "optional(object({project_id = string, region = string, model = "
        'optional(string, ""), background_model = optional(string, ""), '
        "chat_enabled = optional(bool, false)})), theme_colors = "
        "optional(object({primary = optional(string), primary_dark = "
        "optional(string), primary_light = optional(string), background = "
        "optional(string), surface = optional(string), border = "
        "optional(string), text_primary = optional(string), text_secondary "
        "= optional(string), success = optional(string), warning = "
        "optional(string), error = optional(string), font_primary = "
        "optional(string), radius = optional(string)}), {}), "
        "custom_scripts = optional(list(object({name = string, enabled = "
        "bool, placement = string, html = string})), [])}))}",
    },
    (".", "var.dispatcher_key_secret"): {"default": "", "type": "string"},
    (".", "var.dispatcher_vertex_sa_secret"): {"default": "", "type": "string"},
    (".", "var.enable_datadog"): {"default": False, "type": "bool"},
    (".", "var.enable_gcp_logging"): {"default": True, "type": "bool"},
    (".", "var.gcp_project_id"): {"type": "string"},
    (".", "var.kai_agent_jwt_secret"): {"default": "", "type": "string"},
    (".", "var.oauth_secret_name_template"): {"default": "", "type": "string"},
    (".", "var.prod_instance"): {
        "type": "${object({name = string, machine_type = optional(string, "
        '"e2-small"), disk_size_gb = optional(number, 30), data_disk_gb = '
        "optional(number, 50), deletion_protection = optional(bool, "
        "false), capacity_reservation = optional(bool, false), image_tag = "
        'optional(string, "stable"), upgrade_mode = optional(string, '
        '"auto"), upgrade_schedule = optional(string, "*/5 * * * *"), '
        'upgrade_max_defer_seconds = optional(string, ""), tls_mode = '
        'optional(string, "caddy"), domain = optional(string, ""), '
        'domain_alias = optional(string, ""), ui_layout = optional(string, '
        '""), theme = optional(string, ""), app_mem_limit = '
        'optional(string, "auto"), scheduler_mem_limit = optional(string, '
        '"auto"), postgres_mem_limit = optional(string, ""), '
        'caddy_mem_limit = optional(string, ""), app_cpus = '
        'optional(string, "2.0"), scheduler_cpus = optional(string, '
        '"1.0"), dispatcher_enabled = optional(bool, false), '
        "data_apps_enabled = optional(bool, false), "
        'data_apps_subdomain_base = optional(string, ""), artifacts_host = '
        'optional(string, ""), kai_agent_enabled = optional(bool, false), '
        'kai_sandbox_backend = optional(string, "e2b"), '
        "kai_sandbox_gateway_enabled = optional(bool), "
        "kai_sandbox_warm_pool = optional(number, 0), kai_agent_image = "
        'optional(string, ""), kai_agent_mem_limit = optional(string, '
        '"2g"), kai_agent_cpus = optional(string, "1.0"), '
        'kai_agent_pg_mem_limit = optional(string, "1g"), '
        "kai_agent_broker_mcp_enabled = optional(bool, false), "
        "kai_agent_broker_otlp_enabled = optional(bool, false), "
        'deployment_env = optional(string, ""), otel_collector_enabled = '
        "optional(bool, false), runtime_secret_env = optional(map(string), "
        "{}), extraction_worker_enabled = optional(bool, false), "
        'extraction_worker_mem_limit = optional(string, "auto"), '
        'extraction_worker_cpus = optional(string, "2.0"), '
        "extraction_worker_replicas = optional(number, 1), chat_provider = "
        'optional(string, ""), display_name = optional(string, ""), '
        'logo_svg = optional(string, ""), brand = optional(string, ""), '
        'brand_short = optional(string, ""), subtitle = optional(string, '
        '""), copyright = optional(string, ""), favicon = optional(string, '
        '""), instance_slug = optional(string, ""), llm_vertex = '
        "optional(object({project_id = string, region = string, model = "
        'optional(string, ""), background_model = optional(string, ""), '
        "chat_enabled = optional(bool, false)})), theme_colors = "
        "optional(object({primary = optional(string), primary_dark = "
        "optional(string), primary_light = optional(string), background = "
        "optional(string), surface = optional(string), border = "
        "optional(string), text_primary = optional(string), text_secondary "
        "= optional(string), success = optional(string), warning = "
        "optional(string), error = optional(string), font_primary = "
        "optional(string), radius = optional(string)}), {}), "
        "custom_scripts = optional(list(object({name = string, enabled = "
        "bool, placement = string, html = string})), [])})}"
    },
    (".", "var.runtime_secret_env"): {"default": {}, "type": "${map(string)}"},
    (".", "var.runtime_secret_env_multiline"): {"default": {}, "type": "${map(string)}"},
    (".", "var.runtime_secrets"): {"default": ["keboola-storage-token"], "type": "${list(string)}"},
}


def _normalize(value):
    if isinstance(value, dict):
        return {key: _normalize(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        return "${" + value[2:-1].strip() + "}"
    return value


def _load_module(directory):
    unsupported = sorted(
        path.relative_to(directory).as_posix()
        for path in directory.rglob("*.tf.json")
        if ".terraform" not in path.parts
    )
    assert not unsupported, f"unsupported Terraform JSON files: {unsupported}; {REVIEW_MESSAGE}"
    documents = {}
    for path in sorted(path for path in directory.rglob("*.tf") if ".terraform" not in path.parts):
        with path.open(encoding="utf-8") as stream:
            documents[path.relative_to(directory).as_posix()] = hcl2.load(stream, serialization_options=HCL_OPTIONS)
    return documents


def _blocks(documents):
    for path, document in sorted(documents.items()):
        for kind in ("resource", "data"):
            for block in document.get(kind, []):
                for block_type, names in block.items():
                    for name, body in names.items():
                        yield (path, kind, block_type, name), body


def _iam_relevant(kind, block_type, body):
    if kind == "data":
        return block_type == "google_iam_policy"
    if block_type == "google_bigquery_dataset":
        return "access" in body or any("access" in block for block in body.get("dynamic", []))
    return fnmatchcase(block_type, "google_*_iam_*") or block_type in {
        "google_bigquery_dataset_access",
        "google_cloud_identity_group_membership",
        "google_service_account_key",
        "google_storage_hmac_key",
        "google_storage_bucket_access_control",
        "google_storage_bucket_acl",
        "google_storage_default_object_access_control",
        "google_storage_default_object_acl",
        "google_storage_object_access_control",
        "google_storage_object_acl",
    }


def _definitions(documents):
    definitions = {}
    errors = []
    for path, document in sorted(documents.items()):
        scope = definitions.setdefault(str(Path(path).parent), {})
        entries = [(f"local.{name}", value) for block in document.get("locals", []) for name, value in block.items()]
        entries.extend(
            (f"var.{name}", {attr: body[attr] for attr in ("type", "default") if attr in body})
            for block in document.get("variable", [])
            for name, body in block.items()
        )
        entries.extend(
            (f"data.{block_type}.{name}", body)
            for (block_path, kind, block_type, name), body in _blocks({path: document})
            if kind == "data" and block_type == "google_iam_policy"
        )
        entries.extend(
            (f"{block_type}.{name}", {attr: body[attr] for attr in IDENTITY_ATTRIBUTES[block_type] if attr in body})
            for (_, kind, block_type, name), body in _blocks({path: document})
            if kind == "resource" and block_type in IDENTITY_ATTRIBUTES
        )
        for name, value in entries:
            if name in scope:
                errors.append(f"{path}: duplicate definition {name}")
            scope[name] = _normalize(value)
    return definitions, errors


def _referenced_definitions(entries, definitions):
    inventory = {}
    errors = []
    for key, body in sorted(entries.items()):
        scope_name = str(Path(key[0]).parent)
        scope = definitions.get(scope_name, {})
        pending = [body]
        seen = set()
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                pending.extend(value.keys())
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
            elif isinstance(value, str):
                for reference in REFERENCES.findall(value):
                    if reference in seen:
                        continue
                    seen.add(reference)
                    if reference not in scope:
                        errors.append(f"{key}: undefined reference {reference}")
                        continue
                    inventory[(scope_name, reference)] = scope[reference]
                    pending.append(scope[reference])
    return inventory, errors


def _inventory_errors(label, actual, expected):
    expected = _normalize(expected)
    errors = []
    for key in sorted(actual.keys() | expected.keys()):
        if key not in expected:
            errors.append(f"{key}: extra {label} entry: {pformat(actual[key])}")
        elif key not in actual:
            errors.append(f"{key}: missing {label} entry: {pformat(expected[key])}")
        elif actual[key] != expected[key]:
            if isinstance(actual[key], dict) and isinstance(expected[key], dict):
                changes = [
                    f"{attr}: expected {expected[key].get(attr, '<absent>')!r}, actual {actual[key].get(attr, '<absent>')!r}"
                    for attr in sorted(actual[key].keys() | expected[key].keys())
                    if (attr in actual[key]) != (attr in expected[key])
                    or actual[key].get(attr) != expected[key].get(attr)
                ]
                errors.append(f"{key}: changed {label} entry: {'; '.join(changes)}")
            else:
                errors.append(f"{key}: changed {label} entry: expected {expected[key]!r}, actual {actual[key]!r}")
    return errors


def _attaches_service_account(value):
    if isinstance(value, dict):
        return any(
            str(key).startswith("service_account") or _attaches_service_account(item) for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_attaches_service_account(item) for item in value)
    return False


def _strings(value, definitions, seen=frozenset()):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key, definitions, seen)
            yield from _strings(item, definitions, seen)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item, definitions, seen)
    elif isinstance(value, str):
        yield value
        for reference in REFERENCES.findall(value):
            if reference in definitions and reference not in seen:
                yield from _strings(definitions[reference], definitions, seen | {reference})


def _prohibited_roles(value, definitions, seen=frozenset()):
    if isinstance(value, dict):
        members = [value.get("member"), value.get("members")]
        if any(VM_SA in item for item in _strings(members, definitions)):
            for role in _strings(value.get("role"), definitions):
                if role in FORBIDDEN_ROLES:
                    yield role
        policy = value.get("policy_data")
        if isinstance(policy, str) and any(VM_SA in item for item in _strings(policy, definitions)):
            for role in FORBIDDEN_ROLES:
                if role in policy:
                    yield role
        for item in value.values():
            yield from _prohibited_roles(item, definitions, seen)
    elif isinstance(value, list):
        for item in value:
            yield from _prohibited_roles(item, definitions, seen)
    elif isinstance(value, str):
        for reference in REFERENCES.findall(value):
            if reference in definitions and reference not in seen:
                yield from _prohibited_roles(definitions[reference], definitions, seen | {reference})


def _check_module(
    documents,
    expected=EXPECTED,
    expected_definitions=None,
    expected_module_calls=EXPECTED_MODULE_CALLS,
    expected_service_accounts=EXPECTED_SERVICE_ACCOUNTS,
    expected_compute_instances=EXPECTED_COMPUTE_INSTANCES,
    expected_resource_types=EXPECTED_RESOURCE_TYPES,
):
    errors = []
    inventory = {}
    service_accounts = {}
    compute_instances = {}
    module_calls = {}
    for path, document in sorted(documents.items()):
        if document.get("import"):
            errors.append(f"{path}: import blocks are not inventoried")
        for block in document.get("module", []):
            for name, body in block.items():
                key = (path, "module", name)
                if key in module_calls:
                    errors.append(f"{key}: duplicate module call")
                module_calls[key] = _normalize(body)
    for key, body in _blocks(documents):
        _, kind, block_type, _ = key
        if _iam_relevant(kind, block_type, body):
            if key in inventory:
                errors.append(f"{key}: duplicate IAM entry")
            inventory[key] = _normalize(body)
        if kind == "resource" and block_type == "google_service_account":
            if key in service_accounts:
                errors.append(f"{key}: duplicate service account")
            service_accounts[key] = _normalize({attr: body[attr] for attr in REACH_ATTRIBUTES if attr in body})
        if kind == "resource" and block_type == "google_compute_instance":
            compute_instances[key] = _normalize({attr: body.get(attr) for attr in ("count", "for_each")})
            expected_account = [{"email": "${google_service_account.vm.email}", "scopes": ["cloud-platform"]}]
            account = _normalize(body.get("service_account"))
            dynamic_accounts = [
                block["service_account"] for block in body.get("dynamic", []) if "service_account" in block
            ]
            if account != expected_account or dynamic_accounts:
                errors.append(
                    f"{key}: service_account changed: expected {expected_account!r}, "
                    f"actual {account!r}, dynamic {dynamic_accounts!r}"
                )
    expected = _normalize(expected)
    errors.extend(_inventory_errors("IAM", inventory, expected))
    errors.extend(_inventory_errors("service account", service_accounts, expected_service_accounts))
    errors.extend(_inventory_errors("compute instance", compute_instances, expected_compute_instances))
    if expected_resource_types is not None:
        resource_types = {key[2] for key, _ in _blocks(documents) if key[1] == "resource"}
        errors.extend(
            f"resource type {resource_type} is not in the reviewed set"
            for resource_type in sorted(resource_types - expected_resource_types)
        )
    errors.extend(_inventory_errors("module call", module_calls, expected_module_calls))
    definitions, definition_errors = _definitions(documents)
    errors.extend(definition_errors)
    referenced, reference_errors = _referenced_definitions(inventory | service_accounts | module_calls, definitions)
    errors.extend(reference_errors)
    errors.extend(
        _inventory_errors(
            "definition", referenced, EXPECTED_DEFINITIONS if expected_definitions is None else expected_definitions
        )
    )
    for key, body in _blocks(documents):
        if key in inventory or key[2] in ("google_service_account", "google_compute_instance"):
            continue
        scope = definitions.get(str(Path(key[0]).parent), {})
        if any(VM_SA in item for item in _strings(body, scope)):
            errors.append(f"{key}: uses the VM service account outside the reviewed IAM inventory")
        elif _attaches_service_account(body):
            errors.append(f"{key}: attaches a service account outside the reviewed IAM inventory")
    for source, entries in (("expected", expected), ("actual", inventory)):
        for key, body in sorted(entries.items()):
            scope = definitions.get(str(Path(key[0]).parent), {})
            for role in sorted(set(_prohibited_roles(body, scope))):
                errors.append(f"{key}: {source} entry grants prohibited role {role} to the VM service account")
    return [f"{error}; {REVIEW_MESSAGE}" for error in errors]


def test_vm_service_account_iam_is_explicitly_allowlisted():
    assert _check_module(_load_module(MODULE)) == []


@pytest.mark.parametrize(
    "sources,entry,detail",
    [
        pytest.param(
            {
                "main.tf": """resource "google_bigquery_dataset_access" "wide" {
                dataset_id = "private"
                role = "READER"
                user_by_email = google_service_account.vm.email
            }"""
            },
            "wide",
            "extra IAM entry",
            id="dataset-access",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_bigquery_dataset" "wide" {
                dataset_id = "private"
                access {
                    role = "READER"
                    user_by_email = google_service_account.vm.email
                }
            }"""
            },
            "wide",
            "extra IAM entry",
            id="dataset-inline-access",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_bigquery_dataset" "wide" {
                dataset_id = "private"
                dynamic "access" {
                    for_each = [google_service_account.vm.email]
                    content {
                        role = "READER"
                        user_by_email = access.value
                    }
                }
            }"""
            },
            "wide",
            "extra IAM entry",
            id="dataset-dynamic-access",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_bigquery_table_iam_member" "wide" {
                dataset_id = "private"
                table_id = "records"
                role = "roles/bigquery.dataViewer"
                member = "serviceAccount:${google_service_account.vm.email}"
            }"""
            },
            "wide",
            "extra IAM entry",
            id="table-iam",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_project_iam_binding" "wide" {
                project = var.gcp_project_id
                role = "roles/editor"
                members = ["serviceAccount:${google_service_account.vm.email}"]
            }"""
            },
            "wide",
            "prohibited role roles/editor",
            id="project-binding",
        ),
        pytest.param(
            {
                "main.tf": """data "google_iam_policy" "wide" {
                binding {
                    role = "roles/owner"
                    members = ["serviceAccount:${google_service_account.vm.email}"]
                }
            }
            resource "google_project_iam_policy" "wide_policy" {
                project = var.gcp_project_id
                policy_data = data.google_iam_policy.wide.policy_data
            }"""
            },
            "wide_policy",
            "prohibited role roles/owner",
            id="data-policy",
        ),
        pytest.param(
            {
                "main.tf": """locals {
                vm_member = "serviceAccount:${google_service_account.vm.email}"
                indirect = local.vm_member
            }
            resource "google_project_iam_member" "alias" {
                role = "roles/iam.serviceAccountTokenCreator"
                member = local.indirect
            }"""
            },
            "alias",
            "prohibited role roles/iam.serviceAccountTokenCreator",
            id="local-alias",
        ),
        pytest.param(
            {
                "main.tf": "",
                "cloud-pg/extra.tf": """resource "google_project_iam_member" "extra" {
                role = "roles/logging.logWriter"
                member = "user:another@example.com"
            }""",
            },
            "cloud-pg/extra.tf",
            "extra IAM entry",
            id="second-file-other-principal",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_secret_manager_secret_iam_member" "vm_jwt" {
                project = var.gcp_project_id
                secret_id = google_secret_manager_secret.other.secret_id
                role = "roles/secretmanager.secretAccessor"
                member = "serviceAccount:${google_service_account.vm.email}"
            }"""
            },
            "vm_jwt",
            "secret_id: expected",
            id="different-secret",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_storage_bucket_iam_member" "vm_artifacts_bucket" {
                count = var.artifacts_enabled ? 1 : 0
                bucket = google_storage_bucket.other[0].name
                role = "roles/storage.objectAdmin"
                member = "serviceAccount:${google_service_account.vm.email}"
            }"""
            },
            "vm_artifacts_bucket",
            "bucket: expected",
            id="different-bucket",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_project_iam_member" "vm_log_writer" {
                count = 1
                project = var.gcp_project_id
                role = "roles/logging.logWriter"
                member = "serviceAccount:${google_service_account.vm.email}"
            }"""
            },
            "vm_log_writer",
            "count: expected",
            id="changed-count",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_secret_manager_secret_iam_member" "vm_runtime" {
                for_each = toset(var.other_secrets)
                project = var.gcp_project_id
                secret_id = each.value
                role = "roles/secretmanager.secretAccessor"
                member = "serviceAccount:${google_service_account.vm.email}"
            }"""
            },
            "vm_runtime",
            "for_each: expected",
            id="changed-for-each",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_compute_instance" "other" {
                service_account {
                    email = google_service_account.other.email
                    scopes = ["cloud-platform"]
                }
            }"""
            },
            "other",
            "service_account changed",
            id="different-instance-account",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_storage_bucket_iam_member" "vm_artifacts_bucket" {
                condition { role = "roles/storage.objectAdmin" }
                role = "roles/storage.admin"
                bucket = google_storage_bucket.artifacts[0].name
                count = var.artifacts_enabled ? 1 : 0
                member = "serviceAccount:${google_service_account.vm.email}"
            }"""
            },
            "vm_artifacts_bucket",
            "role: expected 'roles/storage.objectAdmin', actual 'roles/storage.admin'",
            id="condition-role-decoy",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_project_iam_member" "brace" {
                description = "}"
                role = "roles/secretmanager.admin"
                member = "serviceAccount:${google_service_account.vm.email}"
            }"""
            },
            "brace",
            "prohibited role roles/secretmanager.admin",
            id="brace-in-string",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_project_iam_member" "heredoc" {
                description = <<-EOT
                }
                EOT
                role = "roles/iam.serviceAccountKeyAdmin"
                member = "serviceAccount:${google_service_account.vm.email}"
            }"""
            },
            "heredoc",
            "prohibited role roles/iam.serviceAccountKeyAdmin",
            id="brace-in-heredoc",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_compute_instance" "vm" {
                service_account {
                    email = google_service_account.vm.email
                    scopes = ["cloud-platform"]
                }
                dynamic "service_account" {
                    for_each = [1]
                    content {
                        email = google_service_account.other.email
                        scopes = ["cloud-platform"]
                    }
                }
            }"""
            },
            "vm",
            "service_account changed",
            id="dynamic-instance-account",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_secret_manager_secret_iam_member" "vm_jwt" {
                project = var.gcp_project_id
                secret_id = google_secret_manager_secret.jwt.secret_id
                role = "roles/secretmanager.secretAccessor"
                member = "serviceAccount:${google_service_account.vm.email}"
                condition {
                    title = "temporary"
                    expression = "true"
                }
            }"""
            },
            "vm_jwt",
            "condition: expected '<absent>'",
            id="changed-condition",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_cloud_identity_group_membership" "privileged" {
                group = "groups/privileged"
                preferred_member_key {
                    id = google_service_account.vm.email
                }
                roles {
                    name = "MEMBER"
                }
            }"""
            },
            "privileged",
            "extra IAM entry",
            id="group-membership",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_cloud_run_v2_service" "side" {
                template {
                    service_account = google_service_account.vm.email
                }
            }"""
            },
            "side",
            "outside the reviewed IAM inventory",
            id="other-workload-uses-vm-identity",
        ),
        pytest.param(
            {
                "main.tf": """locals {
                identities = { (google_service_account.vm.email) = true }
            }
            resource "google_cloud_run_v2_service" "keyed" {
                template {
                    service_account = keys(local.identities)[0]
                }
            }"""
            },
            "keyed",
            "outside the reviewed IAM inventory",
            id="vm-identity-in-local-map-key",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_cloud_run_v2_service" "derived" {
                template {
                    service_account = google_storage_hmac_key.artifacts[0].service_account_email
                }
            }"""
            },
            "derived",
            "attaches a service account outside the reviewed IAM inventory",
            id="resource-derived-identity",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_compute_instance" "second" {
                service_account {
                    email = google_service_account.vm.email
                    scopes = ["cloud-platform"]
                }
            }"""
            },
            "second",
            "extra compute instance entry",
            id="second-instance-with-vm-identity",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_compute_machine_image" "copy" {
                source_instance = google_compute_instance.vm["a"].self_link
            }"""
            },
            "google_compute_machine_image",
            "is not in the reviewed set",
            id="identity-inheriting-resource-type",
        ),
        pytest.param(
            {"main.tf": 'resource "google_service_account" "other" { account_id = "other" }'},
            "other",
            "extra service account entry",
            id="extra-service-account",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_compute_instance" "vm" {
                service_account {
                    email = google_service_account.vm.email
                    scopes = ["cloud-platform", "storage-rw"]
                }
            }"""
            },
            "vm",
            "service_account changed",
            id="changed-scopes",
        ),
        pytest.param(
            {
                "main.tf": """resource "google_secret_manager_secret_iam_member" "vm_jwt" {
                project = var.other_project
                secret_id = google_secret_manager_secret.jwt.secret_id
                role = "roles/secretmanager.secretAccessor"
                member = "serviceAccount:${google_service_account.vm.email}"
            }"""
            },
            "vm_jwt",
            "project: expected",
            id="different-project",
        ),
    ],
)
def test_checker_rejects_vm_service_account_widening(sources, entry, detail):
    documents = {path: hcl2.loads(text, serialization_options=HCL_OPTIONS) for path, text in sources.items()}
    errors = _check_module(documents)
    assert any(entry in error and detail in error and REVIEW_MESSAGE in error for error in errors), errors


@pytest.mark.parametrize(
    "overrides,detail",
    [
        pytest.param(
            {
                "locals.tf": """locals {
                targets = concat(var.secrets, ["extra-secret"])
                indirect = local.targets
            }"""
            },
            "local.targets'): changed definition entry",
            id="transitive-local-widened",
        ),
        pytest.param(
            {
                "variables.tf": """variable "secrets" { default = ["allowed-secret", "extra-secret"] }
                variable "project" { default = "example-project" }"""
            },
            "var.secrets'): changed definition entry",
            id="variable-default-widened",
        ),
        pytest.param(
            {
                "cloud-pg/extra.tf": """module "extra" {
                source = "../unreviewed"
                project = var.project
            }"""
            },
            "extra module call entry",
            id="extra-child-module-call",
        ),
        pytest.param(
            {
                "acl.tf": """resource "google_storage_bucket_access_control" "vm" {
                bucket = "other-bucket"
                role = "OWNER"
                entity = "user-${google_service_account.vm.email}"
            }"""
            },
            "extra IAM entry",
            id="bucket-acl-to-vm",
        ),
        pytest.param(
            {
                "cloud-pg/import.tf": """import {
                to = google_project_iam_member.imported
                id = "example-project roles/editor serviceAccount:vm@example.iam.gserviceaccount.com"
            }"""
            },
            "cloud-pg/import.tf: import blocks are not inventoried",
            id="import-in-child-directory",
        ),
        pytest.param(
            {
                "account.tf": """resource "google_service_account" "vm" {
                account_id = "different-vm"
                project = var.project
            }"""
            },
            "account_id: expected 'example-vm', actual 'different-vm'",
            id="changed-account-id",
        ),
        pytest.param(
            {
                "variables.tf": """variable "secrets" { default = ["allowed-secret"] }
                variable "project" { default = "different-project" }"""
            },
            "var.project'): changed definition entry",
            id="service-account-project-default-changed",
        ),
        pytest.param(
            {"locals.tf": "locals { indirect = local.missing }"},
            "undefined reference local.missing",
            id="undefined-local-fails-closed",
        ),
        pytest.param(
            {"extra.tf": 'locals { targets = ["extra-secret"] }'},
            "duplicate definition local.targets",
            id="duplicate-definition-fails-closed",
        ),
    ],
)
def test_checker_freezes_referenced_definitions_and_indirect_grants(overrides, detail):
    sources = {
        "main.tf": """resource "google_secret_manager_secret_iam_member" "runtime" {
            for_each = toset(local.indirect)
            project = var.project
            secret_id = each.value
            role = "roles/secretmanager.secretAccessor"
            member = "serviceAccount:${google_service_account.vm.email}"
        }""",
        "variables.tf": """variable "secrets" { default = ["allowed-secret"] }
            variable "project" { default = "example-project" }""",
        "locals.tf": """locals {
            targets = var.secrets
            indirect = local.targets
        }""",
        "account.tf": """resource "google_service_account" "vm" {
            account_id = "example-vm"
            project = var.project
        }""",
    }
    expected = {
        ("main.tf", "resource", "google_secret_manager_secret_iam_member", "runtime"): {
            "for_each": "${toset(local.indirect)}",
            "project": "${var.project}",
            "secret_id": "${each.value}",
            "role": "roles/secretmanager.secretAccessor",
            "member": "serviceAccount:${google_service_account.vm.email}",
        }
    }
    expected_definitions = {
        (".", "local.indirect"): "${local.targets}",
        (".", "local.targets"): "${var.secrets}",
        (".", "var.secrets"): {"default": ["allowed-secret"]},
        (".", "var.project"): {"default": "example-project"},
    }
    expected_service_accounts = {
        ("account.tf", "resource", "google_service_account", "vm"): {
            "account_id": "example-vm",
            "project": "${var.project}",
        }
    }
    for edits, accepted in (({}, True), (overrides, False)):
        documents = {
            path: hcl2.loads(text, serialization_options=HCL_OPTIONS) for path, text in (sources | edits).items()
        }
        errors = _check_module(
            documents,
            expected,
            expected_definitions=expected_definitions,
            expected_service_accounts=expected_service_accounts,
            expected_compute_instances={},
            expected_resource_types=None,
        )
        if accepted:
            assert errors == []
        else:
            assert any(detail in error and REVIEW_MESSAGE in error for error in errors), errors


@pytest.mark.parametrize("role", sorted(FORBIDDEN_ROLES))
def test_forbidden_roles_cannot_be_approved_by_updating_inventory(role):
    document = hcl2.loads(
        '''variable "vm_member" { default = local.vm_member }
        locals { vm_member = "serviceAccount:${google_service_account.vm.email}" }
        resource "google_project_iam_binding" "forbidden" {
            role = "'''
        + role
        + """"
            members = [var.vm_member]
        }""",
        serialization_options=HCL_OPTIONS,
    )
    key = ("main.tf", "resource", "google_project_iam_binding", "forbidden")
    expected = {key: {"role": role, "members": ["${var.vm_member}"]}}
    errors = _check_module({"main.tf": document}, expected)
    for source in ("expected", "actual"):
        assert any(f"{source} entry grants prohibited role {role}" in error for error in errors), errors


def test_module_loader_recurses_and_refuses_terraform_json(tmp_path):
    child = tmp_path / "cloud-pg"
    child.mkdir()
    (child / "extra.tf").write_text(
        'resource "google_service_account_key" "extra" { service_account_id = "another" }', encoding="utf-8"
    )
    documents = _load_module(tmp_path)
    errors = _check_module(documents)
    assert any("cloud-pg/extra.tf" in error and "extra IAM entry" in error for error in errors), errors
    (child / "extra.tf.json").write_text("{}", encoding="utf-8")
    with pytest.raises(AssertionError, match="unsupported Terraform JSON") as caught:
        _load_module(tmp_path)
    assert REVIEW_MESSAGE in str(caught.value)


@pytest.mark.parametrize(
    "source,before,after,detail",
    [
        pytest.param(
            "variables.tf",
            "runtime_secret_env = optional(map(string), {})",
            'runtime_secret_env = optional(map(string), {extra = "EXTRA_SECRET"})',
            "var.instance'): changed definition entry",
            id="optional-object-default-widened",
        ),
        pytest.param(
            "bucket.tf",
            "project = local.project",
            'project = "other-project"',
            "google_storage_bucket.artifacts'): changed definition entry",
            id="artifacts-bucket-project-changed",
        ),
        pytest.param(
            "secret.tf",
            "project = local.project",
            'project = "other-project"',
            "google_secret_manager_secret.jwt'): changed definition entry",
            id="secret-project-changed",
        ),
    ],
)
def test_checker_freezes_target_identities_and_object_type_defaults(source, before, after, detail):
    sources = {
        "variables.tf": """variable "instance" {
            type = object({
                name = string
                runtime_secret_env = optional(map(string), {})
            })
        }
        variable "project" { type = string }""",
        "locals.tf": """locals {
            project = var.project
            bucket_name = "${var.instance.name}-artifacts"
            secret_name = "${var.instance.name}-jwt"
        }""",
        "bucket.tf": """resource "google_storage_bucket" "artifacts" {
            name = local.bucket_name
            project = local.project
        }""",
        "secret.tf": """resource "google_secret_manager_secret" "jwt" {
            secret_id = local.secret_name
            project = local.project
        }""",
        "main.tf": """resource "google_storage_bucket_iam_member" "artifacts" {
            bucket = google_storage_bucket.artifacts.name
            role = "roles/storage.objectAdmin"
            member = "serviceAccount:${google_service_account.vm.email}"
        }
        resource "google_secret_manager_secret_iam_member" "jwt" {
            secret_id = google_secret_manager_secret.jwt.secret_id
            role = "roles/secretmanager.secretAccessor"
            member = "serviceAccount:${google_service_account.vm.email}"
        }
        resource "google_bigquery_dataset" "ungranted" { dataset_id = "private" }
        resource "google_bigquery_routine" "ungranted" {
            dataset_id = "private"
            routine_id = "constant"
            routine_type = "SCALAR_FUNCTION"
            definition_body = "1"
        }""",
    }
    expected = {
        ("main.tf", "resource", "google_storage_bucket_iam_member", "artifacts"): {
            "bucket": "${google_storage_bucket.artifacts.name}",
            "role": "roles/storage.objectAdmin",
            "member": "serviceAccount:${google_service_account.vm.email}",
        },
        ("main.tf", "resource", "google_secret_manager_secret_iam_member", "jwt"): {
            "secret_id": "${google_secret_manager_secret.jwt.secret_id}",
            "role": "roles/secretmanager.secretAccessor",
            "member": "serviceAccount:${google_service_account.vm.email}",
        },
    }
    expected_definitions = {
        (".", "google_storage_bucket.artifacts"): {"name": "${local.bucket_name}", "project": "${local.project}"},
        (".", "google_secret_manager_secret.jwt"): {"secret_id": "${local.secret_name}", "project": "${local.project}"},
        (".", "local.project"): "${var.project}",
        (".", "local.bucket_name"): "${var.instance.name}-artifacts",
        (".", "local.secret_name"): "${var.instance.name}-jwt",
        (".", "var.project"): {"type": "string"},
        (".", "var.instance"): {
            "type": "${object({name = string, runtime_secret_env = optional(map(string), {})})}",
        },
    }
    for replacement, accepted in ((before, True), (after, False)):
        documents = {
            path: hcl2.loads(
                text.replace(before, replacement) if path == source else text,
                serialization_options=HCL_OPTIONS,
            )
            for path, text in sources.items()
        }
        errors = _check_module(
            documents,
            expected=expected,
            expected_definitions=expected_definitions,
            expected_service_accounts={},
            expected_compute_instances={},
            expected_resource_types=None,
        )
        if accepted:
            assert errors == []
        else:
            assert any(detail in error and REVIEW_MESSAGE in error for error in errors), errors
