from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
UI_FILE = "web/src/features/inbox/Inbox.tsx"
RULES_FILE = ".claude/rules/frontend-decisions.md"
PATTERN_FILE = "web/src/patterns/ListRow.tsx"
NOTE = (
    "Open: http://127.0.0.1:{port}/inbox\nTry: open the first item\nSimulated: nothing\n"
    "Known defects: none\nExisting defects: none\nQuestions: none\nProposals: none\n"
)
FIT = "Checked: list-row principle, D34, ListRow\nConflict: none\n"
STATES = "page: /inbox\npopover: /inbox --click 'Open comments'\n"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / "dev" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


flow = load("ui_flow")


def run(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


class Sandbox:
    def __init__(self, root: Path, run_dir: Path, port: int) -> None:
        self.root = root
        self.run_dir = run_dir
        self.port = port

    @property
    def mode(self) -> str:
        return flow.mode_of(self.root)

    def start(self) -> None:
        (self.run_dir / "uvicorn.pid").write_text(str(os.getpid()))

    def codes(self) -> list[str]:
        return [todo.code for todo in flow.stop_todos(self.root)]

    def evidence(self, name: str, text: str, at: float | None = None) -> None:
        path = flow.evidence(flow.sandbox_of(self.root), self.mode, name)
        assert path is not None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.replace("{port}", str(self.port)))
        if at is not None:
            os.utime(path, (at, at))

    def capture(self, label: str, at: float | None = None, name: str = "inbox-1440-light-viewport.png") -> None:
        folder = self.run_dir / "evidence" / "look" / label
        folder.mkdir(parents=True, exist_ok=True)
        for shot in (folder / name, folder / "inbox.report.txt"):
            shot.write_bytes(b"x")
            if at is not None:
                os.utime(shot, (at, at))

    def capture_state(self, state_id: str, at: float) -> None:
        found = flow.read_text(flow.evidence(flow.sandbox_of(self.root), self.mode, "states.md"))
        assert found is not None
        states, _problems = flow.parse_states(found[0])
        self.capture(next(state.label for state in states if state.id == state_id), at)

    def ready_to_build(self) -> None:
        self.start()
        self.capture("before")
        self.evidence("fit.md", FIT)

    def review(
        self, walked: tuple[str, ...] = ("page", "popover"), findings: str = "Findings: none\n", pad: bool = True
    ) -> None:
        signature = f"reviewer: {flow.REVIEWER} stamp={flow.reviewer_stamp(self.root)}\n"
        body = "".join(f"State {state}: fine\n" for state in walked) + findings
        self.evidence("review.md", signature + body + ("Escape closes the first item. " * 8 if pad else ""))

    def prototype(self) -> None:
        run(self.root, "checkout", "-q", "-b", "proto/inbox")

    def change_ui(self, text: str = "export const Inbox = () => <Popover onOpenChange={open} />\n") -> None:
        (self.root / UI_FILE).write_text(text)


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Sandbox]:
    root = tmp_path / "repo"
    scripts = root / flow.SCRIPTS
    scripts.mkdir(parents=True)
    for rel, text in ((UI_FILE, "export const Inbox = () => null\n"), (RULES_FILE, "# Decisions\n")):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(64)
    port = listener.getsockname()[1]
    (scripts / "port.sh").write_text(f"#!/bin/sh\necho {port}\n")
    (scripts / "port.sh").chmod(0o755)
    run(tmp_path, "init", "-q", "-b", "main", str(root))
    run(root, "config", "user.email", "t@example.com")
    run(root, "config", "user.name", "T")
    run(root, "add", "-A")
    old = "2020-01-01T00:00:00"
    subprocess.run(
        ["git", "-C", str(root), "commit", "-q", "-m", "base"],
        check=True,
        env={**os.environ, "GIT_AUTHOR_DATE": old, "GIT_COMMITTER_DATE": old},
    )
    run(root, "checkout", "-q", "-b", "feature/inbox")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "owner").write_text(str(root))
    monkeypatch.setenv("AGNES_VERIFY_RUN_DIR", str(run_dir))
    yield Sandbox(root, run_dir, port)
    listener.close()


