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
REFERENCES = re.compile(r"\b(?:local|var|data\.google_iam_policy)\.[\w-]+")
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
    "toset(keys(var.runtime_secret_env_multiline)), "
    "toset(var.runtime_secrets), local.dispatcher_secrets, "
    "local.kai_agent_secrets, local.per_instance_oauth_secrets)) : toset([])}",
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
    (".", "local.per_instance_oauth_secrets"): "${toset(flatten([for k, v in local.per_vm_oauth : [v.id, v.secret]]))}",
    (".", "local.per_vm_oauth"): '${var.oauth_secret_name_template == "" ? {} : {for inst in '
    "local.all_instances : inst.name => {id = "
    'replace(replace(replace(var.oauth_secret_name_template, "{kind}", "id"), '
    '"{role}", inst.role), "{name}", inst.name), secret = '
    'replace(replace(replace(var.oauth_secret_name_template, "{kind}", '
    '"secret"), "{role}", inst.role), "{name}", inst.name)}}}',
    (".", "local.per_vm_runtime_secret_env_keys"): "${setsubtract(toset(flatten([for inst in "
    "local.all_instances : keys(inst.runtime_secret_env)])), "
    "setunion(toset(keys(var.runtime_secret_env)), "
    "toset(keys(var.runtime_secret_env_multiline)), "
    "toset(var.runtime_secrets), local.dispatcher_secrets, "
    "local.kai_agent_secrets, "
    "local.per_instance_oauth_secrets, "
    "local.datadog_secrets))}",
    (".", "local.runtime_secret_env_effective"): "${merge(var.runtime_secret_env, local.artifacts_secret_env)}",
    (".", "var.artifacts_enabled"): {"default": False},
    (".", "var.artifacts_store_backend"): {"default": "s3"},
    (".", "var.customer_name"): {},
    (".", "var.datadog_api_key_secret"): {"default": ""},
    (".", "var.dev_instances"): {"default": []},
    (".", "var.dispatcher_key_secret"): {"default": ""},
    (".", "var.dispatcher_vertex_sa_secret"): {"default": ""},
    (".", "var.enable_datadog"): {"default": False},
    (".", "var.enable_gcp_logging"): {"default": True},
    (".", "var.gcp_project_id"): {},
    (".", "var.kai_agent_jwt_secret"): {"default": ""},
    (".", "var.oauth_secret_name_template"): {"default": ""},
    (".", "var.prod_instance"): {},
    (".", "var.runtime_secret_env"): {"default": {}},
    (".", "var.runtime_secret_env_multiline"): {"default": {}},
    (".", "var.runtime_secrets"): {"default": ["keboola-storage-token"]},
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
    unsupported = sorted(path.relative_to(directory).as_posix() for path in directory.rglob("*.tf.json"))
    assert not unsupported, f"unsupported Terraform JSON files: {unsupported}; {REVIEW_MESSAGE}"
    documents = {}
    for path in sorted(directory.rglob("*.tf")):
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


def _iam_relevant(kind, block_type):
    if kind == "data":
        return block_type == "google_iam_policy"
    return fnmatchcase(block_type, "google_*_iam_*") or block_type in {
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
            (f"var.{name}", {"default": body["default"]} if "default" in body else {})
            for block in document.get("variable", [])
            for name, body in block.items()
        )
        entries.extend(
            (f"data.{block_type}.{name}", body)
            for (block_path, kind, block_type, name), body in _blocks({path: document})
            if kind == "data" and block_type == "google_iam_policy"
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


def _strings(value, definitions, seen=frozenset()):
    if isinstance(value, dict):
        for item in value.values():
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
):
    errors = []
    inventory = {}
    service_accounts = {}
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
        if _iam_relevant(kind, block_type):
            if key in inventory:
                errors.append(f"{key}: duplicate IAM entry")
            inventory[key] = _normalize(body)
        if kind == "resource" and block_type == "google_service_account":
            if key in service_accounts:
                errors.append(f"{key}: duplicate service account")
            service_accounts[key] = _normalize({attr: body[attr] for attr in REACH_ATTRIBUTES if attr in body})
        if kind == "resource" and block_type == "google_compute_instance":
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
