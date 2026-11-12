from __future__ import annotations

import pytest

from src.data_apps import alerts


class _Repo:
    def __init__(self, suppressed=False):
        self.suppressed = suppressed
        self.deliveries = []

    def get_settings(self, app_id):
        return {"events": list(alerts.EVENTS), "bell": True, "telegram": False}

    def recent_deploy_failure(self, app_id, *, minutes):
        return False

    def prune_events(self, app_id):
        return None

    def record_event(self, app_id, **kwargs):
        return {"id": "evt_1", "suppressed": self.suppressed}

    def add_delivery(self, **kwargs):
        self.deliveries.append(kwargs)
        return f"dlv_{len(self.deliveries)}"

    def update_delivery(self, delivery_id, **kwargs):
        self.deliveries[int(delivery_id.split("_")[1]) - 1].update(kwargs)

    def list_slack_channels(self, app_id):
        return []

    def list_webhooks(self, app_id):
        return []


class _Apps:
    def get(self, app_id):
        return {"id": app_id, "slug": "planner", "name": "Planner", "owner_user_id": "u1"}


class _Users:
    def __init__(self, active):
        self.active = active

    def get_by_id(self, user_id):
        return {"id": user_id, "name": "Alice", "active": self.active}


@pytest.fixture
def setup(monkeypatch):
    def build(*, switch=True, active=True, suppressed=False):
        repo = _Repo(suppressed)
        published = []
        monkeypatch.setattr(alerts, "enabled", lambda: switch)
        monkeypatch.setattr(alerts, "_repo", lambda: repo)
        monkeypatch.setattr("src.repositories.data_apps_repo", lambda: _Apps())
        monkeypatch.setattr("src.repositories.users_repo", lambda: _Users(active))
        monkeypatch.setattr(
            "app.notifications.publish_notification", lambda user, payload, **kw: published.append(payload)
        )
        return repo, published

    return build


def test_switch_off_creates_nothing(setup):
    repo, published = setup(switch=False)
    alerts.emit_app_error("a1", "boom")
    assert repo.deliveries == [] and published == []


def test_inactive_owner_is_logged_as_skipped(setup):
    repo, published = setup(active=False)
    alerts.emit_app_error("a1", "boom")
    assert [d["status"] for d in repo.deliveries] == ["skipped"] and published == []


def test_a_repeat_inside_the_cooldown_is_suppressed(setup):
    repo, published = setup(suppressed=True)
    alerts.emit_app_error("a1", "boom")
    assert [d["status"] for d in repo.deliveries] == ["suppressed"] and published == []


def test_an_error_is_sent_to_the_bell_once(setup):
    repo, published = setup()
    alerts.emit_app_error("a1", "boom 42")
    assert [p["kind"] for p in published] == ["data_app_alert"]
    assert repo.deliveries[0]["status"] == "sent"


def test_an_error_reported_by_a_deploy_is_not_alerted_twice(setup):
    repo, published = setup()

    class _State:
        def set_state(self, *args):
            self.args = args

    state = _State()
    alerts.mark_error(state, "a1", "boom", reported_by_deploy=True)
    with alerts.deploy_scope():
        alerts.mark_error(state, "a1", "boom")
    assert state.args == ("a1", "error", "boom")
    assert repo.deliveries == [] and published == []


def test_slack_channel_is_an_id_or_a_link_never_a_name():
    assert alerts.parse_slack_channel("C0123ABCDEF") == "C0123ABCDEF"
    assert alerts.parse_slack_channel("https://acme.slack.com/archives/C0123ABCDEF/p1699") == "C0123ABCDEF"
    with pytest.raises(alerts.InvalidSlackChannel):
        alerts.parse_slack_channel("#general")


@pytest.mark.parametrize(
    ("trigger", "bell_sent"),
    [("manual", True), (alerts.WAKE_TRIGGER, False)],
)
def test_a_repeated_deploy_failure_holds_back_slack_but_not_the_bell(setup, monkeypatch, trigger, bell_sent):
    repo, published = setup(suppressed=True)
    repo.list_slack_channels = lambda app_id: [{"channel_id": "C0123ABCDEF", "created_by": "u1"}]
    deployment = {"id": "dep_1", "state": "failed", "trigger": trigger, "error": "build failed", "mode": "prod"}

    class _Deployments:
        def latest(self, app_id):
            return deployment

    monkeypatch.setattr("src.repositories.data_app_deployments_repo", lambda: _Deployments())
    alerts.emit_deploy_result({"id": "a1", "name": "Planner"}, deployment)
    by_channel = {d["channel"]: d["status"] for d in repo.deliveries}
    assert by_channel["slack"] == "suppressed"
    assert by_channel["bell"] == ("sent" if bell_sent else "suppressed")
    assert bool(published) is bell_sent


