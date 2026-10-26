import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "scripts/ops/native_runtime"
sys.path.insert(0, str(TOOLS))
from assemble_exports import assemble
from configure_runtime import configuration, runtime_patch, verify_settings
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
    assert validate_exports([candidate], sealed, exports, "example-instance", "capture-2") == {
        "chat-1": directory / "workspace.tar"
    }
    with pytest.raises(ValueError):
        validate_exports([candidate], sealed, exports, "example-instance", "different-capture")
    for evidence_name, changed_evidence in [
        ("source.json", {**candidate, "source_quiesced": False, "recovery_reference": "retained-offline"}),
        ("source.json", {**candidate, "source_quiesced": True}),
        ("manifest.json", {**manifest, "entries": {}}),
        ("manifest.json", {**manifest, "source_quiesced": False}),
    ]:
        evidence_path = directory / evidence_name
        original = evidence_path.read_bytes()
        atomic_json(evidence_path, changed_evidence)
        with pytest.raises((ValueError, ExportRefused)):
            validate_exports([candidate], sealed, exports, "example-instance", "capture-2")
        evidence_path.write_bytes(original)
    receipt_path = directory / "source.json"
    original = receipt_path.read_bytes()
    receipt_path.unlink()
    with pytest.raises(ValueError):
        validate_exports([candidate], sealed, exports, "example-instance", "capture-2")
    receipt_path.write_bytes(original)
    for changed in ({**candidate, "history_sha256": "new"}, {**candidate, "engine_chat_id": "engine-4"}):
        with pytest.raises(ValueError):
            validate_exports([changed], sealed, exports, "example-instance", "capture-2")
    with pytest.raises(ValueError):
        validate_exports([candidate], sealed, exports, "other-instance", "capture-2")
    (directory / "workspace.tar").write_bytes(b"changed")
    with pytest.raises(ValueError):
        validate_exports([candidate], sealed, exports, "example-instance", "capture-2")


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


def test_switch_rechecks_live_capacity_and_charges_stopped_captured_allocations():
    from maintenance import live_switch_budget

    config = {
        "sandbox_count": 2,
        "sandbox_memory_bytes": 100,
        "sandbox_cpus": 1,
        "reserve_memory_bytes": 100,
        "reserve_cpus": 1,
        "host_memory_bytes": 500,
        "host_cpus": 4,
    }
    rows = [maintenance_container("stopped-app", "app", running=False), maintenance_container("database", "database")]
    assert live_switch_budget(rows, {"MemTotal": 500, "NCPU": 4}, config)["required_bytes"] == 500
    with pytest.raises(ValueError):
        live_switch_budget(rows + [maintenance_container("new", "new-workload")], {"MemTotal": 500, "NCPU": 4}, config)
    with pytest.raises(ValueError):
        live_switch_budget(rows, {"MemTotal": 501, "NCPU": 4}, config)
    rows[0]["HostConfig"]["Memory"] = 200
    with pytest.raises(ValueError):
        live_switch_budget(rows, {"MemTotal": 500, "NCPU": 4}, config)


