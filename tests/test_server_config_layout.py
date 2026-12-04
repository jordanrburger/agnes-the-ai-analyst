from __future__ import annotations

import pytest
import yaml

from app.api import admin
from app.api.server_config_layout import AREAS, CARDS, FIELDS, card_shown, only_when
from app.api.server_config_settings import ServerConfigUpdateResponse
from app.instance_config import get_value, reset_cache
from app.secrets import _state_dir
from src.artifacts import search_preset
from src.artifacts.search_models import endpoint_embeddings_config, reranker_config

SETTINGS_URL = "/api/admin/server-config/settings"


def _auth(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _settings(seeded_app) -> dict[str, dict]:
    response = seeded_app["client"].get(SETTINGS_URL, headers=_auth(seeded_app))
    assert response.status_code == 200, response.text
    return {row["key"]: row for row in response.json()["settings"]}


def _registry_leaf_keys() -> set[str]:
    keys: set[str] = set()

    def walk(prefix: list[str], fields: dict) -> None:
        for name, spec in fields.items():
            here = [*prefix, name]
            if spec.get("kind") == "object" and isinstance(spec.get("fields"), dict):
                walk(here, spec["fields"])
            else:
                keys.add(".".join(here))

    for section, fields in admin._known_fields_resolved().items():
        walk([section], fields)
    return keys


def _write_overlay(data: dict) -> None:
    path = _state_dir() / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data))
    reset_cache()


def test_every_registry_leaf_has_a_layout_entry():
    missing = sorted(_registry_leaf_keys() - set(FIELDS))
    assert not missing, f"registry leaves without a FIELDS entry in server_config_layout.py: {missing}"


def test_layout_entries_point_at_real_areas_and_groups():
    area_ids = {area["id"] for area in AREAS}
    assert len(area_ids) == len(AREAS)
    for key, meta in FIELDS.items():
        assert meta["area"] in area_ids, key
        assert meta["group"].strip(), key
        assert meta["tier"] in ("basic", "advanced"), key
        assert meta["label"].strip(), key
        if "option_labels" in meta:
            assert all(len(v) == 2 for v in meta["option_labels"].values()), key


def test_essentials_are_ordered_uniquely_and_carry_a_control():
    orders = [meta["essential"] for meta in FIELDS.values() if "essential" in meta]
    assert len(orders) == len(set(orders))
    for key, meta in FIELDS.items():
        if "essential" in meta:
            assert meta.get("control"), key


def test_only_when_rules_name_a_real_visible_switch():
    for key in FIELDS:
        rule = only_when(key)
        if rule is None:
            continue
        controller = FIELDS[rule["key"]]
        assert rule["key"] != key
        assert rule["values"], key
        assert not controller.get("hidden"), key
        assert only_when(rule["key"]) is None, f"{rule['key']} is itself folded"


def test_only_when_reaches_the_settings_response(seeded_app):
    rows = _settings(seeded_app)
    assert rows["ai.vertex.project_id"]["only_when"] == {"key": "ai.provider", "values": ["vertex"]}
    assert rows["voice.model"]["only_when"] == {"key": "voice.enabled", "values": [True]}
    assert rows["voice.enabled"]["only_when"] is None
    assert rows["ai.provider"]["only_when"] is None


def test_cards_point_at_real_areas():
    area_ids = {area["id"] for area in AREAS}
    for card in CARDS:
        assert card["area"] in area_ids, card["card_id"]
        assert card["group"].strip(), card["card_id"]


def test_settings_requires_auth_and_admin(seeded_app):
    client = seeded_app["client"]
    assert client.get(SETTINGS_URL).status_code == 401
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.get(SETTINGS_URL, headers=analyst).status_code == 403


def test_settings_returns_every_shown_layout_entry_and_registry_leaf(seeded_app):
    rows = _settings(seeded_app)
    hidden = {key for key, meta in FIELDS.items() if meta.get("hidden")}
    assert set(rows) == set(FIELDS) - hidden
    assert _registry_leaf_keys() - hidden <= set(rows)