def test_a_webhook_url_is_sealed_and_only_its_host_is_kept(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    url = "https://hooks.example.com:8443/services/T1/B2/secrettoken?x=1"
    masked = alerts.mask_webhook_url(url)
    assert masked == "https://hooks.example.com:8443/…"
    sealed = alerts.seal_signing_key(webhook_id="whk_1", app_id="a1", url=url, secret="s3cret")
    assert b"secrettoken" not in sealed
    hook = {"id": "whk_1", "app_id": "a1", "url": masked, "signing_key_enc": sealed}
    assert alerts.open_webhook_secret(hook) == ("s3cret", url)
    assert alerts.open_webhook_secret({**hook, "id": "whk_2"}) is None
    assert alerts.mask_webhook_url("https://example.com:abc/x") == "https://…"


def test_only_destinations_that_belong_to_the_current_owner_are_used(setup):
    repo, _published = setup()
    repo.list_slack_channels = lambda app_id: [
        {"channel_id": "C0123ABCDEF", "created_by": "u1"},
        {"channel_id": "C0999ZZZZZZ", "created_by": "someone-else"},
    ]
    destinations = alerts._destinations(
        repo, {"id": "a1", "owner_user_id": "u1"}, alerts.EVENT_DEPLOY_FAILED, repo.get_settings("a1")
    )
    assert [d for d in destinations if d[0] == "slack"] == [("slack", "C0123ABCDEF", None)]


def test_a_queued_alert_is_not_sent_after_the_switch_goes_off(setup, monkeypatch):
    repo, published = setup()
    context = {"app": {"id": "a1", "owner_user_id": "u1"}, "event": alerts.EVENT_APP_ERROR}
    delivery_id = repo.add_delivery(channel="bell", status="pending")
    monkeypatch.setattr(alerts, "enabled", lambda: False)
    result = alerts._run_delivery(repo, context, {"app_id": "a1"}, delivery_id, "bell", None, None)
    assert result["status"] == "skipped" and published == []

    repo.get_webhook = lambda webhook_id, with_key=False: pytest.fail("a switched-off alert must not reach a webhook")
    webhook_id = repo.add_delivery(channel="webhook", status="pending")
    alerts.run_deliver({"webhook_id": "wh1", "delivery_id": webhook_id, "body": {}})
    assert repo.deliveries[1]["status"] == "skipped"


def test_a_queued_webhook_keeps_the_status_a_worker_already_wrote(setup, monkeypatch):
    repo, _ = setup()
    context = {"app": {"id": "a1", "owner_user_id": "u1"}, "event": alerts.EVENT_APP_ERROR}
    delivery_id = repo.add_delivery(channel="webhook", status="pending")
    monkeypatch.setattr(alerts, "_owner_unchanged", lambda ctx: True)
    monkeypatch.setattr(alerts, "_enqueue_webhook", lambda ctx, webhook, delivery: ("pending", None, 0))
    repo.update_delivery(delivery_id, status="sent", attempts=1)
    alerts._run_delivery(repo, context, {"app_id": "a1"}, delivery_id, "webhook", "wh1", None)
    assert repo.deliveries[0]["status"] == "sent" and repo.deliveries[0]["attempts"] == 1


@pytest.mark.parametrize(("state", "alerted"), [("error", False), ("running", True)])
def test_a_failed_autoscaling_rollback_alerts_once(monkeypatch, state, alerted):
    from src.data_apps import autoscaling_run

    class _Apps:
        def set_size(self, slug, size):
            return None

        def get_by_slug(self, slug):
            return {"slug": slug}

        def get(self, app_id):
            return {"id": app_id, "state": state}

    marked = []
    monkeypatch.setattr(autoscaling_run.alerts, "mark_error", lambda repo, app_id, detail, **kw: marked.append(detail))

    def _fail(row):
        raise RuntimeError("runner down")

    monkeypatch.setattr("app.api.data_apps.redeploy_current", _fail)
    autoscaling_run._restore(_Apps(), {"id": "a1", "slug": "planner"}, "small")
    assert bool(marked) is alerted


def test_an_error_with_nowhere_to_send_does_not_start_the_cooldown(setup):
    repo, published = setup()
    recorded = []
    repo.get_settings = lambda app_id: {"events": list(alerts.EVENTS), "bell": False, "telegram": False}
    repo.record_event = lambda app_id, **kwargs: recorded.append(kwargs) or {"id": "evt_1", "suppressed": False}
    alerts.emit_app_error("a1", "boom")
    assert recorded == [] and repo.deliveries == [] and published == []


def test_a_queued_alert_is_not_sent_to_an_owner_deactivated_meanwhile(setup):
    repo, published = setup(active=False)
    context = {"app": {"id": "a1", "owner_user_id": "u1"}, "event": alerts.EVENT_APP_ERROR}
    delivery_id = repo.add_delivery(channel="bell", status="pending")
    result = alerts._run_delivery(repo, context, {"app_id": "a1"}, delivery_id, "bell", None, None)
    assert result["status"] == "skipped" and published == []