def test_migration_environment_preserves_host_docker_controls_and_uses_stdin(monkeypatch):
    import os
    import subprocess
    from types import SimpleNamespace

    from maintenance import migration_environment, run

    monkeypatch.setenv("PATH", "host-command-path")
    monkeypatch.setenv("DOCKER_HOST", "unix:///host-docker.sock")
    monkeypatch.setenv("DOCKER_CONTEXT", "host-context")
    flags, source = migration_environment(
        {
            "Config": {
                "Env": [
                    "DATABASE_URL=private-database-value",
                    "TOKEN=private-token-value",
                    "PATH=container-path",
                    "DOCKER_HOST=tcp://container-daemon:2375",
                    "DOCKER_CONTEXT=container-context",
                ]
            }
        }
    )
    assert flags == ["--env-file", "/dev/stdin"]
    assert dict(line.split("=", 1) for line in source.splitlines()) == {
        "DATABASE_URL": "private-database-value",
        "TOKEN": "private-token-value",
        "PYTHONPATH": "/app",
        "PATH": "container-path",
        "DOCKER_HOST": "tcp://container-daemon:2375",
        "DOCKER_CONTEXT": "container-context",
    }
    observed = {}

    def docker_command(**kwargs):
        observed.update(kwargs)
        observed["host_path"] = os.environ["PATH"]
        observed["host_docker"] = os.environ["DOCKER_HOST"]
        observed["host_context"] = os.environ["DOCKER_CONTEXT"]
        return SimpleNamespace(returncode=0, stdout="completed")

    monkeypatch.setattr(subprocess, "run", docker_command)
    assert run(["docker", "run", *flags, "image"], source=source) == "completed"
    assert observed["args"] == ["docker", "run", "--env-file", "/dev/stdin", "image"]
    assert observed["input"] == source
    assert "env" not in observed
    assert observed["host_path"] == "host-command-path"
    assert observed["host_docker"] == "unix:///host-docker.sock"
    assert observed["host_context"] == "host-context"
    for value in ("INVALID-NAME=private-value", "TOKEN=first\nsecond", "TOKEN=first\rsecond", "TOKEN=first\x00second"):
        with pytest.raises(ValueError):
            migration_environment({"Config": {"Env": [value]}})


def test_stopped_capture_refreshes_expired_evidence_without_changing_release_or_topology():
    from datetime import UTC, datetime, timedelta

    from capacity import memory_budget
    from maintenance import refresh_preflight
    from rehearsal_gate import CASES, digest, validate

    now = datetime.now(UTC)
    config = {
        "mode": "native",
        "instance": "example",
        "application_image": "image@sha256:" + "a" * 64,
        "sandbox_tag": "agnes-chat-sandbox:native-" + "b" * 64,
        "sandbox_count": 2,
        "sandbox_memory_bytes": 100,
        "sandbox_cpus": 1,
        "host_memory_bytes": 1000,
        "host_cpus": 4,
        "reserve_memory_bytes": 100,
        "reserve_cpus": 1,
    }
    inventory = {
        "instance": "example",
        "collected_at": now.isoformat(),
        "memory": {"MemTotal": 1000},
        "cpu_count": 4,
        "containers": [{"name": "app", "memory_limit": 100, "image": "image", "id": "app-id", "status": "exited"}],
    }
    report = {
        **config,
        "cases": [{"name": name, "passed": True, "evidence": "retained-rehearsal"} for name in CASES],
        "host_budget_sha256": digest(
            memory_budget(
                inventory,
                **{
                    key: config[key]
                    for key in (
                        "sandbox_count",
                        "sandbox_memory_bytes",
                        "sandbox_cpus",
                        "reserve_memory_bytes",
                        "reserve_cpus",
                    )
                },
            )
        ),
    }
    fresh = {
        "instance": "example",
        "collected_at": now.isoformat(),
        "window_start": (now - timedelta(minutes=10)).isoformat(),
        "window_end": now.isoformat(),
        "measurement": "sandbox_allocations",
        "runtime": "docker",
        "application_image": config["application_image"],
        "sandbox_tag": config["sandbox_tag"],
        "includes_paused": True,
        "coverage_complete": True,
        "source_evidence": "fresh-lifecycle-evidence",
        "peak_allocated_sandboxes": 2,
        "host_inventory": inventory,
        "allocation_intervals": [
            {
                "sandbox_id": name,
                "state": status,
                "started_at": (now - timedelta(minutes=start)).isoformat(),
                "ended_at": (now - timedelta(minutes=end)).isoformat(),
            }
            for name, status, start, end in (
                ("a", "running", 10, 5),
                ("a", "paused", 5, 0),
                ("b", "running", 10, 0),
            )
        ],
    }
    report["allocation_evidence_sha256"] = digest(
        {key: value for key, value in fresh.items() if key not in {"host_inventory", "collected_at"}}
    )
    stale_at = now - timedelta(days=2)
    stale = {
        **fresh,
        "collected_at": stale_at.isoformat(),
        "window_start": (stale_at - timedelta(days=30)).isoformat(),
        "window_end": stale_at.isoformat(),
        "host_inventory": {
            **inventory,
            "collected_at": stale_at.isoformat(),
            "containers": [{**inventory["containers"][0], "status": "running"}],
        },
    }
    state = {
        "application": {"Id": "app-id"},
        "stopped": True,
        "configuration_sha256": "immutable-config",
        "preflight": stale,
        "rehearsal_sha256": "original-report",
    }
    rows = [maintenance_container("app-id", "app", running=False)]
    info = {"MemTotal": 1000, "NCPU": 4}
    with pytest.raises(ValueError):
        validate(config, report, stale)
    refreshed = refresh_preflight(state, config, report, fresh, rows, info, "immutable-config", "fresh-report")
    assert refreshed["preflight"] == fresh
    assert refreshed["configuration_sha256"] == "immutable-config"
    assert refreshed["preflight_refreshes"] == [
        {
            "previous_preflight_sha256": digest(stale),
            "previous_rehearsal_sha256": "original-report",
            "replacement_preflight_sha256": digest(fresh),
            "replacement_rehearsal_sha256": "fresh-report",
            "collected_at": fresh["collected_at"],
        }
    ]
    assert state["preflight"] == stale
    repeated = refresh_preflight(refreshed, config, report, fresh, rows, info, "immutable-config", "fresh-report")
    assert len(repeated["preflight_refreshes"]) == 2
    assert repeated["preflight_refreshes"][1]["previous_preflight_sha256"] == digest(fresh)
    for flag in ("resumed", "switched", "transition_started"):
        with pytest.raises(ValueError):
            refresh_preflight(
                {**state, flag: True}, config, report, fresh, rows, info, "immutable-config", "fresh-report"
            )
    with pytest.raises(ValueError):
        refresh_preflight(state, config, report, fresh, rows, info, "changed-config", "fresh-report")
    with pytest.raises(ValueError):
        refresh_preflight(
            state, config, report, fresh, [{**rows[0], "Id": "new-app-id"}], info, "immutable-config", "fresh-report"
        )
    with pytest.raises(ValueError):
        refresh_preflight(
            state,
            config,
            report,
            fresh,
            rows + [maintenance_container("new", "new")],
            info,
            "immutable-config",
            "fresh-report",
        )
    with pytest.raises(ValueError):
        refresh_preflight(
            state,
            {**config, "application_image": "different-release"},
            report,
            fresh,
            rows,
            info,
            "immutable-config",
            "fresh-report",
        )


