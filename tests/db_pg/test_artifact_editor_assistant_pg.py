from __future__ import annotations

import threading
from decimal import Decimal

import pytest

from src.artifacts import editor_assistant_spend as spend
from src.artifacts.errors import AssistDailyLimit
from src.observability import current_llm_context
from src.observability.llm_ledger import record_call
from src.observability.llm_record import build_record
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user

pytestmark = pytest.mark.pg_only

BASE = "/api/artifacts/working-copies"
USER = "analyst1"
SELECTION = "The quick brown fox jumps over the lazy dog."


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def switches(monkeypatch):
    from app import switches as registry

    real = registry.switch_value
    state = {"artifact_web_editor": True, "artifact_editor_assistant": True}
    monkeypatch.setattr(registry, "switch_value", lambda name: state[name] if name in state else real(name))
    return state


class FakeExtractor:
    _model = "claude-sonnet-5-5"

    def __init__(self, result, *, ledger=True):
        self.result = result
        self.ledger = ledger
        self.calls = 0

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls += 1
        if self.ledger:
            record_call(
                build_record(
                    kind="generation",
                    context=current_llm_context(),
                    provider="anthropic",
                    upstream="anthropic",
                    model_requested=self._model,
                    model_response=self._model,
                    usage={"input_tokens": 1200, "output_tokens": 300},
                    latency_ms=10,
                    status="ok",
                )
            )
        return self.result


@pytest.fixture
def env(state_backend, seeded_app_both, switches, monkeypatch):
    client, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    created = client.post(BASE, json={"title": "Plan"}, headers=owner)
    assert created.status_code == 201, created.text
    saved = client.put(
        f"{BASE}/{created.json()['id']}",
        json={
            "markdown": f"# Plan\n\n{SELECTION}\n",
            "title": "Plan",
            "expected_revision": created.json()["revision"],
        },
        headers=owner,
    )
    assert saved.status_code == 200, saved.text
    holder = {"extractor": FakeExtractor({"reply": "Done.", "markdown": "A fast brown fox leaps over a sleepy dog."})}
    monkeypatch.setattr("src.artifacts.editor_assistant._extractor", lambda model=None: holder["extractor"])
    return {
        "c": client,
        "owner": owner,
        "other": _auth(_other_user(state_backend)),
        "wc": saved.json(),
        "holder": holder,
    }


def _ask(env, *, who="owner", revision=None, **body):
    payload = {
        "action": "rewrite",
        "selection": {"markdown": SELECTION, "context": "Plan"},
        "base_revision": env["wc"]["revision"] if revision is None else revision,
        **body,
    }
    return env["c"].post(f"{BASE}/{env['wc']['id']}/assist", json=payload, headers=env[who])


def test_a_turn_returns_a_proposal_and_settles_at_the_ledger_cost(env):
    answer = _ask(env)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["operation"] == {"kind": "replace", "markdown": "A fast brown fox leaps over a sleepy dog."}
    assert body["charged"] == "settled" and body["reply"] == "Done."

    from src.repositories import artifact_editor_assist_spend_repo

    row = artifact_editor_assist_spend_repo().get(body["turn_id"])
    assert row["state"] == "settled" and Decimal(row["actual_usd"]) == Decimal("0.005400")
    assert Decimal(row["actual_usd"]) < Decimal(row["reserved_usd"])


@pytest.mark.parametrize(
    "markdown",
    [
        "A <b>fast</b> fox.",
        "A fast fox, see [the docs](https://evil.example/x).",
        "```\nrm -rf /\n```",
        "---\nagnes:\n  mode: slides\n---\ntext",
    ],
)
def test_a_proposal_with_html_new_links_code_or_front_matter_is_refused_but_charged(env, markdown):
    env["holder"]["extractor"] = FakeExtractor({"reply": "ok", "markdown": markdown})
    answer = _ask(env)
    assert answer.status_code == 422
    detail = answer.json()["detail"]
    assert detail["error"] == "proposal_rejected" and detail["charged"] == "settled" and detail["turn_id"]


def test_a_link_the_selection_already_has_is_allowed(env):
    env["holder"]["extractor"] = FakeExtractor({"reply": "ok", "markdown": "See [the docs](https://ok.example/a) now."})
    answer = _ask(
        env,
        selection={"markdown": "See [docs](https://ok.example/a).", "context": ""},
    )
    assert answer.status_code == 200, answer.text


def test_switch_off_stale_revision_and_other_people_are_refused_before_the_model(env, switches):
    assert _ask(env, revision=env["wc"]["revision"] + 5).status_code == 409
    assert _ask(env, who="other").status_code == 404
    switches["artifact_editor_assistant"] = False
    off = _ask(env)
    assert off.status_code == 404 and off.json()["detail"]["error"] == "artifact_editor_assistant_disabled"
    assert env["holder"]["extractor"].calls == 0


def test_a_second_request_for_the_same_copy_while_one_is_reserved_is_refused(env):
    held = spend.reserve(USER, env["wc"]["id"], "claude-sonnet-5-5", Decimal("0.01"))
    again = _ask(env)
    assert again.status_code == 409 and again.json()["detail"]["error"] == "assist_in_progress"
    assert env["holder"]["extractor"].calls == 0
    spend.finish(held, submitted=False, uncertain=False)
    assert _ask(env).status_code == 200


