import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "scripts/ops/native_runtime"
sys.path.insert(0, str(TOOLS))
from assemble_exports import assemble
from configure_runtime import runtime_patch, verify_settings
from migrate_workspaces import atomic_json, validate_exports
from workspace_export import ExportRefused, export_workspace, verify_archive


def test_quiesced_workspace_seals_and_rejects_wrong_generation(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "analysis.csv").write_text("amount\n17\n")
    exports = tmp_path / "exports"
    exports.mkdir()
    candidate = {"chat_id": "chat-1", "engine_chat_id": "engine-3", "history_sha256": "history-2"}
    directory = exports / "chat-1"
    with pytest.raises(ExportRefused):
        export_workspace(workspace, directory)
    manifest = export_workspace(workspace, directory, source_quiesced=True)
    verify_archive(directory / "workspace.tar", manifest["entries"])
    atomic_json(
        directory / "source.json", {**candidate, "source_quiesced": True, "recovery_reference": "retained-offline"}
    )
    sealed = assemble([candidate], exports, "capture-2", "example-instance")
    assert validate_exports([candidate], sealed, exports, "example-instance") == {"chat-1": directory / "workspace.tar"}
    for changed in ({**candidate, "history_sha256": "new"}, {**candidate, "engine_chat_id": "engine-4"}):
        with pytest.raises(ValueError):
            validate_exports([changed], sealed, exports, "example-instance")
    with pytest.raises(ValueError):
        validate_exports([candidate], sealed, exports, "other-instance")
    (directory / "workspace.tar").write_bytes(b"changed")
    with pytest.raises(ValueError):
        validate_exports([candidate], sealed, exports, "example-instance")


def test_export_refuses_links_and_manifest_escape(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "secret").symlink_to(tmp_path / "outside")
    with pytest.raises(ExportRefused):
        export_workspace(workspace, tmp_path / "export", source_quiesced=True)
    candidate = {"chat_id": "../escape", "engine_chat_id": "engine", "history_sha256": "history"}
    with pytest.raises(ValueError):
        assemble([candidate], tmp_path, "capture", "example")


def test_runtime_patch_requires_explicit_resources_and_verified_overlay():
    tag = "agnes-chat-sandbox:native-" + "a" * 64
    patch = runtime_patch(tag, 7, "3221225472", 1.5, reserve_memory_bytes=1073741824)
    assert patch["chat"]["docker_max_total_sandboxes"] == 7
    assert patch["chat"]["docker_cpus"] == 1.5
    assert patch["chat"]["provider"] == "docker"
    assert (
        runtime_patch(tag, 7, "3221225472", 1.5, reserve_memory_bytes=1073741824, provider="kai-agent")["chat"][
            "provider"
        ]
        == "kai-agent"
    )
    assert verify_settings(patch, patch) == {"runtime_settings_verified": True, "sandbox_count": 7}
    with pytest.raises(ValueError):
        verify_settings(patch, {"chat": {"docker_max_total_sandboxes": 4}})
    with pytest.raises(ValueError):
        verify_settings(patch, {"chat": patch["chat"], "data_apps": {"host_memory_reserve_bytes": 1}})
    for count, memory, cpus in [(0, "2g", 1), (3, "0", 1), (3, "2g", float("nan"))]:
        with pytest.raises(ValueError):
            runtime_patch(tag, count, memory, cpus, reserve_memory_bytes=1073741824)


def test_journal_replacement_retains_private_permissions(tmp_path):
    journal = tmp_path / "journal.json"
    atomic_json(journal, {"phase": "started"})
    atomic_json(journal, {"phase": "complete"})
    assert journal.read_text() == '{"phase": "complete"}\n'
    assert journal.stat().st_mode & 0o777 == 0o600


def maintenance_container(
    identity, name, *, project=None, service=None, image="image", running=True, paused=False, memory=100
):
    labels = {} if project is None else {"com.docker.compose.project": project, "com.docker.compose.service": service}
    return {
        "Id": identity,
        "Name": "/" + name,
        "Config": {"Image": image, "Labels": labels, "Env": []},
        "State": {"Running": running, "Paused": paused},
        "HostConfig": {"Memory": memory},
    }