def test_release_descriptor_is_portable_and_requires_bundled_pinned_release():
    image = "registry.example.com/agnes@sha256:" + "a" * 64
    release = {
        "application_image": image,
        "base_application_image": image.replace("a" * 64, "b" * 64),
        "application_revision": "c" * 40,
        "sandbox_tag": "agnes-chat-sandbox:native-" + "c" * 64,
        "sandbox_config_digest": "sha256:" + "d" * 64,
        "sandbox_archive_sha256": "e" * 64,
    }
    resources = {
        "instance": "example-instance",
        "sandbox_count": 7,
        "sandbox_memory_bytes": 2 * 1024**3,
        "sandbox_cpus": 1.0,
        "host_memory_bytes": 32 * 1024**3,
        "host_cpus": 8,
        "reserve_memory_bytes": 5 * 1024**3,
        "reserve_cpus": 2,
        "host_file_sha256": {"docker-compose.host-mount.yml": "a" * 64, "docker-compose.kai-agent.yml": "b" * 64},
        "dedicated_host": True,
        "owned_container_names": [],
        "maintenance_memory_bytes": 1024**3,
        "maintenance_cpus": 1,
        "boot_hold_units": ["example-bootstrap.service", "example-bootstrap.timer", "example-bootstrap.socket"],
    }
    result = configuration(release, "native-runtime-123-1", "native", **resources)
    assert result["image_tag"] == "native-runtime-123-1@sha256:" + "a" * 64
    assert result["mode"] == "native"
    assert result["instance"] == resources["instance"]
    assert result["boot_hold_units"] == resources["boot_hold_units"]
    assert result["sandbox_count"] == 7
    background = configuration(release, "native-runtime-123-1", "native", background=True, **resources)
    assert background["workspace_migration"] == "background"
    with pytest.raises(ValueError):
        configuration(release, "native-runtime-123-1", "kai", background=True, **resources)
    for changed in ({"base_application_image": image}, {"application_image": "registry.example.com/agnes:latest"}):
        with pytest.raises(ValueError):
            configuration({**release, **changed}, "native-runtime-123-1", "native", **resources)
    for changed in (
        {"sandbox_cpus": float("nan")},
        {"sandbox_memory_bytes": 0},
        {"dedicated_host": False},
        {"capture_root": "/data/../capture"},
    ):
        with pytest.raises(ValueError):
            configuration(release, "native-runtime-123-1", "native", **{**resources, **changed})