def test_concurrent_reservations_never_exceed_the_daily_limit(state_backend, seeded_app_both, monkeypatch):
    monkeypatch.setattr(spend, "daily_limit", lambda: Decimal("1.000000"))
    outcomes: list[object] = []
    barrier = threading.Barrier(6)

    def attempt(n: int) -> None:
        barrier.wait()
        try:
            outcomes.append(spend.reserve(USER, f"wc-{n}", "claude-sonnet-5-5", Decimal("0.600000")))
        except AssistDailyLimit as exc:
            outcomes.append(exc)

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    granted = [o for o in outcomes if isinstance(o, str)]
    assert len(granted) == 1
    assert all(isinstance(o, AssistDailyLimit) for o in outcomes if not isinstance(o, str))

    from src.repositories import artifact_editor_assist_spend_repo

    repo = artifact_editor_assist_spend_repo()
    with repo.engine.connect() as conn:
        totals = repo.totals(conn, USER, spend.today())
    assert totals["outstanding"] <= Decimal("1.000000")


def test_only_an_unsent_request_is_released_and_every_doubt_stays_charged(state_backend, seeded_app_both):
    from src.repositories import artifact_editor_assist_spend_repo

    repo = artifact_editor_assist_spend_repo()

    def turn(n: int) -> str:
        return spend.reserve(USER, f"wc-turn-{n}", "claude-sonnet-5-5", Decimal("0.10"))

    def ledger(turn_id: str, *, status: str, tokens: int) -> None:
        record_call(
            build_record(
                kind="generation",
                context=current_llm_context().merged(turn_id=turn_id, user_id=USER, workload="artifacts"),
                provider="anthropic",
                upstream="anthropic",
                model_requested="claude-sonnet-5-5",
                model_response=None,
                usage={"input_tokens": tokens, "output_tokens": tokens},
                latency_ms=1,
                status=status,
            )
        )

    unsent, missing, partial, timed_out, complete = (turn(n) for n in range(5))
    ledger(partial, status="ok", tokens=100)
    ledger(partial, status="error", tokens=0)
    ledger(timed_out, status="ok", tokens=100)
    ledger(complete, status="ok", tokens=100)
    ledger(complete, status="ok", tokens=50)

    assert spend.finish(unsent, submitted=False, uncertain=False) == "released"
    assert spend.finish(missing, submitted=True, uncertain=False) == "unknown"
    assert spend.finish(partial, submitted=True, uncertain=False) == "unknown"
    assert spend.finish(timed_out, submitted=True, uncertain=True) == "unknown"
    assert spend.finish(complete, submitted=True, uncertain=False) == "settled"

    states = {t: repo.get(t)["state"] for t in (unsent, missing, partial, timed_out, complete)}
    assert states == {
        unsent: "released",
        missing: "unknown",
        partial: "unknown",
        timed_out: "unknown",
        complete: "settled",
    }
    assert Decimal(repo.get(complete)["actual_usd"]) == Decimal("0.001800")
    assert spend.finish(complete, submitted=False, uncertain=False) == "released"
    assert repo.get(complete)["state"] == "settled"


def test_the_reservation_covers_truncation_escalation_and_every_strategy_attempt():
    class Anthropic:
        pass

    class Compat:
        def _get_strategies(self):
            return ["json_schema", "json_object"]

    assert spend.worst_case_output_tokens(Anthropic(), 2000) == 2000 + 4000 + 8000
    assert spend.worst_case_output_tokens(Compat(), 2000) == 6 * 2000
    assert spend.reservation_bound("claude-sonnet-5-5", 1000, 14000, 3) > spend.reservation_bound(
        "claude-sonnet-5-5", 1000, 6000, 3
    )


def test_a_turn_with_a_lost_ledger_row_stays_charged(state_backend, seeded_app_both):
    from src.observability import llm_ledger
    from src.repositories import artifact_editor_assist_spend_repo, llm_calls_repo

    turn = spend.reserve(USER, "wc-lost-row", "claude-sonnet-5-5", Decimal("0.10"))
    record = build_record(
        kind="generation",
        context=current_llm_context().merged(turn_id=turn, user_id=USER, workload="artifacts"),
        provider="anthropic",
        upstream="anthropic",
        model_requested="claude-sonnet-5-5",
        model_response=None,
        usage={"input_tokens": 100, "output_tokens": 100},
        latency_ms=1,
        status="ok",
    )
    llm_calls_repo().insert_batch([record.to_row()])
    with llm_ledger._attempts_lock:
        llm_ledger._attempts[turn] += 2
    assert spend.finish(turn, submitted=True, uncertain=False) == "unknown"
    assert artifact_editor_assist_spend_repo().get(turn)["state"] == "unknown"


def test_a_truncated_attempt_with_recorded_usage_still_lets_the_turn_settle(state_backend, seeded_app_both):
    from src.repositories import artifact_editor_assist_spend_repo

    turn = spend.reserve(USER, "wc-truncated", "claude-sonnet-5-5", Decimal("0.10"))
    for status, tokens in (("error", 150), ("ok", 250)):
        record_call(
            build_record(
                kind="generation",
                context=current_llm_context().merged(turn_id=turn, user_id=USER, workload="artifacts"),
                provider="anthropic",
                upstream="anthropic",
                model_requested="claude-sonnet-5-5",
                model_response=None,
                usage={"input_tokens": 100, "output_tokens": tokens},
                latency_ms=1,
                status=status,
            )
        )
    assert spend.finish(turn, submitted=True, uncertain=False) == "settled"
    assert artifact_editor_assist_spend_repo().get(turn)["state"] == "settled"