def test_host_memory_reserve_round_trips_settings_and_overlay_export(seeded_app):
    client = seeded_app["client"]
    auth = _auth(seeded_app)
    value = 4 * 1024**3
    sections = {"data_apps": {"host_memory_reserve_bytes": value}}
    response = client.post("/api/admin/server-config", headers=auth, json={"sections": sections})
    assert response.status_code == 200, response.text
    assert response.json()["restart_required"] is False
    row = _settings(seeded_app)["data_apps.host_memory_reserve_bytes"]
    assert row["value"] == value
    assert row["locked"] is False
    response = client.get("/api/admin/server-config/overlay", headers=auth)
    assert response.status_code == 200, response.text
    assert response.json()["sections"]["data_apps"]["host_memory_reserve_bytes"] == value
    response = client.post("/api/admin/server-config", headers=auth, json={"sections": response.json()["sections"]})
    assert response.status_code == 200, response.text
    assert _settings(seeded_app)["data_apps.host_memory_reserve_bytes"]["value"] == value


def test_hidden_settings_say_why_and_never_lead_an_area():
    for key, meta in FIELDS.items():
        if "hidden" in meta:
            assert meta["hidden"] in {"duplicate", "locked", "internal", "unused", "tuning"}, key
            assert "essential" not in meta, key


def test_operator_settings_sit_in_the_operator_area():
    operator_areas = {a["id"] for a in AREAS if a["operator"]}
    assert FIELDS["wallet.request_timeout_seconds"]["area"] in operator_areas
    assert FIELDS["features.agent_run_cancel"]["area"] in operator_areas


def test_settings_cards_carry_a_link(seeded_app):
    body = seeded_app["client"].get(SETTINGS_URL, headers=_auth(seeded_app)).json()
    assert [c["card_id"] for c in body["cards"]] == [c["card_id"] for c in CARDS if card_shown(c["card_id"])]
    for card in body["cards"]:
        assert card["href"].startswith(("/admin/server-config/", "/admin/initial-workspace"))
    assert [a["id"] for a in body["areas"]] == [a["id"] for a in AREAS]
    assert "categories" not in body
    for card in body["cards"]:
        assert {"area", "group"} <= set(card)


def test_settings_never_leak_secret_values(seeded_app):
    _write_overlay(
        {
            "auth": {"keboola": {"client_secret": "LITERAL-SECRET-VALUE-1"}},
            "ai": {"api_key": "LITERAL-SECRET-VALUE-2"},
        }
    )
    response = seeded_app["client"].get(SETTINGS_URL, headers=_auth(seeded_app))
    assert response.status_code == 200
    assert "LITERAL-SECRET-VALUE" not in response.text
    rows = {row["key"]: row for row in response.json()["settings"]}
    for key in ("auth.keboola.client_secret", "ai.api_key"):
        assert rows[key]["kind"] == "secret"
        assert rows[key]["value"] is None
        assert rows[key]["secret_set"] is True


def test_env_variable_names_are_shown_not_masked(seeded_app):
    _write_overlay({"data_source": {"snowflake": {"token_env": "SNOWFLAKE_PASSWORD_PROD"}}})
    rows = _settings(seeded_app)
    assert rows["data_source.snowflake.token_env"]["value"] == "SNOWFLAKE_PASSWORD_PROD"
    assert rows["data_source.snowflake.private_key_env"]["value"] == "SNOWFLAKE_PRIVATE_KEY"


def test_env_leaf_never_shows_a_credential(seeded_app, monkeypatch, tmp_path):
    _write_overlay({"data_source": {"snowflake": {"token_env": "sk-live-abc123def456"}}})
    assert _settings(seeded_app)["data_source.snowflake.token_env"]["value"] != "sk-live-abc123def456"
    monkeypatch.setenv("SNOWFLAKE_SECRET_FOR_TEST", "AKIAIOSFODNN7EXAMPLE")
    _write_overlay({"data_source": {"snowflake": {"token_env": "${SNOWFLAKE_SECRET_FOR_TEST}"}}})
    response = seeded_app["client"].get(SETTINGS_URL, headers=_auth(seeded_app))
    assert "AKIAIOSFODNN7EXAMPLE" not in response.text
    rows = {row["key"]: row for row in response.json()["settings"]}
    assert rows["data_source.snowflake.token_env"]["value"] == "${SNOWFLAKE_SECRET_FOR_TEST}"
    config_dir = tmp_path / "static-config"
    config_dir.mkdir()
    (config_dir / "instance.yaml").write_text(
        "data_source:\n  snowflake:\n    token_env: ${SNOWFLAKE_SECRET_FOR_TEST}\n"
    )
    monkeypatch.setattr("config.loader.CONFIG_DIR", config_dir)
    _write_overlay({})
    response = seeded_app["client"].get(SETTINGS_URL, headers=_auth(seeded_app))
    assert "AKIAIOSFODNN7EXAMPLE" not in response.text
    rows = {row["key"]: row for row in response.json()["settings"]}
    assert rows["data_source.snowflake.token_env"]["value"] == "${SNOWFLAKE_SECRET_FOR_TEST}"