def test_a_ui_edit_on_any_branch_waits_for_the_running_app_a_before_capture_and_the_fit_check(sandbox: Sandbox) -> None:
    refused = flow.pre_edit_todo(sandbox.root, [UI_FILE])
    assert refused is not None and refused.code == "entry"
    assert flow.entry_missing(sandbox.root) == ["instance", "before", "fit-missing"]
    sandbox.start()
    sandbox.capture("before", at=1.0)
    sandbox.capture("before", at=1_609_459_200.0)
    sandbox.capture("before", name="inbox-1440-light-failed.png")
    sandbox.evidence(
        "fit.md", "Checked: D34\nConflict: D34, a row inside a popover\nDecision: (waiting for the person)\n"
    )
    assert flow.entry_missing(sandbox.root) == ["before", "fit-pending"]
    sandbox.capture("before")
    sandbox.evidence("fit.md", "Checked: D34\nConflict: D34\nDecision: build the alternative\n")
    assert flow.pre_edit_todo(sandbox.root, [UI_FILE]) is None
    assert flow.pre_edit_todo(sandbox.root, ["docs/notes.md", "web/src/features/inbox/Inbox.test.tsx"]) is None
    with pytest.MonkeyPatch.context() as later_move:
        later_move.setenv("GIT_COMMITTER_DATE", f"@{int(time.time()) + 100} +0000")
        run(sandbox.root, "checkout", "-q", "--detach")
    assert flow.entry_missing(sandbox.root) == ["before", "fit-missing"]
    (sandbox.run_dir / "owner").write_text("/another/checkout")
    assert flow.entry_missing(sandbox.root) == ["instance", "before", "fit-missing"]


def test_implementation_guards_rules_only_while_it_changes_ui_and_lets_patterns_change(sandbox: Sandbox) -> None:
    assert flow.pre_edit_todo(sandbox.root, [RULES_FILE]) is None
    sandbox.change_ui()
    refused = flow.pre_edit_todo(sandbox.root, [RULES_FILE])
    assert refused is not None and refused.code == "protected"
    sandbox.ready_to_build()
    assert flow.pre_edit_todo(sandbox.root, [PATTERN_FILE]) is None
    run(sandbox.root, "config", "--add", f"branch.feature/inbox.{flow.TOOLING_CONFIG_KEY}", "the task is the gate")
    assert flow.pre_edit_todo(sandbox.root, [RULES_FILE]) is None


def test_a_prototype_keeps_rules_but_may_fix_a_pattern_it_names_as_a_proposal(sandbox: Sandbox) -> None:
    (sandbox.root / RULES_FILE).write_text("# Decisions\nD1 from the feature branch\n")
    closed = [f"web/src/patterns/{name}" for name in ("README.md", "list-row-baseline.json", "ListRow.test.ts")]
    for path in (PATTERN_FILE, *closed):
        (sandbox.root / path).parent.mkdir(parents=True, exist_ok=True)
        (sandbox.root / path).write_text("export const ListRow = () => null\n")
    run(sandbox.root, "add", "-A")
    run(sandbox.root, "commit", "-q", "-m", "feature work")
    sandbox.prototype()
    run(sandbox.root, "config", f"branch.proto/inbox.{flow.BASE_CONFIG_KEY}", run(sandbox.root, "rev-parse", "HEAD"))
    assert sandbox.codes() == []
    added = "web/src/patterns/NewRow.tsx"
    for path in (
        RULES_FILE,
        "scripts/dev/ui_flow.py",
        ".claude/settings.local.json",
        "web/ux-exemptions.json",
        added,
        *closed,
    ):
        refused = flow.pre_edit_todo(sandbox.root, [path])
        assert refused is not None and refused.code == "protected"
    assert flow.protected_in(sandbox.root, flow.PROTOTYPE, [PATTERN_FILE], True) == []
    opened = flow.pre_edit_todo(sandbox.root, [PATTERN_FILE])
    assert opened is not None and opened.code == "entry"
    unnamed = flow.pattern_proposal_todo(flow.PROTOTYPE, [PATTERN_FILE], "Proposals: InboxCard for Inbox\n", "the note")
    assert unnamed is not None and unnamed.code == "pattern-proposal"
    assert (
        flow.pattern_proposal_todo(flow.PROTOTYPE, [PATTERN_FILE], "Proposals: ListRow, used by Inbox\n", "x") is None
    )
    assert flow.pattern_proposal_todo(flow.IMPLEMENTATION, [PATTERN_FILE], "Proposals: none\n", "x") is None
    lowercase = "web/src/patterns/toast.tsx"
    assert flow.pattern_proposal_todo(flow.PROTOTYPE, [lowercase], "Proposals: toast, used by Chat\n", "x") is None
    only_mentioned = flow.pattern_proposal_todo(
        flow.PROTOTYPE,
        [PATTERN_FILE, lowercase],
        "Proposals: ListRow, used by Inbox; the undo toast still works\n",
        "x",
    )
    assert only_mentioned is not None and "toast" in only_mentioned.text
    shared = "web/src/patterns/patterns.css"
    by_pattern_only = flow.pattern_proposal_todo(flow.PROTOTYPE, [shared], "Proposals: Note, used by Chat\n", "x")
    assert by_pattern_only is not None and "patterns.css" in by_pattern_only.text
    assert flow.pattern_proposal_todo(flow.PROTOTYPE, [shared], "Proposals: Note (patterns.css), Chat\n", "x") is None
    both = [shared, "web/src/patterns/agents.css"]
    assert (
        flow.pattern_proposal_todo(flow.PROTOTYPE, both, "Proposals: Note (patterns.css, agents.css): Chat\n", "x")
        is None
    )
    by_file = "Proposals: 1. ListRow.tsx: Inbox\n2. Note (web/src/patterns/patterns.css): Chat\n"
    assert flow.pattern_proposal_todo(flow.PROTOTYPE, [PATTERN_FILE, shared], by_file, "x") is None
    in_another_entry = "Proposals: ListRow, Inbox, compared with patterns.css before\n"
    assert flow.pattern_proposal_todo(flow.PROTOTYPE, [shared], in_another_entry, "x") is not None
    (sandbox.root / PATTERN_FILE).unlink()
    assert sandbox.codes() == ["protected"]


