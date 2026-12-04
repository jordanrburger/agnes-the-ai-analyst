from __future__ import annotations

import re
from dataclasses import dataclass
from ipaddress import ip_address
from typing import Any
from urllib.parse import quote, urlsplit

from authlib.integrations.httpx_client.utils import HTTPX_CLIENT_KWARGS

from app.instance_config import with_brand

ENTRA = "entra"
OKTA = "okta"
GENERIC = "generic"

PRESETS: tuple[str, ...] = (ENTRA, OKTA, GENERIC)

PROVIDER_TYPES: dict[str, str] = {ENTRA: "entra_oidc", OKTA: "okta_oidc", GENERIC: "generic_oidc"}
PRESET_BY_PROVIDER_TYPE: dict[str, str] = {v: k for k, v in PROVIDER_TYPES.items()}

SCOPES = "openid email profile"
CALLBACK_PATH = "/auth/sso/callback"

_ENTRA_DISCOVERY = "https://login.microsoftonline.com/{tenant}/v2.0/.well-known/openid-configuration"
_WELL_KNOWN = "/.well-known/openid-configuration"
_TENANT_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@dataclass(frozen=True)
class Preset:
    name: str
    label: str
    locator_field: str
    locator_label: str
    subject_claim: str
    realm_claim: str
    required_claims: tuple[str, ...]
    authorize_params: dict[str, str]
    app_type: str
    assignment_note: str


PRESET_INFO: dict[str, Preset] = {
    ENTRA: Preset(
        name=ENTRA,
        label="Microsoft Entra ID",
        locator_field="tenant_id",
        locator_label="Directory (tenant) ID",
        subject_claim="oid",
        realm_claim="tid",
        required_claims=("oid", "tid", "email or a mail-shaped preferred_username"),
        authorize_params={"prompt": "select_account"},
        app_type="Web",
        assignment_note=(
            "On the app's Enterprise Application set Properties -> Assignment required? to Yes "
            "and assign the intended users or groups; grant admin consent once for the organization."
        ),
    ),
    OKTA: Preset(
        name=OKTA,
        label="Okta",
        locator_field="issuer",
        locator_label="Issuer URL",
        subject_claim="sub",
        realm_claim="iss",
        required_claims=("sub", "iss", "aud", "email", "email_verified (true)", "name"),
        authorize_params={},
        app_type="OIDC - OpenID Connect, Web Application",
        assignment_note=(
            "Assign the app to the people or groups who should reach this instance; "
            "Okta refuses everyone else before the sign-in reaches {brand}."
        ),
    ),
    GENERIC: Preset(
        name=GENERIC,
        label="OpenID Connect",
        locator_field="issuer",
        locator_label="Issuer URL",
        subject_claim="sub",
        realm_claim="iss",
        required_claims=("sub", "iss", "aud", "email", "email_verified (true)", "name"),
        authorize_params={},
        app_type="Web (authorization code flow with a client secret)",
        assignment_note="Restrict the client to the people who should reach this instance, if the provider supports it.",
    ),
}


def preset_error(preset: str) -> str | None:
    if preset in PRESETS:
        return None
    return f"preset must be one of {', '.join(PRESETS)}"


def preset_of(cfg: dict[str, Any]) -> str:
    return PRESET_BY_PROVIDER_TYPE.get(str(cfg.get("provider_type") or ""), ENTRA)


def provider_type_of(preset: str) -> str:
    return PROVIDER_TYPES[preset]


def uses_issuer(preset: str) -> bool:
    return preset != ENTRA


def normalize_issuer(issuer: str | None) -> str:
    return (issuer or "").strip().rstrip("/")


def realm_ignores_case(provider_type: str) -> bool:
    return provider_type == PROVIDER_TYPES[ENTRA]


def normalize_realm(provider_type: str, realm: str | None) -> str:
    if realm_ignores_case(provider_type):
        return (realm or "").strip().lower()
    return normalize_issuer(realm)


def realm_error(provider_type: str, realm: str | None) -> str | None:
    if provider_type not in PRESET_BY_PROVIDER_TYPE:
        return f"provider type must be one of {', '.join(PROVIDER_TYPES.values())}"
    if realm_ignores_case(provider_type):
        if _TENANT_GUID.match(normalize_realm(provider_type, realm)):
            return None
        return f"{provider_type} needs the directory (tenant) ID, e.g. 00000000-0000-0000-0000-000000000000"
    return issuer_error(normalize_realm(provider_type, realm))