def test_secret_not_stored_reports_secret_set_false(seeded_app):
    _write_overlay({})
    assert _settings(seeded_app)["auth.keboola.client_secret"]["secret_set"] is False


def test_overlay_key_reports_source_changed(seeded_app):
    _write_overlay({"features": {"news_enabled": True}})
    row = _settings(seeded_app)["features.news_enabled"]
    assert row["source"] == "changed"
    assert row["value"] is True
    assert row["path"] == ["news_enabled"]
    assert row["section"] == "features"


def test_unset_key_reports_source_default(seeded_app):
    _write_overlay({})
    row = _settings(seeded_app)["features.news_enabled"]
    assert row["source"] == "default"
    assert row["locked"] is False


def test_env_pinned_endpoint_leaf_is_locked(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_ENDPOINT_LOCKS", "observability.otlp.endpoint=https://pinned.example")
    reset_cache()
    row = _settings(seeded_app)["observability.otlp.endpoint"]
    assert row["source"] == "env"
    assert row["locked"] is True
    assert row["env_var"] == "AGNES_CONFIG_ENDPOINT_LOCKS"
    assert row["lock_reason"]
    assert row["value"] == "https://pinned.example"


def test_env_pinned_switch_is_locked(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "1")
    row = _settings(seeded_app)["sharepoint.enabled"]
    assert row["source"] == "env"
    assert row["locked"] is True
    assert row["env_var"] == "AGNES_SHAREPOINT_ENABLED"
    assert row["value"] is True
    assert row["kind"] == "toggle"


def test_env_pinned_email_sender_is_locked(seeded_app, monkeypatch):
    monkeypatch.delenv("SMTP_FROM", raising=False)
    monkeypatch.setenv("EMAIL_FROM_ADDRESS", "ops@example.com")
    row = _settings(seeded_app)["email.from_address"]
    assert row["source"] == "env"
    assert row["locked"] is True
    assert row["env_var"] == "EMAIL_FROM_ADDRESS"
    assert row["value"] == "ops@example.com"


def test_email_sender_is_editable_without_an_env_pin(seeded_app, monkeypatch):
    monkeypatch.delenv("SMTP_FROM", raising=False)
    monkeypatch.delenv("EMAIL_FROM_ADDRESS", raising=False)
    assert _settings(seeded_app)["email.from_address"]["locked"] is False


def test_auth_leaf_and_danger_field_need_confirmation(seeded_app):
    rows = _settings(seeded_app)
    assert rows["auth.allowed_domain"]["needs_confirmation"] is True
    assert rows["server.public_url"]["needs_confirmation"] is True
    assert rows["instance.logo_svg"]["needs_confirmation"] is True
    assert rows["instance.name"]["needs_confirmation"] is False


def test_effect_matches_the_save_classification(seeded_app):
    rows = _settings(seeded_app)
    assert rows["instance.name"]["effect"] == "live"
    assert rows["auth.allowed_domain"]["effect"] == "restart"
    assert rows["chat.enabled"]["effect"] == admin._effect_for_section("chat", {"enabled": True})


def test_wildcard_and_unregistered_keys_get_sensible_kinds(seeded_app):
    rows = _settings(seeded_app)
    assert rows["theme.*"]["kind"] == "readonly"
    assert rows["theme.*"]["locked"] is True
    assert rows["auth.providers"]["kind"] == "list"
    assert rows["ai.provider"]["kind"] == "select"
    assert rows["ai.provider"]["options"]
    assert rows["email.from_address"]["kind"] == "text"


def test_select_options_are_plain_strings(seeded_app):
    for row in _settings(seeded_app).values():
        if row["kind"] == "select":
            assert row["options"], row["key"]
            assert all(isinstance(option, str) for option in row["options"]), row["key"]
        else:
            assert row["options"] is None, row["key"]


def test_save_response_model_matches_the_real_response(seeded_app):
    response = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"instance": {"name": "Layout Test Instance"}}},
        headers=_auth(seeded_app),
    )
    assert response.status_code == 200, response.text
    parsed = ServerConfigUpdateResponse.model_validate(response.json())
    assert parsed.model_dump() == response.json()
    assert parsed.sections_effect == {"instance": "live"}
    assert parsed.restart_required is False