def test_done_needs_every_inventory_state_captured_a_note_and_a_review_that_walked_them(sandbox: Sandbox) -> None:
    sandbox.ready_to_build()
    sandbox.change_ui()
    assert sandbox.codes() == ["states-missing", "note-missing", "review"]
    later = time.time() + 5
    sandbox.evidence("states.md", "page: /inbox\nbroken line\n")
    assert sandbox.codes() == ["states-invalid", "states-interactive", "state-capture", "note-missing", "review"]
    sandbox.evidence("states.md", STATES)
    sandbox.capture_state("page", later)
    sandbox.evidence("checked.md", NOTE, later)
    assert sandbox.codes() == ["state-capture", "review"]
    sandbox.capture_state("popover", later)
    sandbox.review(walked=("page",))
    assert sandbox.codes() == ["review-states"]
    sandbox.review(findings="The title runs under Open.\n")
    assert sandbox.codes() == ["review-unnumbered"]
    sandbox.review(findings="F1 (gets in the way): the title runs under Open.\n- F2 (polish): no focus ring.\n")
    assert sandbox.codes() == ["findings-unlisted"]
    sandbox.evidence(
        "checked.md",
        NOTE.replace("Known defects: none", "Known defects: F1 title under Open").replace(
            "Existing defects: none", "Existing defects: F2 no focus ring, TEAG-1"
        ),
        later,
    )
    assert sandbox.codes() == []
    sandbox.evidence("checked.md", NOTE, later)
    sandbox.review()
    assert sandbox.codes() == []
    sandbox.evidence("checked.md", NOTE.replace("Simulated: nothing", "Simulated: the comment counts"), later)
    assert sandbox.codes() == ["simulated"]
    sandbox.evidence("checked.md", NOTE, later)
    flow.reset_review_rounds(sandbox.root)
    sandbox.evidence("states.md", STATES.replace("Open comments", "Share"))
    assert sandbox.codes() == ["state-capture", "review-stale"]
    newer = later + 5
    os.utime(sandbox.root / UI_FILE, (newer, newer))
    assert sandbox.codes() == ["state-capture", "state-capture", "note-stale", "review-stale"]
    assert flow.review_round_refusal(sandbox.root) is None
    review_file = flow.evidence(flow.sandbox_of(sandbox.root), sandbox.mode, "review.md")
    os.utime(review_file, (newer, newer))
    sandbox.codes()
    sandbox.codes()
    assert flow.review_rounds(sandbox.root) == 1
    for extra in range(1, flow.MAX_REVIEW_ROUNDS[flow.IMPLEMENTATION]):
        os.utime(review_file, (newer + extra, newer + extra))
        flow.count_review_round(sandbox.root)
    assert sandbox.codes() == ["state-capture", "state-capture", "note-stale", "late-state"]
    assert flow.review_rounds(sandbox.root) == flow.MAX_REVIEW_ROUNDS[flow.IMPLEMENTATION]
    assert "limit" in flow.review_round_refusal(sandbox.root)
    walked = review_file.read_text()
    review_file.write_text(walked.replace("State page:", "State pg:"))
    os.utime(review_file, (newer + extra, newer + extra))
    missed = next(todo for todo in flow.stop_todos(sandbox.root) if todo.code == "review-missed-states")
    assert "states page," in missed.text
    review_file.write_text(walked)
    os.utime(review_file, (newer + extra, newer + extra))
    flow.reset_review_rounds(sandbox.root)
    assert flow.review_round_refusal(sandbox.root) is None
    assert sandbox.codes() == ["state-capture", "state-capture", "note-stale", "review-stale"]
    sandbox.evidence("states.md", STATES.rstrip("\n") + " # seed-demo.sh --many artifacts\n")
    states, _problems = flow.parse_states(STATES.rstrip("\n") + " # seed-demo.sh --many artifacts\n")
    assert (
        states[1].setup == "seed-demo.sh --many artifacts" and states[1].label != flow.parse_states(STATES)[0][1].label
    )