def issuer_error(issuer: str | None) -> str | None:
    value = (issuer or "").strip()
    if not value:
        return "issuer is required: the IdP's issuer URL, for example https://example.okta.com"
    if any(ch.isspace() for ch in value):
        return "issuer must not contain whitespace"
    parts = urlsplit(value)
    if parts.scheme != "https":
        return "issuer must be an absolute https:// URL"
    if parts.query or parts.fragment or value.endswith(("?", "#")):
        return "issuer must not carry a query string or fragment"
    if parts.username is not None or parts.password is not None:
        return "issuer must not carry credentials"
    host = parts.hostname or ""
    if not host:
        return "issuer must name a host"
    try:
        ip_address(host)
    except ValueError:
        pass
    else:
        return "issuer must be a host name, not an IP address"
    if _WELL_KNOWN in parts.path:
        return "issuer is the base URL, not the discovery document"
    return None


def issuer_host(issuer: str | None) -> str:
    return urlsplit(normalize_issuer(issuer)).netloc.lower()


def private_networks_mode(issuer: str | None) -> str:
    from app.instance_config import get_ssrf_allowed_hosts

    host = urlsplit(normalize_issuer(issuer)).hostname or ""
    return "allow" if host.lower() in get_ssrf_allowed_hosts() else "refuse"


_PRIVATE_DESTINATION = "issuer must not resolve to a private, loopback, link-local or reserved address"
_LOOPBACK_NAMES = frozenset({"localhost", "localhost.localdomain"})


def destination_error(issuer: str | None) -> str | None:
    from src.net.ssrf_safe_client import resolve_safe

    host = (urlsplit(normalize_issuer(issuer)).hostname or "").lower()
    if private_networks_mode(issuer) == "refuse" and (host in _LOOPBACK_NAMES or host.endswith(".localhost")):
        return _PRIVATE_DESTINATION
    ok, reason, _pinned = resolve_safe(
        normalize_issuer(issuer), https_only=True, private_networks=private_networks_mode(issuer)
    )
    if ok:
        return None
    if reason.startswith("dns_failure"):
        return "issuer host name does not resolve"
    return _PRIVATE_DESTINATION


_ENDPOINT_KEYS = ("authorization_endpoint", "token_endpoint", "jwks_uri")

_CLIENT_OPTION_KEYS = frozenset(HTTPX_CLIENT_KWARGS) | {
    "client_id",
    "client_secret",
    "token_endpoint_auth_method",
    "revocation_endpoint_auth_method",
    "scope",
    "redirect_uri",
    "token",
    "token_placement",
    "update_token",
    "leeway",
}


def metadata_error(document: dict[str, Any], cfg: dict[str, Any]) -> str | None:
    if not uses_issuer(preset_of(cfg)):
        return None
    published = normalize_issuer(str(document.get("issuer") or ""))
    if published != normalize_issuer(cfg.get("issuer")):
        return f"discovery document names issuer {published or '(none)'!r}, not the configured issuer"
    overrides = sorted(_CLIENT_OPTION_KEYS.intersection(document))
    if overrides:
        return f"discovery document sets HTTP client options {overrides}"
    for key in _ENDPOINT_KEYS:
        problem = endpoint_error(document, cfg, key)
        if problem:
            return problem
    return None


def endpoint_error(document: dict[str, Any], cfg: dict[str, Any], key: str) -> str | None:
    host = issuer_host(cfg.get("issuer"))
    value = str(document.get(key) or "")
    parts = urlsplit(value)
    if not value:
        return f"discovery document has no {key}"
    if parts.scheme != "https":
        return f"{key} must be an https:// URL, got {value!r}"
    if parts.netloc.lower() != host:
        return f"{key} is on {parts.netloc!r}, not on the issuer host {host!r}"
    return None


def discovery_url(cfg: dict[str, Any]) -> str:
    preset = preset_of(cfg)
    if preset == ENTRA:
        return _ENTRA_DISCOVERY.format(tenant=quote(str(cfg.get("tenant_id") or "").strip(), safe=""))
    return normalize_issuer(cfg.get("issuer")) + _WELL_KNOWN


def locator(cfg: dict[str, Any]) -> str:
    if preset_of(cfg) == ENTRA:
        return str(cfg.get("tenant_id") or "")
    return normalize_issuer(cfg.get("issuer"))


def authorize_params(cfg: dict[str, Any]) -> dict[str, str]:
    return dict(PRESET_INFO[preset_of(cfg)].authorize_params)


def idp_registration(preset: str, redirect_uri: str) -> dict[str, Any]:
    info = PRESET_INFO[preset]
    return {
        "preset": preset,
        "label": info.label,
        "app_type": info.app_type,
        "redirect_uri": redirect_uri,
        "scopes": SCOPES,
        "subject_claim": info.subject_claim,
        "realm_claim": info.realm_claim,
        "required_claims": list(info.required_claims),
        "assignment": with_brand(info.assignment_note),
        "admin_enters": info.locator_label + ", client ID, client secret, allowed email domains",
    }