def test_background_cutover_preserves_pending_inventory_without_claiming_complete_import():
    import copy

    from maintenance import validate_workspace_cutover
    from rehearsal_gate import digest

    inventory = [{"chat_id": "old-chat", "engine_chat_id": "old-engine", "history_sha256": "b" * 64}]
    config = {"mode": "native", "workspace_migration": "background"}
    state = {
        "configuration_sha256": "a" * 64,
        "original_provider": "kai-agent",
        "runtime_settings_verified": True,
        "background_migration": {
            "configuration_sha256": "a" * 64,
            "inventory": inventory,
            "inventory_sha256": digest(inventory),
        },
    }
    assert validate_workspace_cutover(state, config) == {
        "migration_verified": False,
        "background_migration_ready": True,
        "pending_conversations": 1,
    }
    for changed in (
        {"background_migration": None},
        {"original_provider": "docker"},
        {"runtime_settings_verified": False},
        {"configuration_sha256": "c" * 64},
    ):
        with pytest.raises(ValueError):
            validate_workspace_cutover(state | changed, config)
    changed = copy.deepcopy(state)
    changed["background_migration"]["inventory"][0]["history_sha256"] = "c" * 64
    with pytest.raises(ValueError):
        validate_workspace_cutover(changed, config)
    with pytest.raises(ValueError):
        validate_workspace_cutover(state, {"mode": "native"})
    with pytest.raises(ValueError):
        validate_workspace_cutover(state, config | {"workspace_migration": "unknown"})
    assert validate_workspace_cutover(state | {"migration": {"verified_complete": True}}, {"mode": "native"}) == {
        "migration_verified": True,
        "background_migration_ready": False,
    }