def test_a_prototype_gets_one_full_review_then_one_check_of_its_fixes_and_a_late_state_its_own_look(
    sandbox: Sandbox,
) -> None:
    sandbox.prototype()
    sandbox.ready_to_build()
    sandbox.change_ui()
    flow.reset_review_rounds(sandbox.root)
    flow.record(sandbox.root, flow.ARTIFACT_CONFIG_KEY, "declined")
    later = time.time() + 5
    sandbox.evidence("states.md", STATES)
    sandbox.capture_state("page", later)
    sandbox.capture_state("popover", later)
    sandbox.evidence("handoff.md", NOTE, later)
    sandbox.review(findings="F1 (gets in the way): the title runs under Open.\nF2 (polish): no focus ring.\n")
    assert sandbox.codes() == ["findings-unlisted"]
    assert flow.review_rounds(sandbox.root) == 1 and flow.review_round_refusal(sandbox.root) is None
    newer = later + 5
    os.utime(sandbox.root / UI_FILE, (newer, newer))
    revised = STATES.replace("--click 'Open comments'", "--click Share --click 'Open comments'")
    sandbox.evidence("states.md", revised)
    sandbox.capture_state("page", newer + 1)
    sandbox.capture_state("popover", newer + 1)
    sandbox.evidence("handoff.md", NOTE, newer + 1)
    assert sandbox.codes() == ["review-verify"]
    scope = flow.verify_scope(sandbox.root)
    assert "F1, F2" in scope and "popover:" in scope and "page:" not in scope
    check = "Verified F1: fixed\nVerified F2: still there\nF3 (blocks the person): Escape is ignored.\nFindings: F3\n"
    sandbox.review(walked=("popover",), findings=check, pad=False)
    assert sandbox.codes() == ["findings-unlisted"]
    assert "F2, F3" in flow.findings_todo(flow.sandbox_of(sandbox.root), flow.PROTOTYPE).text
    assert flow.review_rounds(sandbox.root) == 2 and "twice" in flow.review_round_refusal(sandbox.root)
    listed = NOTE.replace("Known defects: none", "Known defects: F2 no focus ring; F3 Escape is ignored")
    sandbox.evidence("handoff.md", listed, newer + 1)
    assert sandbox.codes() == []
    sandbox.evidence("states.md", revised + "empty: /inbox --click 'Clear all'\n")
    sandbox.capture_state("empty", newer + 2)
    assert sandbox.codes() == ["late-state"]
    sandbox.evidence("handoff.md", listed + "State empty: the empty list reads well at every width\n", newer + 2)
    assert sandbox.codes() == []
    flow.reset_review_rounds(sandbox.root)
    assert sandbox.codes() == ["review"]


