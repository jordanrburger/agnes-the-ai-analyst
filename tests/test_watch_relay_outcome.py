from unittest.mock import Mock, patch

from app.artifacts import watch_delivery
from app.coordination.base import CoordinationUnavailable

CHANNEL = {"id": "ch_1", "active": True, "name": "Test", "user_id": "u", "deliver_to": "agnes"}
PAYLOAD = {"channel_id": "ch_1", "job_id": "job_1", "status": "completed"}


def _relay(inbox: Mock, coord: Mock) -> str:
    watches = Mock()
    watches.get_channel.return_value = CHANNEL
    jobs = Mock()
    jobs.get.return_value = {"payload_json": {"result": {"answer": "A", "session_id": "s1"}}}
    with (
        patch.object(watch_delivery, "_repo", return_value=watches),
        patch("src.repositories.jobs_repo", return_value=jobs),
        patch("src.repositories.notifications_inbox_repo", return_value=inbox),
        patch("app.notifications.coordination", return_value=coord),
        patch("app.observability.metrics.record_notification_inbox_failure"),
    ):
        return watch_delivery.relay_agent_result_outcome(PAYLOAD)


def test_an_in_app_relay_whose_inbox_write_fails_is_retried_not_acknowledged():
    inbox = Mock()
    inbox.add.side_effect = RuntimeError("DB unavailable")
    coord = Mock()
    coord.publish.side_effect = CoordinationUnavailable("Redis unavailable")

    assert _relay(inbox, coord) == watch_delivery.RELAY_RETRY


def test_an_inbox_outage_still_sends_the_live_notification():
    inbox = Mock()
    inbox.add.side_effect = RuntimeError("DB unavailable")
    coord = Mock()

    assert _relay(inbox, coord) == watch_delivery.RELAY_RETRY
    assert coord.publish.call_count == 1


def test_an_in_app_relay_stored_in_the_inbox_is_delivered_even_when_the_live_push_fails():
    inbox = Mock()
    coord = Mock()
    coord.publish.side_effect = CoordinationUnavailable("Redis unavailable")

    assert _relay(inbox, coord) == watch_delivery.RELAY_DELIVERED
    assert inbox.add.call_count == 1