def test_unavailable_source_requires_scoped_acceptance_and_retains_local_archive(tmp_path):
    import copy

    workspace = tmp_path / "retained"
    workspace.mkdir()
    (workspace / ".analysis.csv").write_bytes(b"retained-data")
    exports = tmp_path / "exports"
    exports.mkdir()
    candidate = {"chat_id": "chat-1", "engine_chat_id": "engine-3", "history_sha256": "history-2"}
    directory = exports / "chat-1"
    archive_manifest = export_workspace(workspace, directory, source_quiesced=True)
    receipt = {
        **candidate,
        "source_kind": "retained_local",
        "source_quiesced": True,
        "recovery_reference": "retained-local-backup",
    }
    atomic_json(directory / "source.json", receipt)
    approval = {
        **candidate,
        "instance": "example-instance",
        "capture_id": "capture-2",
        "accepted": True,
        "accepted_by": "operator@example.com",
        "acceptance_reference": "operator-decision-12",
        "evidence_reference": "source-unavailable-12",
        "reason": "source_not_found",
    }
    with pytest.raises(ValueError):
        assemble([candidate], exports, "capture-2", "example-instance")
    sealed = assemble([candidate], exports, "capture-2", "example-instance", unavailable_sources=[approval])
    assert sealed["format"] == 2
    assert sealed["sessions"][0]["unavailable_source"] == approval
    with pytest.raises(ValueError):
        validate_exports([candidate], sealed | {"format": 1}, exports, "example-instance", "capture-2")
    assert validate_exports([candidate], sealed, exports, "example-instance", "capture-2") == {
        "chat-1": directory / "workspace.tar"
    }
    verify_archive(directory / "workspace.tar", archive_manifest["entries"])
    import tarfile

    with tarfile.open(directory / "workspace.tar") as archive:
        assert archive.extractfile(".analysis.csv").read() == b"retained-data"
    for change in (
        {"accepted": False},
        {"capture_id": "capture-3"},
        {"instance": "another-instance"},
        {"engine_chat_id": "engine-4"},
        {"history_sha256": "changed"},
        {"chat_id": "another-chat"},
        {"acceptance_reference": ""},
        {"evidence_reference": ""},
        {"reason": "timeout"},
    ):
        with pytest.raises(ValueError):
            assemble([candidate], exports, "capture-2", "example-instance", unavailable_sources=[approval | change])
        tampered = copy.deepcopy(sealed)
        tampered["sessions"][0]["unavailable_source"].update(change)
        with pytest.raises(ValueError):
            validate_exports([candidate], tampered, exports, "example-instance", "capture-2")
    with pytest.raises(ValueError):
        assemble([candidate], exports, "capture-2", "example-instance", unavailable_sources=[approval, approval])
    atomic_json(directory / "source.json", receipt | {"source_kind": "sandbox"})
    with pytest.raises(ValueError):
        validate_exports([candidate], sealed, exports, "example-instance", "capture-2")
    atomic_json(directory / "source.json", receipt)
    (directory / "workspace.tar").unlink()
    with pytest.raises(ValueError):
        validate_exports([candidate], sealed, exports, "example-instance", "capture-2")


def test_backup_waits_for_final_database_and_keeps_restore_errors_private(tmp_path, monkeypatch):
    import json
    import os
    import subprocess
    from types import SimpleNamespace

    import maintenance

    monkeypatch.setattr(maintenance, "RUNTIME_UID", os.getuid())
    monkeypatch.setattr(maintenance, "RUNTIME_GID", os.getgid())
    final_server = False
    restore_error = ""

    def docker_command(args, **kwargs):
        nonlocal final_server
        output = ""
        status = 0
        if args[1] == "info":
            output = json.dumps({"MemTotal": 4096, "NCPU": 4})
        elif "pg_dump" in args:
            kwargs["stdout"].write(b"database-dump")
        elif "pg_isready" in args:
            final_server = "127.0.0.1" in args
        elif "pg_restore" in args:
            status = int(not final_server or bool(restore_error))
            if status and kwargs["stderr"] != subprocess.DEVNULL:
                kwargs["stderr"].write((restore_error or "temporary server stopped").encode())
        elif "psql" in args:
            output = "1\n"
        return SimpleNamespace(returncode=status, stdout=output)

    monkeypatch.setattr(subprocess, "run", docker_command)
    row = {
        "Id": "source",
        "Image": "postgres:16-alpine",
        "Config": {
            "Env": ["POSTGRES_USER=agnes", "POSTGRES_DB=agnes"],
            "Labels": {"com.docker.compose.service": "postgres"},
        },
    }
    config = {
        "state_root": str(tmp_path),
        "maintenance_memory_bytes": 1024,
        "maintenance_cpus": 1,
        "reserve_memory_bytes": 1024,
        "reserve_cpus": 1,
    }
    assert maintenance.backup_database(row, tmp_path, config, {})["restore_verified"] is True
    restore_error = "private restore diagnostic"
    with pytest.raises(ValueError, match="Database restore verification failed") as error:
        maintenance.backup_database(row, tmp_path, config, {})
    assert restore_error not in str(error.value)
    diagnostic = tmp_path / "postgres.restore.log"
    assert diagnostic.read_text() == restore_error
    assert diagnostic.stat().st_mode & 0o777 == 0o600