def test_ready_waits_for_a_resolved_conflict_and_accepted_defects(sandbox: Sandbox) -> None:
    sandbox.ready_to_build()
    sandbox.change_ui()
    later = time.time() + 5
    sandbox.evidence("states.md", STATES)
    sandbox.capture_state("page", later)
    sandbox.capture_state("popover", later)
    sandbox.evidence("checked.md", NOTE.replace("Known defects: none", "Known defects: title runs under Open"), later)
    sandbox.evidence("fit.md", "Checked: D34\nConflict: D34\nDecision: build it anyway\n")
    sandbox.review()
    assert [t.code for t in flow.ready_todos(sandbox.root)] == ["fit-conflict", "defects-open"]
    sandbox.evidence("fit.md", "Checked: D34\nConflict: D34\nDecision: owner changed it: #1\n")
    for partly in (
        "Known defects: title wraps, accepted by Eva; Escape does not close the menu",
        "Known defects: No focus indicator",
        "Known defects:\n- title wraps, accepted by Eva\n- Escape does not close the menu",
    ):
        sandbox.evidence("checked.md", NOTE.replace("Known defects: none", partly), later)
        assert [t.code for t in flow.ready_todos(sandbox.root)] == ["defects-open"]
    sandbox.evidence(
        "checked.md", NOTE.replace("Known defects: none", "Known defects: title wraps, accepted by Eva"), later
    )
    assert flow.ready_todos(sandbox.root) == []


def test_an_explicit_skip_holds_only_for_the_content_it_was_confirmed_on(sandbox: Sandbox) -> None:
    sandbox.change_ui("export type Inbox = { id: string }\n")
    digest = flow.content_digest(sandbox.root, UI_FILE)
    run(
        sandbox.root,
        "config",
        "--add",
        f"branch.feature/inbox.{flow.SKIP_CONFIG_KEY}",
        f"{UI_FILE}\t{digest}\ttype only",
    )
    assert flow.pre_edit_todo(sandbox.root, [UI_FILE]) is None
    assert sandbox.codes() == []
    sandbox.change_ui()
    assert flow.pre_edit_todo(sandbox.root, [UI_FILE]) is None
    assert flow.flow_paths(sandbox.root, [UI_FILE]) == [UI_FILE] and "states-missing" in sandbox.codes()
    assert [skip.path for skip in flow.skip_requests(sandbox.root, ["--again", UI_FILE])] == [UI_FILE]
    sandbox.prototype()
    assert flow.pre_edit_todo(sandbox.root, [UI_FILE]) is not None


def test_one_skip_names_many_ui_files_and_refuses_what_is_not_one(sandbox: Sandbox, tmp_path: Path) -> None:
    other = "web/src/pages/Other.tsx"
    listing = tmp_path / "paths.txt"
    listing.write_text(f"{UI_FILE}\n\n{other}\n")
    for args in ([UI_FILE, other, f"{UI_FILE} only reads the brand"], ["--from", str(listing), "brand name only"]):
        assert [skip.path for skip in flow.skip_requests(sandbox.root, args)] == [UI_FILE, other]
    sandbox.change_ui()
    planned = "web/src/pages/Planned.tsx"
    for refused in (
        [UI_FILE],
        [UI_FILE, "README.md", "why"],
        ["why", UI_FILE],
        [UI_FILE, planned],
        ["--again"],
        ["--again", other],
    ):
        with pytest.raises(flow.GateError):
            flow.skip_requests(sandbox.root, refused)


def test_screenshots_are_enough_waives_the_running_app_of_a_prototype(sandbox: Sandbox) -> None:
    sandbox.prototype()
    sandbox.ready_to_build()
    sandbox.change_ui()
    later = time.time() + 5
    sandbox.evidence("states.md", STATES)
    sandbox.capture_state("page", later)
    sandbox.capture_state("popover", later)
    sandbox.evidence("handoff.md", "Screenshots are enough: yes\n" + NOTE, later)
    sandbox.review()
    flow.record(sandbox.root, flow.ARTIFACT_CONFIG_KEY, "declined")
    (sandbox.run_dir / "uvicorn.pid").unlink()
    (sandbox.run_dir / "owner").unlink()
    assert sandbox.codes() == []


