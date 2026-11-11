from src.repositories.copilot_background_runs_pg import _denied_step_note


def test_result_without_denials_gets_no_note():
    assert _denied_step_note({"answer": "done"}) == ""


def test_result_with_denial_names_the_skipped_step():
    note = _denied_step_note({"unattended_denials": 1, "unattended_denied_tool": "data_app_create_draft"})
    assert "data_app_create_draft" in note
    assert "approval" in note