def test_settings_mask_any_value_whose_key_looks_like_a_credential():
    from app.api.server_config_settings import _safe_value

    assert _safe_value("text", "abc123", "client_secret") != "abc123"
    assert _safe_value("text", "${KEBOOLA_TOKEN}", "token_env") != "${KEBOOLA_TOKEN}"
    assert _safe_value("text", "Acme", "name") == "Acme"
    assert _safe_value("secret", "abc", "anything") is None


def test_reset_goes_back_to_the_default_when_the_config_file_is_silent(seeded_app, monkeypatch):
    monkeypatch.setattr("app.api.server_config_settings._load_static_config", dict)
    _write_overlay({"features": {"news_enabled": True}})
    row = _settings(seeded_app)["features.news_enabled"]
    assert row["overridden"] is True
    assert row["reset_source"] == "default"
    assert row["reset_value"] == row["default"]


def test_reset_goes_back_to_the_config_file_value_when_it_sets_one(seeded_app, monkeypatch):
    monkeypatch.setattr(
        "app.api.server_config_settings._load_static_config",
        lambda: {"instance": {"name": "From the file"}},
    )
    _write_overlay({"instance": {"name": "From the page"}})
    row = _settings(seeded_app)["instance.name"]
    assert row["overridden"] is True
    assert row["reset_source"] == "config_file"
    assert row["reset_value"] == "From the file"


def test_reset_reads_a_renamed_static_key_as_the_new_name(seeded_app, monkeypatch, tmp_path):
    (tmp_path / "instance.yaml").write_text("features:\n  artifact_collection_reader: true\n")
    monkeypatch.setattr("config.loader.CONFIG_DIR", tmp_path)
    _write_overlay({"features": {"artifact_space_reader": False}})
    row = _settings(seeded_app)["features.artifact_space_reader"]
    assert row["reset_source"] == "config_file"
    assert row["reset_value"] is True


def test_needs_confirmation_matches_the_servers_danger_rules(seeded_app):
    for key, row in _settings(seeded_app).items():
        section, path = row["section"], row["path"]
        expected = section in admin._DANGER_SECTIONS or (
            bool(path) and path[0] in admin._DANGER_FIELDS.get(section, ())
        )
        assert row["needs_confirmation"] is expected, key


def test_settings_carry_area_group_and_presentation_hints(seeded_app):
    rows = _settings(seeded_app)
    name = rows["instance.name"]
    assert (name["area"], name["group"]) == (FIELDS["instance.name"]["area"], FIELDS["instance.name"]["group"])
    assert name["essential"] == FIELDS["instance.name"]["essential"]
    assert name["control"] == "text"
    assert rows["ai.provider"]["option_labels"]["anthropic"][0] == "Anthropic"
    assert all("category" not in row and "subgroup" not in row for row in rows.values())
    assert any(row["essential"] is None and row["control"] is None for row in rows.values())


def test_operator_area_lists_its_own_groups_before_moved_ones_in_menu_order(seeded_app):
    body = seeded_app["client"].get(SETTINGS_URL, headers=_auth(seeded_app)).json()
    groups = list(dict.fromkeys(s["group"] for s in body["settings"] if s["area"] == "server"))
    area_names = [a["name"] for a in AREAS]
    moved = [g for g in groups if g in area_names]
    assert groups[: len(groups) - len(moved)] == [g for g in groups if g not in area_names]
    assert moved == sorted(moved, key=area_names.index)