def test_the_hooks_hold_a_ui_session_loudly_and_fail_closed(
    sandbox: Sandbox, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hooks = load("ui_review_gate")
    monkeypatch.setattr(hooks, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(hooks, "BLOB_DIR", tmp_path / "state" / "blobs")
    edit = {"session_id": "s1", "cwd": str(sandbox.root), "tool_input": {"file_path": str(sandbox.root / UI_FILE)}}
    stop = {"session_id": "s1", "cwd": str(sandbox.root)}
    assert hooks.handle("pre-edit", edit)["hookSpecificOutput"]["permissionDecision"] == "deny"
    sandbox.change_ui()
    assert hooks.handle("stop", stop) is None
    sandbox.ready_to_build()
    for doc in (hooks.CATALOGUE, hooks.PLAYBOOK):
        hooks.handle("post-read", {**stop, "tool_input": {"file_path": str(sandbox.root / doc)}})
    assert hooks.handle("pre-edit", edit) is None
    hooks.handle("subagent-stop", {**stop, "agent_id": "r", "agent_type": hooks.REVIEWER})
    held = [hooks.handle("stop", {**stop, "stop_hook_active": True}) for _ in range(flow.MAX_HOLDS + 1)]
    assert [h.get("decision") for h in held] == ["block"] * flow.MAX_HOLDS + [None]
    assert flow.NOT_COMPLETE in held[flow.MAX_HOLDS - 1]["reason"]
    assert flow.NOT_COMPLETE in held[flow.MAX_HOLDS]["systemMessage"]
    monkeypatch.setattr(hooks, "UI_FLOW", tmp_path / "missing.py")
    with pytest.raises(hooks.FlowUnavailable) as broken:
        hooks.handle("pre-edit", edit)
    assert hooks.failure("pre-edit", edit, broken.value)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert hooks.failure("stop", stop, broken.value)["decision"] == "block"


def test_a_prototype_asks_once_to_share_and_then_follows_the_answer(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(sandbox.root)
    sandbox.prototype()
    sandbox.ready_to_build()
    sandbox.change_ui()
    later = time.time() + 5
    sandbox.evidence("states.md", STATES)
    sandbox.capture_state("page", later)
    sandbox.capture_state("popover", later)
    sandbox.evidence("handoff.md", NOTE, later)
    sandbox.review()
    assert sandbox.codes() == ["artifact-ask"]
    assert flow.main(["ui_flow.py", "artifact", "asked"]) == 0
    assert sandbox.codes() == []
    assert flow.main(["ui_flow.py", "artifact", "declined"]) == 0
    assert sandbox.codes() == []
    assert flow.artifact_state(sandbox.root) == "declined"
    store = sandbox.root / flow.ARTIFACT_STORE
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text('{"https://dev.example": {"artifact_id": "a1", "url": "https://dev.example/a/x"}}\n')
    assert sandbox.codes() == ["artifact-publish"]
    flow.record(sandbox.root, flow.PUBLISHED_CONFIG_KEY, flow.publish_stamp(sandbox.root))
    assert sandbox.codes() == []
    sandbox.evidence("handoff.md", NOTE + "Try: open the popover first\n", later)
    assert "artifact-publish" in sandbox.codes()
    flow.record(sandbox.root, flow.PUBLISHED_CONFIG_KEY, flow.publish_stamp(sandbox.root))
    sandbox.change_ui("export const Inbox = () => <Popover onOpenChange={close} />\n")
    assert "artifact-publish" in sandbox.codes()


def test_the_gate_finds_the_instance_where_the_launcher_put_it_and_never_another_checkouts(
    sandbox: Sandbox, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launched = tmp_path / "launched"
    launched.mkdir()
    (launched / "owner").write_text(str(sandbox.root))
    (launched / "uvicorn.pid").write_text(str(os.getpid()))
    record = tmp_path / "checkouts" / "1.port"
    record.parent.mkdir()
    record.write_text(f"{sandbox.port}\n")
    record.with_suffix(".run").write_text(f"{launched}\n")
    (sandbox.root / flow.SCRIPTS / "port.sh").write_text(
        f'#!/bin/sh\nif [ "$1" = --record-file ]; then echo {record}; else echo 1; fi\n'
    )
    monkeypatch.delenv("AGNES_VERIFY_RUN_DIR")
    found = flow.sandbox_of(sandbox.root)
    assert (found.port, found.run_dir, flow.instance_is_up(found)) == (sandbox.port, launched, True)
    assert f"AGNES_VERIFY_PORT={sandbox.port} " in flow.targeted(found, "look.sh")
    assert f"AGNES_VERIFY_PORT={sandbox.port} " in flow.setup_line(found, "scenario.sh use empty")
    (launched / "owner").write_text(str(tmp_path / "other-checkout"))
    found = flow.sandbox_of(sandbox.root)
    assert (found.port, flow.instance_is_up(found)) == (1, False)
