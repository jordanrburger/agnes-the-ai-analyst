from __future__ import annotations

import importlib.util
import json

import pytest

from connectors.google_drive.loader import (
    SERVICE_ACCOUNT_TOKEN_URI,
    ServiceAccountInvalid,
    google_drive_dependencies,
    parse_service_account,
)
from src.collection_sources import collection_sources_from_connections
from src.connection_specs import validate_connection_config

PRIVATE_KEY = "-----BEGIN PRIVATE KEY-----\nsupersecretmaterial\n-----END PRIVATE KEY-----\n"


def _key(**overrides) -> str:
    key = {
        "type": "service_account",
        "client_email": "reader@project.iam.gserviceaccount.com",
        "private_key": PRIVATE_KEY,
        "token_uri": SERVICE_ACCOUNT_TOKEN_URI,
    }
    return json.dumps({**key, **overrides})


def test_service_account_key_is_pinned_to_googles_token_endpoint_without_echoing_it_and_a_missing_package_names_its_extra(
    monkeypatch,
):
    assert parse_service_account(_key())["client_email"].startswith("reader@")
    for raw in (
        _key(token_uri="https://oauth2.googleapis.com/token/"),
        _key(token_uri="https://evil.example.com/token"),
        _key(type="authorized_user"),
        _key(private_key=""),
        "{not json" + PRIVATE_KEY,
    ):
        with pytest.raises(ServiceAccountInvalid) as caught:
            parse_service_account(raw)
        assert "supersecretmaterial" not in str(caught.value)
        assert "evil.example.com" not in str(caught.value)

    real = importlib.util.find_spec

    def without_langchain(name, *args, **kwargs):
        if name == "langchain_core":
            return None
        if name == "google.oauth2":
            raise ModuleNotFoundError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", without_langchain)
    available, message = google_drive_dependencies()
    assert not available
    assert "agnes[gdrive]" in message and "langchain_core" in message and "google.oauth2" in message


def test_drive_config_is_validated_normalized_and_names_its_collection_for_the_source_label():
    base = {"folder_id": "1AbC_dEf-123", "collection_id": "col_1"}
    assert validate_connection_config("google_drive", {**base, "sync": {"last_run_at": "x"}}) == {
        **base,
        "recursive": False,
    }
    for bad in (
        {**base, "folder_id": "x' or name contains 'y"},
        {**base, "schedule": "every 5m"},
        {**base, "schedule": "on_change"},
        {**base, "recursive": "yes"},
        {**base, "scopes": []},
        {**base, "private_key": PRIVATE_KEY},
    ):
        with pytest.raises(ValueError):
            validate_connection_config("google_drive", bad)
    assert validate_connection_config("google_drive", {**base, "schedule": "manual"})["schedule"] == "manual"

    described = collection_sources_from_connections(
        [{"id": "c1", "name": "Handbook", "source_type": "google_drive", "config": {**base, "folder_name": "HR"}}]
    )
    assert described["col_1"]["label"] == "Google Drive · Handbook · HR"
