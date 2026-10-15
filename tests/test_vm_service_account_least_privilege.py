import re
from pathlib import Path

import pytest

MODULE = Path("infra/modules/customer-instance")
MAIN_TF = MODULE / "main.tf"
VM_SA = "google_service_account.vm"
ALLOWED_GRANTS = {
    ("google_secret_manager_secret_iam_member", "roles/secretmanager.secretAccessor"),
    ("google_storage_bucket_iam_member", "roles/storage.objectAdmin"),
    ("google_project_iam_member", "roles/logging.logWriter"),
    ("google_project_iam_member", "roles/monitoring.metricWriter"),
    ("google_storage_hmac_key", None),
}
FORBIDDEN_ROLES = {
    "roles/iam.serviceAccountTokenCreator",
    "roles/iam.serviceAccountUser",
    "roles/owner",
    "roles/editor",
}
REVIEW_MESSAGE = (
    "a new grant to the VM service account needs a security review; update the "
    "allowlist in this test and the decision in "
    "agnes-fleet docs/decisions/identities-and-fleet-infra.md"
)


def _resource_blocks(text):
    header = re.compile(r'resource\s+"([^"]+)"\s+"([^"]+)"\s*\{')
    for match in header.finditer(text):
        depth = 1
        index = match.end()
        while index < len(text) and depth:
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
            index += 1
        if depth:
            raise ValueError(f"Unclosed resource block {match.group(1)}.{match.group(2)}")
        yield match.group(1), match.group(2), text[match.end() : index - 1]


def _balanced_block(text, opening_index):
    depth = 1
    index = opening_index + 1
    while index < len(text) and depth:
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
        index += 1
    if depth:
        raise ValueError("Unclosed nested block")
    return text[opening_index + 1 : index - 1]


def _check_module(text):
    errors = []
    resources = list(_resource_blocks(text))
    for resource_type, name, body in resources:
        roles = re.findall(r'\brole\s*=\s*"([^"]+)"', body)
        references_vm_sa = VM_SA in body
        if references_vm_sa and any(role in FORBIDDEN_ROLES for role in roles):
            errors.append(f"{resource_type}.{name} grants a prohibited role")
        if (
            references_vm_sa
            and not (resource_type == "google_service_account" and name == "vm")
            and not (resource_type == "google_compute_instance" and name == "vm")
        ):
            role = roles[0] if roles else None
            if (resource_type, role) not in ALLOWED_GRANTS:
                errors.append(f"{resource_type}.{name} has an unapproved VM service account grant")
            if (
                role == "roles/secretmanager.secretAccessor"
                and resource_type != "google_secret_manager_secret_iam_member"
            ):
                errors.append("secretAccessor must be granted only by secret-level IAM members")
            if role == "roles/storage.objectAdmin":
                if resource_type != "google_storage_bucket_iam_member":
                    errors.append("objectAdmin must be granted only by a bucket-level IAM member")
                if not re.search(r"bucket\s*=\s*google_storage_bucket\.artifacts(?:\[\d+\])?\.name", body):
                    errors.append("objectAdmin must target the artifacts bucket")
            if role in {"roles/logging.logWriter", "roles/monitoring.metricWriter"}:
                if resource_type != "google_project_iam_member":
                    errors.append(f"{role} must use a project IAM member")
                if not re.search(r"count\s*=\s*var\.enable_gcp_logging\s*\?\s*1\s*:\s*0", body):
                    errors.append(f"{role} must be gated by enable_gcp_logging")
    instance = next(
        (
            body
            for resource_type, name, body in resources
            if resource_type == "google_compute_instance" and name == "vm"
        ),
        None,
    )
    if instance is None:
        errors.append("google_compute_instance.vm is missing")
    else:
        service_account = re.search(r"\bservice_account\s*\{", instance)
        if service_account is None:
            errors.append("google_compute_instance.vm service_account block is missing")
        else:
            account_block = _balanced_block(instance, service_account.end() - 1)
            if not re.search(r'\bscopes\s*=\s*\[\s*"cloud-platform"\s*\]', account_block):
                errors.append('VM service account scopes must be exactly ["cloud-platform"]')
            scopes = re.search(r"\bscopes\s*=\s*\[([^]]*)\]", account_block)
            if scopes and re.sub(r"\s+", "", scopes.group(1)) != '"cloud-platform"':
                errors.append('VM service account scopes must be exactly ["cloud-platform"]')
    return errors


def test_vm_service_account_iam_is_explicitly_allowlisted():
    errors = _check_module(MAIN_TF.read_text())
    assert not errors, f"{'; '.join(errors)}; {REVIEW_MESSAGE}"


@pytest.mark.parametrize(
    "snippet,expected",
    [
        (
            'resource "google_project_iam_member" "wide_secret" { role = "roles/secretmanager.secretAccessor" member = "serviceAccount:google_service_account.vm.email" }',
            "secretAccessor must be granted only by secret-level IAM members",
        ),
        (
            'resource "google_project_iam_member" "wide_editor" { role = "roles/editor" member = "serviceAccount:google_service_account.vm.email" }',
            "prohibited role",
        ),
        (
            'resource "google_storage_bucket_iam_member" "wrong_bucket" { role = "roles/storage.objectAdmin" bucket = google_storage_bucket.other.name member = "serviceAccount:google_service_account.vm.email" }',
            "objectAdmin must target the artifacts bucket",
        ),
        (
            'resource "google_compute_instance" "vm" { service_account { email = google_service_account.vm.email scopes = ["https://www.googleapis.com/auth/devstorage.read_only"] } }',
            'scopes must be exactly ["cloud-platform"]',
        ),
    ],
)
def test_checker_rejects_vm_service_account_widening(snippet, expected):
    assert any(expected in error for error in _check_module(snippet)), REVIEW_MESSAGE