def test_people_group_lists_offer_each_group_by_its_exact_name(seeded_app):
    from src.repositories import user_groups_repo

    groups = user_groups_repo()
    group = groups.create(name="Payroll Leads W12", description="Mixed case", created_by="test")
    try:
        rows = _settings(seeded_app)
        for key in ("people.unlisted_groups", "people.hidden_groups"):
            labels = rows[key]["option_labels"] or {}
            assert labels.get("Payroll Leads W12", [None])[0] == "Payroll Leads W12", key
            assert "payroll leads w12" not in labels, key
    finally:
        groups.delete(group["id"])


def test_people_group_lists_recognise_a_stored_group_id(seeded_app):
    from app.api.server_config_settings import _with_stored_group_ids
    from src.repositories import user_groups_repo

    groups = user_groups_repo()
    group = groups.create(name="Payroll Leads W12b", description="By id", created_by="test")
    try:
        labels = _with_stored_group_ids({"Other": ["Other", ""]}, [group["id"], "nope"])
        assert labels[group["id"]][0] == "Payroll Leads W12b"
        assert "nope" not in labels
    finally:
        groups.delete(group["id"])


def test_directory_sync_settings_are_shown_with_the_people_switch():
    for key in ("directory.sync.enabled", "directory.sync.departure_grace_days", "directory.sources"):
        assert only_when(key) == {"key": "features.people", "values": [True]}


def test_apps_per_person_is_saved_from_admin_and_bounded(seeded_app):
    client = seeded_app["client"]
    auth = _auth(seeded_app)
    sections = {"data_apps": {"max_apps_per_user": 20}}
    response = client.post("/api/admin/server-config", headers=auth, json={"sections": sections})
    assert response.status_code == 200, response.text
    assert response.json()["restart_required"] is False
    assert _settings(seeded_app)["data_apps.max_apps_per_user"]["value"] == 20
    from app.api.data_apps import _effective_config

    assert _effective_config()["max_apps_per_user"] == 20
    sections = {"data_apps": {"max_apps_per_user": 0}}
    response = client.post("/api/admin/server-config", headers=auth, json={"sections": sections})
    assert response.status_code == 422


def test_owner_sleep_limits_are_saved_from_admin_and_bounded(seeded_app):
    client = seeded_app["client"]
    auth = _auth(seeded_app)
    sections = {"data_apps": {"max_idle_timeout_s": 7200}, "features": {"data_app_owner_pause": False}}
    response = client.post("/api/admin/server-config", headers=auth, json={"sections": sections})
    assert response.status_code == 200, response.text
    assert response.json()["restart_required"] is False
    settings = _settings(seeded_app)
    assert settings["data_apps.max_idle_timeout_s"]["value"] == 7200
    assert settings["features.data_app_owner_pause"]["value"] is False
    for bad in (59, 172801):
        sections = {"data_apps": {"max_idle_timeout_s": bad}}
        response = client.post("/api/admin/server-config", headers=auth, json={"sections": sections})
        assert response.status_code == 422, bad


_SEARCH_MODEL = "search.embeddings.builtin_model"
_PRESET = {
    "embeddings_url": "https://gpu.example.com/v1/embeddings",
    "embeddings_model": "example/embed",
    "dimensions": 768,
    "reranker_url": "https://gpu.example.com/v1/rerank",
    "reranker_model": "example/rerank",
    "reranker_prompt_template": "qwen3",
}


def _choose_search_model(seeded_app, value):
    sections = {"search": {"embeddings": {"builtin_model": value}}}
    return seeded_app["client"].post("/api/admin/server-config", headers=_auth(seeded_app), json={"sections": sections})


@pytest.mark.parametrize(
    ("overlay", "reason"),
    [
        ({"search": {"keboola_gpu": _PRESET}}, search_preset.NOT_SWITCHED_ON),
        ({"features": {"keboola_gpu_search": True}}, search_preset.NOT_SET_UP),
        (
            {
                "features": {"keboola_gpu_search": True},
                "search": {"keboola_gpu": {**_PRESET, "reranker_model": ""}},
            },
            search_preset.NOT_SET_UP,
        ),
    ],
)
def test_keboola_gpu_is_greyed_out_and_refused_without_the_switch_or_the_preset(seeded_app, overlay, reason):
    _write_overlay(overlay)
    row = _settings(seeded_app)[_SEARCH_MODEL]
    assert row["unavailable_options"] == {"keboola-gpu": reason}
    assert row["value"] != "keboola-gpu"
    response = _choose_search_model(seeded_app, "keboola-gpu")
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"error": "search_model_unavailable", "message": reason}
    assert yaml.safe_load((_state_dir() / "instance.yaml").read_text()) == overlay