def test_maintenance_requires_dedicated_host_and_exact_owned_container_identities():
    from maintenance import capture_scope, validate_retired_containers, validate_scope

    rows = [
        maintenance_container("app-id", "app", project="agnes", service="app"),
        maintenance_container("ours", "agnes-dataapp-ours"),
        maintenance_container("native", "native-ours", image="agnes-chat-sandbox:pinned"),
        maintenance_container("unknown", "unrelated-worker"),
    ]
    config = {"dedicated_host": True, "owned_container_names": ["agnes-dataapp-ours", "native-ours"]}
    scope = capture_scope(rows, config)
    assert scope["stop_ids"] == ["app-id", "ours"]
    assert scope["pause_ids"] == ["native"]
    assert scope["owned_container_ids"] == {"agnes-dataapp-ours": "ours", "native-ours": "native"}
    with pytest.raises(ValueError):
        capture_scope(rows, {**config, "dedicated_host": False})
    with pytest.raises(ValueError):
        capture_scope(rows, {**config, "owned_container_names": ["native-ours"]})
    with pytest.raises(ValueError):
        capture_scope(
            rows + [maintenance_container("other-app", "second-app", project="second", service="app")], config
        )
    changed = [{**row, "Id": "replacement"} if row["Id"] == "ours" else row for row in rows]
    with pytest.raises(ValueError):
        validate_scope(changed, {"scope": scope})
    retired = maintenance_container("retired-id", "retired-database", running=False)
    retired["State"]["Status"] = "exited"
    retired["HostConfig"]["RestartPolicy"] = {"Name": "no"}
    validate_retired_containers([retired], ["retired-database"])
    for flag in ("Running", "Paused", "Restarting"):
        changed = {**retired, "State": {**retired["State"], flag: True}}
        with pytest.raises(ValueError):
            validate_retired_containers([changed], ["retired-database"])
    with pytest.raises(ValueError):
        validate_retired_containers([], ["retired-database"])
    with pytest.raises(ValueError):
        validate_retired_containers([retired, retired], ["retired-database"])
    retired["HostConfig"]["RestartPolicy"]["Name"] = "unless-stopped"
    with pytest.raises(ValueError):
        validate_retired_containers([retired], ["retired-database"])


def test_original_runtime_resume_refuses_switched_pending_or_unpinned_provider():
    from maintenance import validate_resume

    state = {
        "stopped": True,
        "original_provider": "kai-agent",
        "application": {"Config": {"Env": ["AGNES_CHAT_PROVIDER=kai-agent"]}},
    }
    validate_resume(state)
    for change in (
        {"switched": True},
        {"transition_started": True},
        {"application": {"Config": {"Env": []}}},
        {"original_provider": "docker"},
    ):
        with pytest.raises(ValueError):
            validate_resume({**state, **change})
    with pytest.raises(ValueError):
        validate_resume(state, pending_transition=True)


def test_temporary_migration_and_backup_helpers_are_bounded_before_creation():
    from maintenance import temporary_budget, temporary_limits

    config = {"maintenance_memory_bytes": 300, "maintenance_cpus": 1, "reserve_memory_bytes": 100, "reserve_cpus": 1}
    rows = [
        maintenance_container("core", "core", memory=300),
        maintenance_container("paused", "paused", memory=300, paused=True),
    ]
    assert temporary_budget(rows, {"MemTotal": 1000, "NCPU": 2}, config, {}) == ["--memory", "300", "--cpus", "1"]
    with pytest.raises(ValueError):
        temporary_budget(rows, {"MemTotal": 999, "NCPU": 2}, config, {})
    with pytest.raises(ValueError):
        temporary_budget(
            rows + [maintenance_container("unknown", "unknown", memory=0)], {"MemTotal": 1000, "NCPU": 2}, config, {}
        )
    with pytest.raises(ValueError):
        temporary_limits({}, {"HostConfig": {"Memory": 0, "NanoCpus": 1000000000}})
    assert temporary_limits({}, {"HostConfig": {"Memory": 300, "NanoCpus": 1000000000}}) == (300, 1.0)


def test_root_trusted_capture_rejects_writable_ancestors_and_symlinks(tmp_path):
    from maintenance import trusted_path

    trusted_path(Path("/"))
    with pytest.raises(ValueError):
        trusted_path(tmp_path)
    link = tmp_path / "capture-link"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        trusted_path(link)
