import pytest

from scripts.ci.formal_scope import decide

SPECS = ["formal/chat_turn", "formal/source_permissions", "formal/wallet"]
TEXTS = {
    "formal/chat_turn": "(* app/chat/manager.py send_user_message *)",
    "formal/source_permissions": "(* src/source_access/modes.py load_snapshot *)",
    "formal/wallet": "(* _deliver in wallet_pg.py *)",
}


@pytest.mark.parametrize(
    ("event", "changed", "dirs", "lean"),
    [
        pytest.param("schedule", [], SPECS, True, id="schedule-checks-everything"),
        pytest.param("workflow_dispatch", [], SPECS, True, id="dispatch-checks-everything"),
        pytest.param(
            "pull_request", ["formal/wallet/WalletPurchase.cfg", "app/x.py"], ["formal/wallet"], False, id="one-model"
        ),
        pytest.param(
            "pull_request",
            ["formal/chat_turn/ChatTurn.tla", "formal/wallet/WalletPurchase__slow.cfg"],
            ["formal/chat_turn", "formal/wallet"],
            False,
            id="two-models",
        ),
        pytest.param("pull_request", ["formal/run_tlc.sh"], SPECS, True, id="runner-script-checks-everything"),
        pytest.param(
            "pull_request", [".github/workflows/formal-models.yml"], SPECS, True, id="workflow-checks-everything"
        ),
        pytest.param("pull_request", ["formal/new_helper.sh"], SPECS, True, id="new-shared-file-checks-everything"),
        pytest.param(
            "pull_request",
            ["formal/source_permissions/lean/Authorize.lean"],
            [],
            True,
            id="lean-only",
        ),
        pytest.param("pull_request", ["formal/source_permissions/lean/lean-toolchain"], [], True, id="lean-toolchain"),
        pytest.param("pull_request", ["formal/README.md", "formal/wallet/README.md"], [], False, id="docs-only"),
        pytest.param("pull_request", ["app/chat/manager.py", "src/wallet/x.py"], [], False, id="mapped-code-only"),
        pytest.param("pull_request", ["formal/retired/Old.tla"], [], False, id="deleted-model"),
    ],
)
def test_decide_selects_the_models_a_change_can_affect(event, changed, dirs, lean):
    decision = decide(event, changed, SPECS, TEXTS)
    assert (decision.dirs, decision.lean) == (dirs, lean)


def test_mapped_code_names_the_models_to_re_read():
    decision = decide(
        "pull_request",
        ["app/chat/manager.py", "src/repositories/wallet_pg.py", "web/src/app.tsx"],
        SPECS,
        TEXTS,
    )
    assert decision.reminders == [
        "app/chat/manager.py is mapped by formal/chat_turn",
        "src/repositories/wallet_pg.py is mapped by formal/wallet",
    ]