def test_keboola_gpu_fills_the_endpoint_and_a_built_in_model_empties_it(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gpu.example.com:443")
    client, auth = seeded_app["client"], _auth(seeded_app)

    def save(sections):
        response = client.post("/api/admin/server-config", headers=auth, json={"sections": sections})
        assert response.status_code == 200, response.text

    without_reranker = {**_PRESET, "reranker_url": "", "reranker_model": ""}
    old_reranker = {"url": "https://gpu.example.com/old/rerank", "model": "old/rerank", "provider": "models-box"}
    moved_reranker = {**_PRESET, "reranker_model": "example/rerank-2"}
    _write_overlay(
        {
            "features": {"keboola_gpu_search": True},
            "ai": {
                "providers": {
                    "models-box": {"provider": "openai_compat", "base_url": "https://gpu.example.com/v1", "models": []}
                }
            },
            "search": {
                "keboola_gpu": without_reranker,
                "embeddings": {"builtin_model": "bge-m3", "dimensions": 384},
                "reranker": old_reranker,
            },
        }
    )
    save({"search": {"embeddings": {"builtin_model": "keboola-gpu"}}})
    assert reranker_config() is None
    assert not get_value("search", "reranker", "provider")

    save({"search": {"keboola_gpu": {**without_reranker, "dimensions": None}}})
    save({"search": {"embeddings": {"builtin_model": "keboola-gpu"}}})
    assert endpoint_embeddings_config().dimensions == 1024

    save({"search": {"keboola_gpu": _PRESET}})
    save({"search": {"embeddings": {"builtin_model": "keboola-gpu"}}})
    row = _settings(seeded_app)[_SEARCH_MODEL]
    assert (row["value"], row["unavailable_options"]) == ("keboola-gpu", None)
    assert get_value("search", "embeddings", "builtin_model") == "bge-m3"
    embeddings, reranker = endpoint_embeddings_config(), reranker_config()
    assert (embeddings.url, embeddings.model, embeddings.dimensions) == (
        _PRESET["embeddings_url"],
        "example/embed",
        768,
    )
    assert (reranker.url, reranker.model, reranker.prompt_template) == (
        _PRESET["reranker_url"],
        "example/rerank",
        "qwen3",
    )

    save({"search": {"keboola_gpu": moved_reranker}})
    assert _settings(seeded_app)[_SEARCH_MODEL]["value"] != "keboola-gpu"
    save({"search": {"embeddings": {"provider": "models-box"}}})
    save({"search": {"embeddings": {"builtin_model": "bge-small"}}})
    assert (endpoint_embeddings_config(), reranker_config()) == (None, None)
    assert not get_value("search", "embeddings", "provider")

    save({"search": {"embeddings": {"builtin_model": "keboola-gpu"}}})
    exported = client.get("/api/admin/server-config/overlay", headers=auth).json()["sections"]
    save({"search": exported["search"]})
    assert endpoint_embeddings_config().url == _PRESET["embeddings_url"]
    save({"search": {"embeddings": {"builtin_model": "bge-small"}}})
    assert (endpoint_embeddings_config(), reranker_config()) == (None, None)

    save({"search": {"embeddings": {"builtin_model": "keboola-gpu"}}})
    save({"search": {"reranker": {"model": "own/rerank"}}})
    save({"features": {"keboola_gpu_search": False}})
    row = _settings(seeded_app)[_SEARCH_MODEL]
    assert row["unavailable_options"] == {"keboola-gpu": search_preset.STILL_IN_USE}
    own_url = "https://gpu.example.com/own/embeddings"
    save({"search": {"embeddings": {"builtin_model": "bge-small", "url": own_url, "model": "own/embed"}}})
    assert reranker_config().model == "own/rerank"
    assert endpoint_embeddings_config().url == own_url

    save({"search": {"embeddings": {"builtin_model": "bge-m3"}}})
    assert endpoint_embeddings_config().url == own_url
